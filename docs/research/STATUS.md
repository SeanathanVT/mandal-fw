# Status

Last updated: 2026-12-19 (module-firmware encryption attacked: host-decrypt ruled out, module-decrypt confirmed; key is hardware-only).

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
- **NAND/boot analysis** ([nand-boot-analysis.md](nand-boot-analysis.md)): flash_id.bin (287 records, 53 gated) is byte-identical across 4 firmware versions (2024-04 → 2025-07); BREC/FWSC structure stable; key derivation consistent.
- **ADFU trigger investigation** ([adfu-dump-design.md](adfu-dump-design.md)): **dead** — human test (power off → hold Play → plug in USB) shows the device enumerates as `10d6:1101` (normal MSC mode), not an ADFU PID. The M3PL does not have a button-triggered ADFU mode like the A02. The update is always initiated through the vendor tool's protocol over normal USB. The "read-only ADFU dump" approach is not viable.
- **REA/Ghidra installed and proven** ([rea.md](rea.md)): Ghidra 12.2 + JDK 25 + locally built linux/arm64 native decompiler (official archive ships none); `rea doctor` healthy. First RE pass ([module-re.md](module-re.md)): `.ap` container format decoded (code at file 0x2800 → 0x110000, data → 0x200000); `fwupdate.AP` names the package components (`UPGRADE HEX`, `BTUPG.HEX`, `FWIMAGE FW`, `FLASH_IDBIN`, `CARDBREC`) and its module deps; `alarm.ap`'s `alarm1.mp3` string confirmed at offset 0x42ac = 17068; Thumb-2 confirmed end-to-end (136 functions decompiled, 0 failures).
- **Dev-env persistence** (2026-12-19): the container is ephemeral and only `/root` persists — REA/Ghidra/JDK/registration now live under `/root/opt` + `/root/.config` + `/root/.npm`; [`tools/bootstrap-dev-env.sh`](../tools/bootstrap-dev-env.sh) rebuilds from zero (sha256-pinned, idempotent, tested).
- **Device firmware version** (human, 2026-12-19): Settings → About Player → System Info reports `Ver: AGP-M3-V1.0`, `Date: 2025-07-04` — the unit runs the exact 20250704 build analyzed here.
- **Validation algorithm resolved** ([module-re.md](module-re.md) cross-device diff): M3PL `fwupdate.AP` + `FWDec.al` are the same code as the A02 a02-os reversed (FWDec byte-identical; the fwupdate diff is build layout + three UI strings). Checksum-only, no signature, applies to M3PL.
- **Bluetooth stack mapped** ([bluetooth.md](bluetooth.md)): two-chip design — main SoC (`us215a`, ARM Thumb) runs the BT UI (`bt.ap`) + a thin UART host engine (`btengine.ap`); the actual BT stack (A2DP/AVRCP/HFP) lives in a separate **Actions ATS2851** module over UART @ 115200, detected by an `"ATS2851"` name match. AVRCP is used for **absolute volume only** (`BTSTACK_AVRCP_VOLUME_SYNC=1`; engine maps 0–31 → 0–127). The module firmware `BTUPG.HEX` is referenced but **not** in the package. **Koensayr-style AVRCP-metadata patching is not viable** — the AVRCP stack is in the closed module, not the patchable host (unlike Koensayr's host-side MediaTek stack). Device names itself "us215a蓝牙发射机" (Bluetooth **transmitter**) → A2DP source role.
- **AVRCP metadata: empirically confirmed absent** (human field test, 2026-12-19): the stock M3PL serves **no** AVRCP track metadata. M3PL ↔ Sonos A2DP link up and audio plays; the Sonos is an independently verified AVRCP 1.6 controller (shows metadata from iPhone, Android, and a Koensayr-patched Y1); test tracks verified properly tagged (title/artist/album). Despite all three, the Sonos showed no track info from the M3PL. Confirms the RE verdict in [bluetooth.md](bluetooth.md): the AVRCP stack is module-resident in the closed `BTUPG.HEX` and the host protocol carries no metadata command, so the capability is not live in stock firmware and Koensayr-style host patching cannot enable it. (PDU-level `btmon` capture not completed — the M3PL would not link to the Linux box — but behavioral result + proven-valid CT is conclusive at the behavioral level.)

- **Module-firmware encryption: host-decrypt ruled out, module-decrypt confirmed** ([bt-upgrade-format.md](bt-upgrade-format.md) §Host-decrypt vs module-decrypt). The host streams `btupg.hex` as an opaque blob: no host module has any AOTA vocabulary, the host's only decryptor (`FWDec.al`) is FWU v3 ECDH-envelope+RC4 and AOTA has no envelope, all five partition CRC32s are over the **ciphertext** (re-verified), and the container is self-describing for the module bootloader. The partition **key is not recoverable in software** from what we hold — candidate sources (module ROM / `mbrec.bin` / header-derived) are all hardware-or-known-plaintext gated. Community RE (same platform) points to an on-die AES unit with the key in ROM. **Software-only decryption of `zephyr.bin` is closed absent new evidence.**

## Open

- Commercial SoC part number and exact ARM core — board inspection declined (2026-12-19); remains Hypothesis, no known confirmation path.
- **ATS2851 module partition key** — module-side, hardware-gated (ROM AES key / chip-whisperer extraction, or a known-plaintext sample / key leak). No software path. See [bt-upgrade-format.md](bt-upgrade-format.md).
- Fitted NAND flash part: one of 53 gated records in flash_id.bin — same constraint (no board access); ADFU path dead.
- Device VID:PID in ADFU / forced-update mode (human `lsusb`; normal mode confirmed `10d6:1101` on 2026-12-18).
- Device-side acceptance of a built UPGRADE.HEX (Phase 4/5: recovery doc + first patch flash).
- **Phase 4 exit:** human confirms a stock reflash worked ([recovery.md](recovery.md) §6).
- **Phase 5 exit:** human flashes the patched UPGRADE.HEX, confirms the new alarm sound and the revert ([first-patch.md](first-patch.md)).

## Next (needs the human)

1. ~~Review and approve strategy.md~~ **Approved 2026-12-18** ([strategy.md](strategy.md)).
2. ~~`lsusb` normal mode~~ done: `10d6:1101` (2026-12-18). **ADFU trigger uncertain:** the PDF's "long-press Play ~10 s" is a driver-install fallback for unrecognized devices, not an ADFU entry; the M3PL vendor tool works over normal USB (MSC mode). The M3PL may not have a button-triggered ADFU mode like the A02 (`10d6:10d6`). Pending investigation.
3. ~~Board photos showing the SoC and flash chip markings~~ Declined — the device will not be taken apart (2026-12-19); SoC/NAND part numbers remain open.
4. ~~Device's current firmware version~~ Done 2026-12-19: `Ver: AGP-M3-V1.0`, `Date: 2025-07-04` — matches the analyzed 20250704 build.
5. ~~Decide on REA install~~ **Done 2026-12-19** ([rea.md](rea.md)); MCP tools need an OpenCode restart to appear in a session started before the install.
6. Phase 4 test: run the recovery paths in [recovery.md](recovery.md) §5 on a healthy unit and record the outcome in §6.
7. Phase 5 test: flash the patched `UPGRADE.HEX` (new `alarm1.mp3`), confirm the alarm sound and the revert ([first-patch.md](first-patch.md)).