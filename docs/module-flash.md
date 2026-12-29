# Flashing the Bluetooth module (spare unit only)

How to install the `dump` image on a spare M3PL, back up its Bluetooth module, and then try the track
metadata patch. **Untested on hardware.** What the images change, and why:
[avrcp-module-patch.md](research/avrcp-module-patch.md).

**If you can open the case, do not start here.** First read the module's original firmware through the board, and
prove that it can be written back: [module-recovery.md](research/module-recovery.md#order-on-the-spare-unit).

**If the case stays closed,** no backup is possible before the first flash. `dump` is then the only way to get one.

**Risk:** a bad flash can end Bluetooth on that unit for good. No known way to recover the module works
with the case closed. The images are built from the A09/A16 firmware, not the M3PL's own, so
audio, volume or pairing may break even if the flash works. Do not use a unit you need.

**Rules**

- `dump` is the first flash. The module keeps two firmware slots, and each flash erases the one not in
  use. The original firmware should survive the first flash and is gone after the second.
- **A refused or failed upgrade erases that slot too.** Starting `dump` a second time therefore erases the
  original, even though the module refuses the file. Do not flash a file again after it succeeded.
- Every flash needs a higher `--version-code` than the one before.
- Never turn the player on with `BTUPG.HEX` in it. The player's settings enable a Bluetooth upgrade at
  power-on, so the file alone may start one.
- Do not power off or unplug anything during a flash. The two slots take turns, so every second flash
  writes slot 0. During that flash, slot 0 has no boot code. Only the chip's boot ROM decides whether the module
  still starts after a power cut then, and nobody has read that ROM
  ([details](research/avrcp-module-patch.md#backup-and-recovery-2026-12-25)).
- Restart the player right before each flash, and play nothing in between. The module can crash if it runs
  out of memory during an upgrade.
- At any **Stop**, change nothing more on the player and keep every file.

## 1. Check the new unit (changes no firmware)

1. Settings → About Player → System Info shows `Ver: AGP-M3-V1.0`, `Date: 2025-07-04`. **Stop** if it
   differs; the notes here are for that version.
2. Record how Bluetooth behaves with a receiver you know: pairing, audio, volume from both ends,
   pause and skip, reconnecting after a restart. Step 4 compares against this.
3. Connect it to the laptop once while `sudo btmon` runs
   ([procedure](research/avrcp-metadata-test.md#test-2--protocol-linux--btmon)). The remote name should
   be `ZS285AH_TARNS`. **Stop** if it differs, because the unit may have another module.
4. Back up the main firmware with the [read-only ADFU dry-run](../README.md#quick-start-the-read-only-adfu-dry-run).
   This does not cover the Bluetooth module.
5. Copy any files you want to keep off the player.

## 2. Build the images

On Fedora:

```bash
sudo dnf install gcc-mips64-linux-gnu binutils-mips64-linux-gnu python3-unicorn
```

Put two files in `firmware/`:

- `btupg.hex` from the A09 or A16 Bluetooth package ([source](research/bt-upgrade-format.md))
- `actions-cipher-matrix.json`:

```bash
mkdir -p firmware
curl -fL -o firmware/actions-cipher-matrix.json \
  https://raw.githubusercontent.com/scottmconway/ats2833-and-family-firmware-tools/b070989c1fd1/atstool/data/actions-cipher-matrix.json
```

Test the images this compiler builds, in an emulator:

```bash
python3 -m unittest tests.test_module_avrcp tests.test_module_update
```

**Stop** unless it ends with a plain `OK`. `OK (skipped=...)` means that a package or a file in `firmware/`
is missing and the images were not tested. Repeat this after any compiler update.

Build `dump`:

```bash
mkdir -p work/module
python3 tools/module_patch.py dump work/module/dump.hex --version-code 0x70701
sha256sum work/module/dump.hex
```

Keep this exact file; step 6 needs it. The tool refuses any other vendor image. A different compiler
version can change the hash of the output.

Compare it with the backup read [through the board](research/module-recovery.md#order-on-the-spare-unit):

```bash
python3 tools/module_check.py work/module/original.bin --fits work/module/dump.hex
```

`PASS: the update fits this module` means that the file has a higher version code and the same board name,
partition table, cipher key and boot signing key as the running firmware. **Stop** on an error, and do not
flash the file. Without that backup you cannot run this check, and the first flash tests all five at once.

The `running` line also names the slot in use. The first flash writes the other one.

Then build the file that puts the original back, before you flash anything:

```bash
python3 tools/module_check.py work/module/original.bin --fits work/module/dump.hex \
  --restore work/module/original.hex --version-code 0x70702
```

Copy `original.bin`, `dump.hex` and `original.hex` to a second disk.

## 3. Flash `dump`

**This is the first write to the module.** Without a [backup through the board](research/module-recovery.md#order-on-the-spare-unit),
it needs your explicit exception to the project's backup rule.

You need a microSD card and a card reader. The file stays off the player's own storage, so that you can remove
it before the player starts.

1. Charge the player fully. Take out its microSD card, and check that no `BTUPG.HEX` is in the root of its
   internal storage.
2. Put the card in the laptop, copy `work/module/dump.hex` to its root as `BTUPG.HEX`, compare checksums, and
   eject it:

   ```bash
   sha256sum work/module/dump.hex /run/media/$USER/*/BTUPG.HEX
   ```

3. Restart the player without the card and without a USB cable. Then insert the card. If an upgrade starts by
   itself, continue at item 5.
4. Open Bluetooth, turn it on, choose **BT Upgrade**, and confirm `BTUPG.HEX`.
5. Wait for 100% and the result message. If the upgrade failed or was refused, do not restart yet.
6. Take the card out and look for `BTUPG.HEX` on the laptop. The player should delete it after a successful
   upgrade and keep it after a failed one. If it is still there, delete it.
7. Restart the player without the card.

**Stop** if the upgrade failed or was refused. Do not retry with a higher version code. A refusal can mean
that the module's own version is higher or its board name differs. Record the message.

### If a flash is interrupted

This covers a power loss, a crash and a stuck percentage. In rare cases the new image already runs, and
starting any upgrade then destroys it ([details](research/avrcp-module-patch.md#backup-and-recovery-2026-12-25)).

1. Take the card out **before** you turn the player on again.
2. Find out which image runs:

   | Interrupted file | The new image runs if |
   |---|---|
   | `dump.hex` | `module_dump.py` in step 5 reads data |
   | `original.hex` | Bluetooth works, but `module_dump.py` gets no reply |
   | `meta.hex` | a receiver shows track metadata |
   | `original-2.hex` | Bluetooth works, but a receiver shows no track metadata |

   For `dump.hex` and `meta.hex`, a missing sign proves nothing: a lost link or low memory on the module looks
   the same. Restart the player without the card and check a second time.
3. **New image: stop, and start no further upgrade.** Steps 5 and 6 only read, so they are safe.
4. **No sign of the new image in either check:** repeat step 3 with the same file, but only if Bluetooth works and you
   hold an `original.hex` built from a backup. If the new image runs after all, this flash can erase the
   original from the module.
5. **Anything else: stop.**

## 4. Check Bluetooth

Repeat the checks from step 1.2. Track metadata is not expected yet.

**Stop** if Bluetooth does not start, or if audio, volume or pairing got worse. If the laptop can still
connect, do steps 5 and 6 first, because they only read. If step 6 passes, step 7 is the way to put the
original firmware back.

## 5. Read the module's flash

The laptop's Bluetooth service normally holds the AVRCP connection the reader needs. This turns that
part off until the next reboot:

```bash
sudo mkdir -p /run/systemd/system/bluetooth.service.d
printf '[Service]\nExecStart=\nExecStart=/usr/libexec/bluetooth/bluetoothd --noplugin=avrcp\n' |
  sudo tee /run/systemd/system/bluetooth.service.d/no-avrcp.conf
sudo systemctl daemon-reload
sudo systemctl restart bluetooth
```

Pair and connect the player as in step 1.3, and leave it connected. Then read, with the player's
address in place of `AA:BB:CC:DD:EE:FF`:

```bash
python3 tools/module_dump.py AA:BB:CC:DD:EE:FF work/module/flash.bin
```

It reads all 2 MiB twice and writes the file only if both passes match. If it stops with an error, run
it again; reading changes nothing on the module.

Put the laptop back:

```bash
bluetoothctl remove AA:BB:CC:DD:EE:FF
sudo rm /run/systemd/system/bluetooth.service.d/no-avrcp.conf
sudo systemctl daemon-reload
sudo systemctl restart bluetooth
```

## 6. Check the backup

```bash
python3 tools/module_check.py work/module/flash.bin work/module/dump.hex
```

`PASS` means one slot holds the `dump` image byte for byte and the other holds a complete older
firmware. It prints that firmware's version. The check cannot prove every byte of the original, because its
main image carries no checksum; the two matching reads cover that.

Copy `flash.bin` and `dump.hex` to a second disk and record their SHA-256. Restoring needs both.
`flash.bin` contains Bluetooth pairing keys, so do not publish it.

**Stop** on an error. The original may still be in the module, and another flash would erase it. Keep
`flash.bin` even then: `0 slots hold the installed file` can also mean that the module stores its firmware
in another form than the check expects ([details](research/avrcp-module-patch.md#changes-in-dump)).

## 7. Restore the original

This proves the way back before anything else is tried. If you built `original.hex` in step 2, use that file.
Otherwise build it from the backup:

```bash
python3 tools/module_check.py work/module/flash.bin work/module/dump.hex \
  --restore work/module/original.hex --version-code 0x70702
```

The file holds the original firmware with only its version code raised. Store it with the backup.

**This flash erases the original from the module.** From here on, the backup is the only copy.

Repeat step 3 with `original.hex`, then step 4. Bluetooth should behave exactly as in step 1.2.

**Stop** if it does not, or if the upgrade is refused.

## 8. Flash `meta`

```bash
python3 tools/module_patch.py meta work/module/meta.hex --version-code 0x70703
```

Repeat step 3 with `meta.hex`, then step 4. Play a tagged track to a receiver that shows metadata. The
title, artist and album should appear and follow track changes.

## Undo

Build the original again with a higher version code than the last image flashed, and flash it as in step 3:

```bash
python3 tools/module_check.py work/module/flash.bin work/module/dump.hex \
  --restore work/module/original-2.hex --version-code 0x70704
```

With only `original.bin`, replace `flash.bin work/module/dump.hex` with `original.bin --fits work/module/dump.hex`.

This works only while the module still starts and accepts upgrades. Without a backup, the `stock` image
from `module_patch.py` removes `dump` or `meta`, but it installs the A09/A16 firmware, not the original.
