# Status

Last updated: 2026-12-18 (Phase 5 vetting session).

## Confirmed

- SoC vendor is Actions Semiconductor; flashing uses ADFU ([platform.md](platform.md)).
- Firmware 20250704 hashed ([firmware-manifest.md](../firmware-manifest.md)).
- Firmware image is an **Actions FWU v3 container**: ECIES session envelope (233-bit binary curve) + RC4 body; body is a SQLite firmware database with 174 files (141 `FWIM` modules, ADFU loader, NAND ID tables). Decryptor: [`tools/fwu.py`](../tools/fwu.py), verified against the AGPTEK A02 stock firmware and the a02-os hash pins. Full log: [INVESTIGATION.md](../INVESTIGATION.md).
- Platform: `us215a` / `USDK130` SDK, ARM Thumb-2 (Cortex-M class) CPU, proprietary blob OS — not Android, not Linux ([platform.md](platform.md)).
- USB VID `10D6`, PID `1101` in the firmware's `config.bin`; **confirmed by human `lsusb`** in normal mode (2026-12-18).
- Phase 2 branch chosen: **RTOS blob**; the M3PL carries the same on-device updater pair a02-os reversed on the A02 — `FWIM/fwupdate.AP` + `FWIM/FWDec.al`; A02 flow is checksum-only, no signature. Plan approved: [strategy.md](strategy.md).
- **Phase 3 repack round trip** ([INVESTIGATION.md](../INVESTIGATION.md) §8): [`tools/repack.py`](../tools/repack.py) rebuilds the stock `.fw` byte-identically (both M3PL and A02), builds the LFI + UPGRADE.HEX with the updater's own checksum checks replayed; the A02 LFI dir sum `0x3f85b825` / size `0x383f800` equal the values a02-os read from a real player's NAND.
- **Phase 4 recovery doc drafted** ([recovery.md](recovery.md)): vendor forced-flash procedure from the upgrade PDF (Play ~10 s while connected; FLASH擦除 must stay unchecked; the tool's replace dialog shows VID `10D6` PID `1101`, matching `config.bin`), plus the UPGRADE.HEX self-update and a02-os-proven ADFU rewrite paths.
- **Phase 5 first patch vetted** ([first-patch.md](first-patch.md)): `FWIM/alarm1.mp3` (alarm sound, loaded by name from `alarm.ap`) is the recommended data-only change; `tools/repack.py --replace NAME=PATH` builds patched UPGRADE.HEX, verified identity- and delta-clean against the stock build.

## Open

- Commercial SoC part number and exact ARM core (board photos / REA).
- Fitted NAND flash part (board photos / `flash_id.bin` table analysis).
- Device VID:PID in ADFU / forced-update mode (human `lsusb`; normal mode confirmed `10d6:1101` on 2026-12-18).
- Device-side acceptance of a built UPGRADE.HEX (Phase 4/5: recovery doc + first patch flash).
- **Phase 4 exit:** human confirms a stock reflash worked ([recovery.md](recovery.md) §6).
- **Phase 5 exit:** human flashes the patched UPGRADE.HEX, confirms the new alarm sound and the revert ([first-patch.md](first-patch.md)).
- Whether a read-only flash dump is possible over ADFU.

## Next (needs the human)

1. ~~Review and approve strategy.md~~ **Approved 2026-12-18** ([strategy.md](strategy.md)).
2. ~~`lsusb` normal mode~~ done: `10d6:1101` (2026-12-18). Remaining: `lsusb` in forced-update mode (hold Play ~10 s while connected) — the ADFU PID the dump port needs.
3. Board photos showing the SoC and flash chip markings.
4. Device's current firmware version (from its settings screen; expect `1.56`).
5. Decide on REA install ([rea.md](rea.md)).
6. Phase 4 test: run the recovery paths in [recovery.md](recovery.md) §5 on a healthy unit and record the outcome in §6.
7. Phase 5 test: flash the patched `UPGRADE.HEX` (new `alarm1.mp3`), confirm the alarm sound and the revert ([first-patch.md](first-patch.md)).