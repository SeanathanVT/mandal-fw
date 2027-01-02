# Module reverse-engineering (REA/Ghidra)

Status: **second pass complete** (2026-12-19). Static analysis of `ADFUS.BIN`,
`fwupdate.AP` and `alarm.ap` from the decrypted 20250704 firmware, plus an
A02↔M3PL cross-device diff. No device interaction. Toolchain record and
evidence IDs in [rea.md](rea.md); decompiled output kept under
`work/probe/rea-out*/` and `work/probe/rea-diff/` (git-ignored scratch).

## `.ap`/`.drv`/`.al` module container

**Confirmed** (141-file FWIM header scan + Ghidra decode):

- Every code module starts `u32 type` + magic `79 71 68 78` (LE `0x78687179`). Type codes
  seen: `0x00040150` (18 `.ap` apps), `0x00040041` (16 `.al` audio decoders),
  `0x00040044` (`.drv` drivers), `0x00040250` (3 engines), `0x00040350` (`manager.AP`).
- Header table (u32s from offset 8), `fwupdate.AP` / `alarm.ap` values:
  - `[8] = 0x2800` — code-section file offset. **Verified:** both files have the Thumb
    prologue `3e b5 05 46 …` (`push {r3,r4,r5,lr}`) at that offset.
  - `[12]` — code-section size (0x640 / 0x254).
  - `[16] = 0x110000` — code load address.
  - `[28] = 0x200000` — data load address. **Verified:** 439 pool words inside the code
    section point into the `0x200000` range.
  - `[40] = 0x110001` — code base | 1 (Thumb-state function pointer).
- Other FWIM files are not containers: `.sty` screens (`52 55 33 19` = `RU3\x19`),
  `KER_TEXT/INIT/DATA.BIN` raw kernel sections (`KER_DATA` starts with odd Thumb
  pointers), `alarm1.mp3` ID3v2.3, `config.bin` (`cfg\0`), etc.

**Hypothesis:** `[20] = 0x3000`, `[24]`, `[32]`, `[36]` semantics (data size / entry
offset / data file offset). Would confirm: vendor linker map, or matching a second
module family against the same fields.

## `fwupdate.AP` — the updater (76,800 B, sha256 `768778b4…`)

Ghidra decoded 94 functions (89 with bodies, 5 external imports, 0 failures;
evidence `ev_34bccae8…`). The module's string vocabulary names the whole update
package — **Confirmed** (strings present, REA `list_strings`/`search_strings`):

| String | File offset | Reads as |
|---|---|---|
| `UPGRADE HEX` | 0x4fd8 | main update payload |
| `BTUPG   HEX` / `BTUPG.HEX` | 0x3e60 / 0x4648 | Bluetooth firmware payload |
| `FWIMAGE FW ` | 0x5000 | LFI image component |
| `FLASH_IDBIN` | 0x500c | `flash_id.bin` component |
| `CARDBREC` | 0x55d4 | card boot record |
| `100%` | 0x2e38 | progress text |
| `nand.drv`, `card.drv`, `uhost.drv`, `FWDec.al`, `aud_dev.drv` | 0x3cf8–0x3e40 | modules the updater loads |
| `WAIT REBOOT`, `exit_UPGD`, `volum_warning`, `sn.txt`, `msg_type`, `key_type`, `module_type` | various | UI/state strings |

This matches the package layout we already knew (UPGRADE.HEX carries FWIMAGE.FW +
flash_id.bin + BREC files): the updater recognises those components by name.

**Resolved 2026-12-19:** the validation algorithm is unchanged from the A02 that
a02-os reversed — see [Cross-device diff](#cross-device-diff-a02-vs-m3pl-updater).
The data-section file→RAM mapping was not required for this question.

## Cross-device diff: A02 vs M3PL updater

Question: did the M3PL build change the validation algorithm (checksum vs
signature) relative to the A02 that a02-os reversed? Answer: **no — same code,
different build layout.**

**Confirmed** (byte-level; both firmwares local, 2026-12-19):

- `FWDec.al` (decrypt module): byte-identical, `d9f8d61b…` on both devices.
- `fwupdate.AP`: same size (76,800 B) and section layout; different hashes
  (A02 `f2382593…`, M3PL `768778b4…`). Code-section differences are confined to
  file `0x2a9c–0x2b06` plus 27 scattered single bytes (branch-target and pool
  adjustments).
- Inside that window both builds hold the same functions in a different order:
  M3PL = `[44-byte blob][fn P][Q]`, A02 = `[P][blob][Q]`. The blob — 22 `svc`
  instructions — is byte-identical; Ghidra fragments it into pseudo-functions,
  so per-function counts in that window are analysis artifacts. The scan loop at
  `0x110264` is identical except one `bl` target byte (file `0x2a86`); both
  builds call blob+0x16. Function P ≡ P′ verified instruction-identical
  (capstone 5.0.7); Q identical.
- Only differing header word: offset 24 (`0xec`→`0xfc`, +0x10). M3PL adds three
  data-section strings: `key_type`, `msg_type`, `volum_warning` (UI/state).

**Consequence:** the a02-os result — checksum-only, no signature — applies to
the M3PL.

**Open observation:** the blob decodes as 22 consecutive `svc` traps; whether
that is an OS syscall sequence or data is unresolved, and it does not gate the
repack pipeline (the package passes a replay of the updater's checks; no player has installed it).

**Hypothesis:** the placement difference is a linker/build artifact (same
source, different build). Would confirm: vendor build IDs or a matching
intermediate build.

## `alarm.ap` — first-patch cross-check (142,336 B)

**Confirmed:** the string `alarm1.mp3` is present at file offset **0x42ac = 17068** —
exactly the reference [first-patch.md](first-patch.md) already recorded. The module
also references `alarm.sty`, `common.sty`, theme tables (`cm_blue/gray/pink/red.sty`,
`ra_gray/pink/red.sty`) and `t9_mb.dic`.

## `ADFUS.BIN` — ADFU loader (4,980 B, sha256 `3ae0cabb…`)

Ghidra decoded 42 functions, 0 failures (evidence `ev_92d8e451…`). Entry at 0x118000
is a dispatcher: init loop (58 iterations), then poll-flag → call function-pointer
→ loop until a state byte reads `'w'`. Debug strings: `ic_version:`, `BDG_CTL:`,
`jtag_ctl:`, `auto flag:`, `wd_ctl_val:`, `fun_value:`. No USB VID/PID constants.

## CPU confirmation

**Confirmed:** the modules decode as valid ARM Thumb-2 end-to-end (Ghidra
`ARM:LE:32:Cortex`, Thumb state at entry; prologues, `bl` T4 encodings and
PC-relative literal pools all resolve). This upgrades [platform.md](platform.md)'s
instruction-pattern observation to a full decode.

**Still Hypothesis:** exact core (Cortex-M3 vs M4). Board inspection declined
(2026-12-19); no other confirmation path known.