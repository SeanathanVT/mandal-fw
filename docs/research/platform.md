# Platform

## SoC vendor: Actions Semiconductor

**Confirmed.** The bundled flashing tool is Actions' production tool:

- MSI title "Tablet Product Tool"; the PDF names the Start-menu group "Actions Audio Product Tool".
- Tool binaries contain `CopyRight (c) 2016, Actions reserved` and update URLs under `upd.actions-semi.com`.
- Driver strings `usb\vid_10d6&pid_fe02` and `usb\vid_10d6&pid_ff76`. `10d6` is Actions' USB vendor ID.
- Tool config: `DEVICE=MSC;ADFU;HID`, plus `CFG_BT_MAC` and `OptBTMAC` (Bluetooth MAC provisioning). `ADFUWrite`, `ADFURead`, `ADFU_UPGRADE` strings in the binaries.

Evidence: `strings -a -el` and plain `strings` over the files unpacked from `MSI.CAB` (tool V2.10.07, hashes in [firmware-manifest.md](../firmware-manifest.md)).

## SoC part, CPU architecture, OS

**Open.** No chip part number appears in tool strings. The firmware image has no plaintext to fingerprint (below).

**Hypothesis:** an Actions Bluetooth audio SoC running an RTOS, not Android or Linux. Basis: an Actions audio production tool with BT MAC provisioning; Actions' current audio SoCs ship RTOS SDKs. Would confirm: board photo of the SoC marking, or a decoded firmware image.

## USB modes

**Confirmed (from the tool, not the device):** the tool handles three device classes: MSC (normal mass storage), ADFU (Actions firmware download mode) and HID.

**Confirmed (from the vendor PDF):** forced update: hold Play about 10 seconds while connected to the PC. Not yet tested on hardware.

**Open:** the device's actual VID:PID in normal and forced-update modes.

## Firmware image container

**Confirmed.** `AGPTEK-M3PL(20250704) ` (51,116,032 bytes):

- Bytes 0x00-0x0E: `11 22 33 44 55 66 77 88 99 aa bb cc dd ee ff`, then `75 00 f8 0b 03 00 02 00 00`.
- Shannon entropy is 8.00 bits/byte in every 1 MiB window. No 4 KiB block has fewer than 64 distinct byte values. `strings -n 8` finds only noise.

**Hypothesis:** the payload after the header is encrypted (compression alone usually leaves some low-entropy headers or tables). Would confirm: documenting the header fields and how the vendor tool reads the file.
