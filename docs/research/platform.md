# Platform

## SoC vendor: Actions Semiconductor

**Confirmed.** The bundled flashing tool is Actions' production tool:

- MSI title "Tablet Product Tool"; the PDF names the Start-menu group "Actions Audio Product Tool".
- Tool binaries contain `CopyRight (c) 2016, Actions reserved` and update URLs under `upd.actions-semi.com`.
- Driver strings `usb\vid_10d6&pid_fe02` and `usb\vid_10d6&pid_ff76`. `10d6` is Actions' USB vendor ID.
- Tool config: `DEVICE=MSC;ADFU;HID`, plus `CFG_BT_MAC` and `OptBTMAC` (Bluetooth MAC provisioning). `ADFUWrite`, `ADFURead`, `ADFU_UPGRADE` strings in the binaries.

Evidence: `strings -a -el` and plain `strings` over the files unpacked from `MSI.CAB` (tool V2.10.07, hashes in [firmware-manifest.md](../firmware-manifest.md)).

## SoC part, CPU architecture, OS

**Confirmed (2026-12-18, from the decrypted firmware — see [INVESTIGATION.md](../INVESTIGATION.md)):**

- Platform string `us215a` (`FW_TYPE` table = `US215A`; the string also appears in `FWIM/config.bin`). SDK: `USDK130`, SDK build `20121228_SVN9494_Formal_AddUHost`, firmware version `1.10` + `1.56`.
- CPU: **ARM Thumb-2 (Cortex-M class)** — instruction patterns in `ADFUS.BIN` (ADFU download loader), `PLOG/welcome.bin`, `HWSC/nandhwsc.bin`. **Upgraded 2026-12-19:** full Ghidra decode of `ADFUS.BIN` (42 functions) and `fwupdate.AP` (94 functions) confirms valid Thumb-2 end-to-end — see [module-re.md](module-re.md).
- OS: **proprietary Actions USDK blob environment — not Android, not Linux.** No kernel/init/filesystem in any of the 174 extracted files; `.ap`/`.sty`/`.drv` module architecture.

**Confirmed (vendor statement):** the main SoC is an Actions 2157. The AGPTEK M3PL firmware page states "Master control: 2157" (20240411 entry, [vendor page](https://www.agptek.com/blog/m3pl-firmware-upgrade/), fetched 2026-12-25). **Hypothesis (strong):** the exact part is the ATJ2157, a Cortex-M4F per `zanzipanzi/atj2157-player-toolkit`. An `adfu_info` chip query (`0x3051` = ATJ2157) would confirm it on the unit. Board inspection declined (2026-12-19). (The Ghidra/REA disassembly part of the old confirmation list is done — [module-re.md](module-re.md); it confirms Thumb-2 but not the exact core.)

## USB modes

**Confirmed (from the tool, not the device):** the tool handles three device classes: MSC (normal mass storage), ADFU (Actions firmware download mode) and HID.

**Confirmed (from the vendor PDF):** forced update: hold Play about 10 seconds while connected to the PC. Not yet tested on hardware.

**Confirmed (2026-12-18, human `lsusb`):** normal mode (USB storage mounted) presents `10d6:1101` — matching `config.bin` and the tool's replace dialog. Linux names that PID "D-Wave 2GB MP4 Player / AK1025 MP3/MP4 Player" (a shared Actions alias, not our model). **Resolved 2026-12-20:** ADFU mode presents `10d6:10d6` (reached via the community software
switch; human `adfu_reboot` test, [recovery.md](../recovery.md) §6).

## Firmware image container

**Confirmed.** `AGPTEK-M3PL(20250704) ` (51,116,032 bytes):

- Bytes 0x00-0x0E: `11 22 33 44 55 66 77 88 99 aa bb cc dd ee ff`, then `75 00 f8 0b 03 00 02 00 00`.
- Shannon entropy is 8.00 bits/byte in every 1 MiB window. No 4 KiB block has fewer than 64 distinct byte values. `strings -n 8` finds only noise.

**Resolved (2026-12-18):** the payload is an **Actions FWU v3** container — ECIES session-key envelope + RC4 body; the body is a SQLite firmware database (174 files, 141 `FWIM` modules). Full format, key derivation and verification in [INVESTIGATION.md](../INVESTIGATION.md); decryptor: [`tools/fwu.py`](../../tools/fwu.py).
