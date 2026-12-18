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
- CPU: **ARM Thumb-2 (Cortex-M class)** — instruction patterns in `ADFUS.BIN` (ADFU download loader), `PLOG/welcome.bin`, `HWSC/nandhwsc.bin`.
- OS: **proprietary Actions USDK blob environment — not Android, not Linux.** No kernel/init/filesystem in any of the 174 extracted files; `.ap`/`.sty`/`.drv` module architecture.

**Hypothesis:** the commercial part number behind `us215a` is an Actions ATS215x/ATJ215x-class part (community toolkit `zanzipanzi/atj2157-player-toolkit` suggests the family), exact core Cortex-M3 vs M4 unknown. Would confirm: board photo of the SoC marking; Ghidra/REA disassembly of ADFUS.BIN.

## USB modes

**Confirmed (from the tool, not the device):** the tool handles three device classes: MSC (normal mass storage), ADFU (Actions firmware download mode) and HID.

**Confirmed (from the vendor PDF):** forced update: hold Play about 10 seconds while connected to the PC. Not yet tested on hardware.

**Open:** the device's actual VID:PID in normal and forced-update modes. The decrypted firmware's `FWIM/config.bin` contains `0x10D6` and `0x1101` (Actions VID + a PID) plus `ACTIONS USB DISK FOB 2.00` / `ACTIONS USB DISK CDROM 1.00` strings — **hypothesis** that normal mode presents `10D6:1101`; would confirm: human `lsusb`.

## Firmware image container

**Confirmed.** `AGPTEK-M3PL(20250704) ` (51,116,032 bytes):

- Bytes 0x00-0x0E: `11 22 33 44 55 66 77 88 99 aa bb cc dd ee ff`, then `75 00 f8 0b 03 00 02 00 00`.
- Shannon entropy is 8.00 bits/byte in every 1 MiB window. No 4 KiB block has fewer than 64 distinct byte values. `strings -n 8` finds only noise.

**Resolved (2026-12-18):** the payload is an **Actions FWU v3** container — ECIES session-key envelope + RC4 body; the body is a SQLite firmware database (174 files, 141 `FWIM` modules). Full format, key derivation and verification in [INVESTIGATION.md](../INVESTIGATION.md); decryptor: [`tools/fwu.py`](../../tools/fwu.py).
