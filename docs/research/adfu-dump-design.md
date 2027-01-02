# Design — read-only ADFU flash dump for M3PL

**Built and run.** The dump is done and verified (2026-12-23, [firmware-manifest.md](../firmware-manifest.md)), and writing over the same
path works ([recovery.md](../recovery.md#6-result-of-the-human-test)). The design below is from before that.

Status: **software-triggered ADFU — the 2026-12-19 "dead" verdict is overturned, and the community switch is confirmed working on the M3PL (2026-12-20).** The button test stands (power off → hold Play → plug in USB enumerates as `10d6:1101` normal MSC: there is no button-triggered ADFU like the A02 `10d6:10d6`), but ADFU entry is **not dead** — it is a software operation. RE of the vendor tool's `HARDWAREEX.DLL` shows the upgrade dispatcher calls `CCommUSB::SwitchToAdfu`. Switch map + feasibility: below.

**Conclusion (corrected + hardware-confirmed 2026-12-20):** the "read-only ADFU dump" is **not dead — the switch works on the M3PL.** There is no button path. The vendor tool's own switch is a state machine behind a runtime factory pointer, but the underlying MSC-to-ADFU switch is a simpler community protocol (USBC CDB `0xcc` then `0xcb`), implemented identically in `atj2127decrypt` and `actions_flash`. **Confirmed (human `adfu_reboot` test, 2026-12-20):** `10d6:1101` → `10d6:10d6` (ADFU) → back to `10d6:1101`. The Linux dump path is unblocked without Windows ([recovery.md](../recovery.md) §6).

## The ADFU switch map (RE of the vendor tool)

RE of `HARDWAREEX.DLL` (sha256 `ac7e8998…`, extracted from `MSI.CAB`) with Ghidra/REA. Addresses are in that DLL; `FUN_…` names are Ghidra's.

- **Entry is software, not buttons.** The upgrade dispatcher calls `CCommUSB::SwitchToAdfu` when the device is not already in ADFU (export `0x1000d9e0` → vtable slot `+0xc` → impl `0x10002970`).
- **`SwitchToAdfu` (`0x10002970`) is a state machine**, branching on a device-mode code at offset `0x418`:
  - `0x3f` → `FUN_10005ab0`: the BusHound kernel-driver path (opens `\\.\bushound`, enumerates `VID_10D6`). Capture/enumeration only.
  - `0x40` → a WinUSB path: builds an object via a **runtime factory pointer** (`this+0x438`), driven with magic `0xcb` / request `0x97ff`.
  - `>=0x43` → vtable slot `+0x5c`.
- **Four transports** (`CClassical`/`CDrm`/`CMips`/`CMipsDrm`) share vtable slots `0x00–0x18`; `SwitchToAdfu` (+0xc) is shared. `CEnumApp` inherits the `CCommUSB` vtable at `+0x20`.
- **`CEnumUSB::SCSIAdfuSwitch` (`0x10009650`)** is a volume IOCTL (`DeviceIoControl 0x4d004`, "USBC" magic) — not the upgrade ADFU switch.
- **`bhound7.sys` is a Perisoft Bus Hound capture driver** (`CaptureBytes`; no ADFU/Actions logic) — a dead end for the switch op.
- **The exact switch command is behind a runtime factory pointer** (`this+0x438`); it is not statically resolvable. `FUN_10010310` only resolves the WinUSB API table.
- **The community Linux tools already know the MSC-to-ADFU switch (found 2026-12-20).** `atj2127decrypt` (`dfu/adfu.py`, `switch_to_dfu`) and `actions_flash` (`actions_dump.c`, `adfu_reboot`) independently implement the same protocol: USBC-wrapped CDB `0xcc` (11 bytes; the device answers `ACTIONSUSBD`), then CDB `0xcb` with byte 1 = `0x21` (device answers `ff 00`), after which the device reboots into ADFU. Both target `10d6:1101`, the M3PL's normal-mode PID, and the M3PL's ADFUS load address `0x118000` (see *The parts*) is the ATJ2157-family address these tools use (the A02 runs `chip 2157`). **Confirmed on the M3PL (2026-12-20):** `adfu_reboot` took the unit `10d6:1101` → `10d6:10d6` → back to `10d6:1101` ([recovery.md](../recovery.md) §6).

**Feasibility (confirmed 2026-12-20):** the switch **is** a "send this CDB" protocol (`0xcc` then `0xcb`); the vendor tool's runtime factory pointer was a Windows implementation detail, not a protocol unknown. The M3PL accepts it: `adfu_reboot` took the unit `10d6:1101` → `10d6:10d6` → back to `10d6:1101` ([recovery.md](../recovery.md) §6). The Linux dump path is unblocked without Windows. (Had it failed, the fallback would have been dynamic capture via a Windows VM or the UPGRADE.HEX self-update path.)

## Intent and why

Hard rule 2 requires a verified backup before any patch work: a full read-only flash
dump, or a verified stock package plus a tested reflash path. At design time there was
a stock package, but no dump and no tested reflash. A read-only ADFU session produces the
dump **without touching NAND**, and answers the open question "is a read-only flash
dump possible over ADFU?" outright. It also yields the unit's real NAND ID (the
hardware scan reports it), which narrows the fitted-NAND hypothesis without board
photos.

Source of the design: a02-os `tools/flash/{adfu_prep,adfu_dryrun}.py` +
`tools/unbrick/nand_gate.py`, proven on the sibling AGPTEK A02 (2026-09-28). The M3PL
firmware database has the same schema, so the sequence logic ports nearly verbatim.

## Goals

1. A script the user runs on a Linux laptop that puts the M3PL through the vendor
   ADFU sequence **read-only** and reads the whole firmware image (LFI) back.
2. A fail-closed gate proving the loaded flash driver cannot erase or program NAND
   (a02-os `nand_gate.py` semantics), re-derived for the M3PL driver.
3. The read-back image hashed and recorded (backup per hard rule 2); results recorded
   in [STATUS.md](STATUS.md) and [recovery.md](../recovery.md).
4. The unit's NAND ID captured from the hardware scan.

## Non-goals

- Writing anything to NAND (flash, erase, finalize) — separate future work, gated.
- Booting custom firmware; Windows tool support; REA/Ghidra as a hard dependency.

## Anti-goals

- Any code path that can erase or program NAND during the dump session.
- Running vendor binaries on the analysis host; committing vendor firmware.

## Constraints

- Hard rule 1: the human executes the device session; the agent only prepares and
  reviews. The script must stop at the first unexpected answer (a02-os pattern).
- Laptop deps: Python 3, libusb, a built `actions_flash` checkout
  (ilyakurdyukov), `arm-none-eabi-objdump` for the gate.
- The ADFU recovery VID:PID for M3PL is **known: `10d6:10d6`** (human `adfu_reboot`
  test, 2026-12-20; [recovery.md](../recovery.md) §6). The script takes it as an argument.
- The fitted NAND ID is unknown until the hardware scan reports it; the flash driver
  (`fwscf644..655.bin`) is then selected from the FWSC table by the vendor's own
  `SERACH_ID` rule (128-byte record match, `rec[22]&8` gate, manufacturer table).
- The gate's patch sites are driver-specific: a02-os hard-codes them for
  `fwscf651.bin`. For M3PL they must be re-derived from the selected driver
  (objdump sweep for writes of opcode 0xd060 ERASE / 0x80 PROGRAM to +0x20 of NAND
  base 0xC0150000; no-op `bx lr` patches; dead-body reachability proof).

## Approaches

1. **Port a02-os gated dry-run to M3PL (chosen).** `adfu_prep` + `nand_gate` +
   `adfu_dryrun` semantics, M3PL artifacts from our verified stock DB. The only
   proven read-only guarantee we inherit; the gate re-derivation is done
   (2026-12-21, §Gate re-derivation result).
2. *Ungated read-only session (host command discipline only).* Load the stock driver
   with the vendor's own header patches and issue reads only. Cheaper, but the
   read-only property then rests on "we sent no write commands" instead of a proof;
   rejected — it weakens the one guarantee hard rule 2 cares about.
3. *Ghidra/REA-derived gate.* Same as 1 but using REA instead of objdump for patch
   sites. Optional accelerator once REA is installed; not a dependency.

## The parts (how)

- `tools/adfu_prep.py` (M3PL): port of a02-os prep — `search_id`, `mfp_data`,
  `fwsc_image` (erase flag 0, pin config from `INF_PARSE_CONFIG_INDEX`=51080 into
  `configbk.bin`, `INF_AUTOREBOOT`=1 @255, `INF_PROG_SPEEDUP`=1 @253), BREC assembly
  by flash type (`NumberD` = 0xF644..0xF655), LFI from `tools/repack.py`'s builder.
  M3PL values already confirmed from the DB: FWSC f644–f655 + cardfwsc, BREC
  brecf644–655 + cardbrec, PLOG `welcome.bin`, WELD `welcome.res`, ADFUS load
  address 0x118000 (`ADFUS.NumberB`).
- `tools/nand_gate.py`: port of the fail-closed scanner + an **audit mode** that runs
  the store sweep on an unpatched driver and prints the candidate ERASE/PROGRAM
  issuing functions, so patch sites can be derived per driver instead of guessed.
- `tools/adfu_dryrun.py` (M3PL): the read-only rehearsal — loader → HW scan (assert
  `HW` magic, record NAND ID) → known (SHA-256) and gated driver + chip record →
  read LFI head → read whole image → sector-diff vs rebuild → sha256; stops at first unexpected answer;
  power-cycle instructions at the end.
- Docs: this design, then results in STATUS.md / recovery.md §3.

## Gate re-derivation result (2026-12-21, REA + objdump)

**Confirmed** the two NAND-content-changing issuers are at the *same addresses as
A02* in every M3PL FWSC driver, and the a02-os `nand_gate.py` passes on a patched
M3PL driver:

- Erase issuer `FUN_00121fa0` — file `0x3fa0`, prologue `f0b587b0`
  (`push {r4-r7,lr}; sub sp,#28`), dead-body end `0x122044`. Writes opcode
  `0xd060` to NAND `+0x20`, arg `0x6068` to `+0x24`, trigger `+0x38 |= 1`.
  No-op stub `01207047` (`movs r0,#1; bx lr`).
- Program issuer `FUN_00122b44` — file `0x4b44`, prologue `70b53f4d`
  (`push {r4-r6,lr}; ldr r5,[pc]@0x122c44`), dead-body end `0x122c44`. Writes
  opcode `0x80` to `+0x20`, args `0x6c/0x8585/0x7565/0x10/0x60` to `+0x24..+0x34`,
  trigger `+0x38 |= 3`. No-op stub `00207047` (`movs r0,#0; bx lr`).

Evidence: Ghidra decompiles (REA `ev_7c7837f3…`, `ev_387f46df…`) cross-checked
against the objdump store sweep; `nand_gate.py` on a patched `fwscf644` returns
**VERDICT: PASS** (19 stores exempted in the two dead bodies, both unreachable).
The patch-site bytes are **byte-identical across all 12** `fwscf644`–`fwscf655`.

**Confirmed — the A02 two-stub patch is NOT sufficient for all 12.** A per-driver
sweep of every store to NAND `+0x20` shows 9 of 12 drivers (`fwscf645-648`,
`fwscf650`, `fwscf652-655`) carry **extra NAND-command writers** in the
`0x1236xx`–`0x123axx` region that the A02 stub set does not cover; the gate fails
closed on them (UNRECOGNIZED/UNRESOLVED opcodes `0x36 0x55 0x16 0x37 0xc55c 0x53
0xb6 …`). Only `fwscf644`, `fwscf649`, `fwscf651` pass as-is (649/651 add a safe
`0xef` vendor-read).

**Confirmed (2026-12-21, REA + objdump) — the extra opcodes are controller
reconfiguration, not content changes.** The open RE sub-task is resolved: every
extra NAND-command writer in the 9 failing drivers is a save-config-issue-restore
reconfiguration routine around a shared init, and none of the extra opcodes is
erase (`0xd060`) or program (`0x80`) — the only two content-changing opcodes in the
a02-os ground-truth table (`nand_gate.py`). Two independent lines of evidence:

1. **Opcode level.** The a02-os store sweep (`work/probe/writer_funcs.py`, output
   `/tmp/opencode/writer_funcs.out`) attributes all 45 extra `+0x20` stores across
   the 9 failing drivers to 16 distinct opcodes; none is `0xd060`/`0x80`. (A `0x4b`
   seen earlier is an argument word at `+0x24`, not an opcode.)
2. **Pattern level (RE).** Ghidra decompile + objdump show each issuing function
   saves the NAND control word, reconfigures, then restores:
   - **Cluster A** (`fwscf645/646/647/648/655`): init `0x123698` saves the control
     word, issues `0x36`/`0x55`-loop/`0x16` (+ per-driver `0x37`/`0xc55c`/`0xb3`/
     `0x5d26`/`0x17`/`0x04`/`0x19`/`0x38`/`0xa1`), then restores. `fwscf645`
     decompile REA `ev_91ecaa9a…`; `fwscf646` (`0xc55c` one-shot issuer +
     `FUN_001236b8` save-restore) REA `ev_616ef14d…`; `fwscf647` objdump
     (save-restore).
   - **Cluster B** (`fwscf650/652/653`): each calls the shared init `0x123698`,
     issues `0x3b`/`0xb9`/`0x53`/`0xb6` (args `0x62`/`0x6b`), then restores.
     `fwscf650` objdump (save-config-issue-restore).
   - **`fwscf654`** (file `0x056e0`/`0x056fe`): its 2 issuers are *parameterized*
     (`mov r4,r0; str r4,[base,#0x20]`), so the static sweep reports UNRESOLVED.
     Caller-trace of every direct call site shows the opcode argument is only ever
     `0x25 0x26 0x2d 0x55 0x5c 0x5d 0xc5` (plus the already-safe `0xef 0xff`),
     never `0xd060`/`0x80`; the erase/program opcodes are issued by the separate
     patched stubs (`0x03fa0`/`0x04b44`), not through these helpers.

| cluster | drivers | extra opcodes | class |
|---|---|---|---|
| A | 645/646/647/648/655 | `0x36 0x55 0x16 0x37 0xc55c 0xb3 0x5d26 0x17 0x04 0x19 0x38 0xa1` | safe — reconfig |
| B | 650/652/653 | `0x3b 0xb9 0x53 0xb6` | safe — reconfig |
| 654 | 654 (parameterized) | `0x25 0x26 0x2d 0x55 0x5c 0x5d 0xc5` | safe — reconfig (caller-trace) |

**Gate implication (resolved 2026-12-21: extend — safety-critical).**
The extra opcodes are proven safe, so the fail-closed gate can be extended by
recognizing them — a vocabulary fix, not a safety weakening:
- **Extend (chosen):** add the proven-safe reconfig opcodes to the gate's
  recognized set. Covers 11 of 12 drivers. `fwscf654` is the exception — its
  parameterized stores can't be resolved statically, so it needs an exemption if
  it is the fitted driver; scoped to its two parameterized issuers' unresolved
  `+0x20` opcode stores (what the caller-trace proves), not the whole function
  (2026-12-21 review).
- **Restrict:** dry-run only the 3 drivers that pass as-is (`fwscf644/649/651`).
  Simpler, but the fitted driver is unknown and 9 of 12 would be excluded.

The fitted driver is revealed by the dry-run's hardware scan regardless; keep the
dry-run fail-closed until the gate on the selected driver passes.

## What a write does

**Confirmed** by static analysis of `fwscf651.bin` (load address `0x11E000`), the loader and the vendor script. On hardware, one
session completed and reset the settings ([recovery.md](../recovery.md#6-result-of-the-human-test)). [`tools/adfu_flash.py`](../../tools/adfu_flash.py) is built on these facts.

- **Image write** (`0xC0000000` + sector, `0x1207a8`). It writes whole 16 KB pages and returns an error for a start sector that is not
  on a page. Each new block erases the old one. A write to sector 0 also puts shifted data at the start of the second firmware
  copy (`0x11e916`), so neither copy is complete until the write ends.
- **Final step** (`0xFF000000`, `0x11e8ea`). It saves the block map, fills the 12 MB settings area with `0xFF` ("clear vram") and
  checks the checksums of the first firmware copy ("FW check"). If the check fails, it **erases blocks 0-3** of the NAND
  (`0x11e766`), where the boot records are. The tool compares the read-back first and does not run this step on a mismatch.
- **Last settings sector.** The driver takes it from RAM at `0x100400`. When byte 509 there is 0, it keeps the sector that is on
  the NAND (`0x11e7d8`). The vendor script sends this buffer to `0x9FC25400`; the tool writes it to `0x100400`.
- **Errors.** The loader reports a failed write in the USB status byte, which `actions_dump` does not check. Only the read-back shows it.
- **Boot records.** The vendor script also writes both; the tool leaves them alone. The boot record holds the image size, so the
  image must have the same size as the one on the player.

## What's left to the builder

- ~~Exact patch sites + dead-body ends for the selected M3PL driver~~ Derived
  (above). ~~Remaining: classify the extra `0x1236xx` writers~~ Done (above): all
  extra opcodes are safe controller-reconfiguration. ~~Remaining: pick the gate
  route (extend vs restrict)~~ Done: **extend** (2026-12-21); implementation plan
  committed ([2026-12-21-nand-gate.md](../superpowers/plans/2026-12-21-nand-gate.md))
  — the safe opcodes + the scoped `fwscf654` exemption are specified there.
- ~~Default ADFU VID:PID once the human's `lsusb` answers.~~ Known: `10d6:10d6` (2026-12-20).
- Chip id for `actions_dump` (A02 uses `chip 2157`; M3PL platform string `us215a`
  suggests the same family — treat as an argument, verify from the scan).

## Session procedure (human, Linux laptop)

1. Charge the player. Enter recovery with the software switch; there is no button
   entry on the M3PL (corrected 2026-12-20): `actions_dump --id 10d6:1101 adfu_reboot`,
   then `lsusb` for the ADFU PID. **Confirmed working 2026-12-20** (`10d6:1101` →
   `10d6:10d6` → `10d6:1101`; [recovery.md](../recovery.md) §6).
2. `python3 tools/adfu_dryrun.py <stock.fw> <workdir>` — gate must print PASS first.
3. On completion: power switch OFF, unplug, replug, ON.
4. Record sha256 + sector-diff in STATUS.md; the dump becomes the hard-rule-2 backup.