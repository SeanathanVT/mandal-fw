# Design: M3PL read-only ADFU dry-run tool

Status: build spec. RE and safety background: [adfu-dump-design.md](../../research/adfu-dump-design.md). The NAND safety gate is merged ([tools/nand_gate.py](../../../tools/nand_gate.py), PR #1); this tool is the session orchestration that reuses it.

## Intent and why

Hard rule 2 requires a verified backup before any patch work: a full read-only flash dump, or a verified stock package plus a tested reflash path. We have the second but not the first. This tool produces the first: a full read-only NAND (LFI) dump over ADFU that never touches NAND, and it reports the unit's real fitted NAND ID (which narrows the fitted-NAND hypothesis without board photos). It reuses the already-merged, proven components (FWU decryptor, repacker/LFI builder, NAND safety gate) and adds only the session orchestration.

## Goals

1. `tools/adfu_prep.py`: prepare the session files: the 128-byte chip record (the vendor's chip-record search rule), the read-only gated flash driver, and the expected LFI image.
2. `tools/adfu_dryrun.py`: drive the read-only session and read the whole LFI back; print a sector-diff against our rebuild and a sha256.
3. Fail closed: the gate must print PASS on the selected driver before that driver is loaded onto the player; the session stops at the first unexpected answer.
4. Capture the unit's NAND ID from the hardware scan.

## Non-goals

- Writing anything to NAND (flash, erase, finalize). The a02 `adfu_flash.py` write path stays out.
- Booting custom firmware; Windows tool support; REA/Ghidra as a hard dependency.
- Re-porting a02's `a02fw`, `nand_gate`, or `vendor_driver`: the M3PL equivalents are merged or out of scope (see the port mapping).

## Anti-goals

- Any code path that can erase or program NAND during the dump session.
- Running vendor binaries on the analysis host; committing vendor firmware.

## Constraints

- Hard rule 1: the human executes the device session; the agent only prepares and reviews.
- Laptop deps: Python 3, libusb, a built `actions_dump` checkout (ilyakurdyukov), `arm-none-eabi-objdump` for the gate.
- The ADFU recovery VID:PID is known: `10d6:10d6`; the script takes it as an argument.
- The fitted NAND ID is unknown until the hardware scan reports it; the flash driver (`fwscf644`..`655`) is then selected from the FWSC table by the vendor's own chip-record search rule (a02-os spells this `SERACH_ID`; that spelling is unverified, the vendor script is not dumped).
- Firmware is untrusted: extract and analyze under `work/` only; never run an extracted binary on the host.

## Approach

Port the a02-os gated dry-run (approach 1, chosen in the research doc). The M3PL firmware database has the same schema as the A02, so the sequence logic ports nearly verbatim. The key difference from a02-os: reuse the merged M3PL tools instead of duplicating a02's library, and make the flow scan-first because the fitted NAND ID is not known ahead of time.

## Port mapping (a02 reference to M3PL)

| a02 reference | M3PL | Action |
|---|---|---|
| `a02fw.FirmwareDB` (`.value`/`.files`) | `repack.FirmwareDB` | Reuse (merged) |
| `a02fw.build_lfi` | `repack.build_lfi` | Reuse (merged) |
| `a02fw.sha256` | `repack.sha256` | Reuse (merged) |
| `a02fw.NAND_ID` (hardcoded) | hardware scan, then `db.files("NAND_ID")` | Scan-first, see flow |
| `nand_gate.py` (+ `patch_driver`, audit) | `nand_gate.py` | Reuse (merged) |
| `paths.py` | folded into `adfu_dryrun.py` | Port: `ACTIONS_DUMP_DIR` read inline; no separate module |
| `adfu_prep.py` (`search_id`, `mfp_data`, `fwsc_image`, `brec_image`) | `tools/adfu_prep.py` (new) | Port |
| `adfu_dryrun.py` | `tools/adfu_dryrun.py` (new) | Port with the scan-first flow |
| `adfu_flash.py` (write path) | none | Skip (non-goal) |
| `vendor_driver.py` (fetch + read-only copy) | none | Skip: fetching is the human's job (see firmware-manifest.md); `nand_gate.patch_driver` already makes the read-only copy |

## Session flow (scan-first)

Unlike a02 (which hardcodes the fitted NAND ID and preps up front), the M3PL fitted ID is only known after the hardware scan, so driver selection and gating happen mid-session:

1. Load the loader to `0x118000` via `actions_dump`: the M3PL firmware's own `ADFUS.BIN` (extracted from the DB, sha256 `3ae0cabb…`, the ADFU download-mode loader), not the actions_dump checkout's generic `payload_arm/adfus.bin`.
2. Hardware scan (`nandhwsc.bin`): assert the `HW` magic, record the NAND ID and the chip-record parameter address.
3. Chip-record search: `search_id(NAND ID)` selects `fwscfXXX` and the 128-byte chip record.
4. Patch the selected driver (erase/program become no-op stubs) and run the gate; it must PASS before the driver is loaded.
5. Build the BREC and FWSC images from the scanned ID and the selected driver.
6. Load the gated driver and the chip record.
7. Read the LFI head and report any difference from the expected image. This is informational, never a stop condition: the per-unit serial (`0x4F`), UID (`0x50`) and capacity fields legitimately differ from the stock rebuild.
8. Read the whole LFI and save it as the run's backup (unconditional); print the sector-diff and sha256.

The session stops at the first unexpected answer (HW-magic mismatch or gate failure) and ends with power-cycle instructions (switch OFF, unplug, replug, ON). Each run writes its backup and session files to a timestamped directory `work/adfu-dryrun/<ISO 8601>/` (e.g. `2026-12-22T14-30-00/`), so backups accumulate instead of overwriting.

## Testability without a device

- Pure prep logic (`search_id`, `mfp_data`, `fwsc_image`, `brec_image`): unit-testable against the stock DB under `work/`, the same way the gate was tested.
- Chip-record search (driver selection): the plan tests the manufacturer table against the on-hand M3PL `flash_id.bin` offline, fail-closed if a NAND ID does not map to one of the known 12 drivers, before any device session. A wrong table wastes a session; it is not a safety hole (the gate still proves the selected driver read-only).
- Dry-run orchestration: testable with a mock `actions_dump` that emits canned hexdumps.
- The gate: already tested and merged.
- The real device session: human-only (hard rule 1). The script must be safe to run as-is (gate-first, stop-on-unexpected).

## Left to the builder

- Exact wiring: one `adfu_dryrun.py` that imports `adfu_prep`, versus invoking `adfu_prep.py` as a subprocess. The research doc names both files; the plan decides the wiring.
- Gate invocation: subprocess matching the a02 pattern (run `nand_gate.py`, require `VERDICT: PASS`) versus importing it. Prefer matching the a02 reference unless there is a reason not to.
- Chip id argument for `actions_dump`: A02 uses `chip 2157`; the M3PL platform string `us215a` suggests the same family. Treat as an argument and verify from the scan.
- Whether to pre-gate all 12 drivers up front, or gate on demand after the scan selects one.
- The chip-record parameter address and ADFUS load address for M3PL (A02 uses `0x125400` / `0x118000`, both ATJ2157-family): confirm from the hardware scan rather than assuming.

## Docs

This spec; then results recorded in [STATUS.md](../../research/STATUS.md) and [recovery.md](../../recovery.md) section 3 / section 6.
