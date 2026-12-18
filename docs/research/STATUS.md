# Status

## Confirmed

- SoC vendor is Actions Semiconductor; flashing uses ADFU ([platform.md](platform.md)).
- Firmware 20250704 hashed ([firmware-manifest.md](../firmware-manifest.md)).
- Firmware image payload has uniform 8.00 bits/byte entropy and no plaintext.

## Open

- SoC part number, CPU architecture, OS type.
- Firmware container format and integrity scheme.
- Device VID:PID in normal and ADFU modes.
- Whether a read-only flash dump is possible over ADFU.

## Next (needs the human)

1. `lsusb` (or Windows Device Manager hardware IDs) with the player in normal mode, then in forced-update mode (hold Play ~10 s while connected).
2. Board photos showing the SoC and flash chip markings.
3. Device's current firmware version (from its settings screen).
4. Decide on REA install ([rea.md](rea.md)).
