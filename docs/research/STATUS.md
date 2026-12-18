# Status

Last updated: 2026-12-18 (Phase 2 strategy session).

## Confirmed

- SoC vendor is Actions Semiconductor; flashing uses ADFU ([platform.md](platform.md)).
- Firmware 20250704 hashed ([firmware-manifest.md](../firmware-manifest.md)).
- Firmware image is an **Actions FWU v3 container**: ECIES session envelope (233-bit binary curve) + RC4 body; body is a SQLite firmware database with 174 files (141 `FWIM` modules, ADFU loader, NAND ID tables). Decryptor: [`tools/fwu.py`](../tools/fwu.py), verified against the AGPTEK A02 stock firmware and the a02-os hash pins. Full log: [INVESTIGATION.md](../INVESTIGATION.md).
- Platform: `us215a` / `USDK130` SDK, ARM Thumb-2 (Cortex-M class) CPU, proprietary blob OS — not Android, not Linux ([platform.md](platform.md)).
- USB VID `10D6`, PID `1101` appear in the firmware's `config.bin` (normal-mode guess, pending device check).
- Phase 2 branch chosen: **RTOS blob**. The M3PL carries the same on-device updater pair a02-os reversed on the A02 — `FWIM/fwupdate.AP` (76,800 B) + `FWIM/FWDec.al`; A02 flow is checksum-only, no signature. Plan drafted in [strategy.md](strategy.md), **awaiting human approval**.

## Open

- **Strategy approval** ([strategy.md](strategy.md)) — gates Phase 3.
- Commercial SoC part number and exact ARM core (board photos / REA).
- Fitted NAND flash part (board photos / `flash_id.bin` table analysis).
- Device VID:PID in normal and ADFU modes (human `lsusb`).
- LFI / UPGRADE.HEX repack round trip (Phase 3): build from the FWIM set, byte-identical no-op verification.
- Whether a read-only flash dump is possible over ADFU.

## Next (needs the human)

1. Review and approve [strategy.md](strategy.md) (or request changes).
2. `lsusb` (or Windows Device Manager hardware IDs) with the player in normal mode, then in forced-update mode (hold Play ~10 s while connected).
3. Board photos showing the SoC and flash chip markings.
4. Device's current firmware version (from its settings screen; expect `1.56`).
5. Decide on REA install ([rea.md](rea.md)).