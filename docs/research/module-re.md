# Module reverse-engineering (REA/Ghidra)

Status: **first pass complete** (2026-12-19). Static analysis of `ADFUS.BIN`, `fwupdate.AP`
and `alarm.ap` from the decrypted 20250704 firmware. No device interaction. Toolchain
record and evidence IDs in [rea.md](rea.md); decompiled output kept under
`work/probe/rea-out*/` (git-ignored scratch).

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

**Open:** the exact validation algorithm (checksum-only vs signature) — the string
evidence does not decide it. Next: trace the message handler that consumes
`FLASH_IDBIN`/`CARDBREC` entries. Blocker: the data section's file→RAM mapping is
unresolved (pool words target `0x2000xx` runtime addresses; no vendor map), so
Ghidra xrefs from code to data come back empty. Would confirm: RE of the handler
with a manual data-section mapping, or the vendor tool's behaviour.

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

**Still Hypothesis:** exact core (Cortex-M3 vs M4). Would confirm: board photo.