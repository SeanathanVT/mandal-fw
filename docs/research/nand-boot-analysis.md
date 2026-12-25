# NAND & Boot Chain Analysis (Static)

Status: **completed** (2026-12-18). Cross-validated across 4 firmware versions (2024-04 → 2025-07). No device needed.

## Cross-validation

All 4 M3PL firmware versions are structurally identical:

| Version | Size | flash_id.bin | BREC | FWSC | FWIM |
|---------|------|--------------|------|------|------|
| 20240411 | 55,334,912 | 37,248 B, 287 recs | 13 files | 13 files | 141 |
| 20240621 | 55,756,800 | 37,248 B, 287 recs | 13 files | 13 files | 141 |
| 20240812 | 58,120,192 | 37,248 B, 287 recs | 13 files | 13 files | 141 |
| 20250704 | 51,116,032 | 37,248 B, 287 recs | 13 files | 13 files | 141 |

**Confirmed:** flash_id.bin is byte-identical across all versions (sha256 `949c32889ccd905c...`). BREC and FWSC file names are identical. Key derivation (FWU v3) works consistently.

## flash_id.bin structure

**Header (512 bytes):** page/sector geometry, ECC strength, vendor-specific params.

**Records (287 × 128 bytes):**
- [0:8]: NAND ID (manufacturer + device ID)
- [8:24]: geometry/ECC parameters (page size, sectors, ECC strength)
- [22]: flags byte (bit 3 = supported/gated)
- [24:128]: vendor-specific params, reserved

**NAND records by manufacturer** (first ID byte; names from Linux `NAND_MFR_*`):

| ID byte | Manufacturer | All 287 records | Gated (53) |
|---|---|---|---|
| `0x98` | Toshiba | 71 | 17 |
| `0xad` | Hynix | 50 | 8 |
| `0xec` | Samsung | 48 | 4 |
| `0x2c` | Micron | 45 | 7 |
| `0x89` | Intel | 25 | 4 |
| `0x20` | STMicro | 23 | 0 |
| `0x45` | SanDisk | 18 | 13 |
| `0x92` | EON | 2 | 0 |
| `0xef` | Winbond | 2 | 0 |
| `0xc2` | Macronix | 1 | 0 |
| `0x01` | AMD | 1 | 0 |
| `0x9b` | ATO | 1 | 0 |

**Hypothesis:** the M3PL's fitted NAND is one of the 53 gated records. Board inspection declined (2026-12-19); the ADFU entry switch is now confirmed (2026-12-20), so the dry-run backup will report the fitted NAND ID.

## BREC (Boot Record) structure

13 files: `brecf644.bin` … `brecf655.bin` + `cardbrec.bin`.

**NumberD values:** 63044–63061 (0xF644–0xF655) — these are the flash type codes. The BREC files are named after the low bytes of these codes (f644–f655).

**Relationship to flash_id.bin:** the flash_id.bin records map NAND IDs to these flash type codes. The exact mapping is not yet decoded (would require reverse-engineering the FWSC driver or the vendor tool's ID-matching logic).

## FWSC (Flash Driver) structure

13 files: `fwscf644.bin` … `fwscf655.bin` + `cardfwsc.bin`.

These are the flash drivers loaded during an ADFU session. Each driver corresponds to a flash type (f644–f655). The driver is selected by the vendor's `SERACH_ID` rule (128-byte record match, `rec[22]&8` gate, manufacturer table).

**Gate re-derivation (2026-12-21):** the NAND erase/program issuers sit at the same addresses as A02 in all 12 drivers, and the a02-os gate passes on a patched `fwscf644`; the 9 drivers' extra NAND-command writers are classified safe (controller-reconfiguration, not content-changing). Details + evidence: [adfu-dump-design.md](adfu-dump-design.md) §Gate re-derivation result.

## Open questions

1. **Which flash type (f644–f655) is the M3PL's fitted NAND?** Open — board inspection declined; the ADFU entry switch is confirmed (2026-12-20), so the dry-run backup will report it.
2. **Exact mapping from flash_id.bin records to BREC/FWSC flash types.** Would require RE of the FWSC driver or the vendor tool.
3. **ADFU mode trigger mechanism.** Resolved (2026-12-20): ADFU is software-triggered via the vendor tool's `CCommUSB::SwitchToAdfu` — not buttons. The a02-os assumption of a button-triggered ADFU mode does not hold for the M3PL. The community `0xcc`-then-`0xcb` switch works on the M3PL (`10d6:1101` → `10d6:10d6`); see [adfu-dump-design.md](adfu-dump-design.md).

## References

- a02-os `tools/flash/adfu_prep.py`: vendor ADFU procedure (port target)
- a02-os `tools/unbrick/nand_gate.py`: fail-closed read-only proof (gate semantics)
- [strategy.md](strategy.md): Phase 2 branch decision (RTOS blob, Actions us215a)
- [recovery.md](../recovery.md): recovery paths (vendor forced-flash, UPGRADE.HEX self-update)