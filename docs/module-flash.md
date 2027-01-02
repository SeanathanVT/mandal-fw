# Flashing the Bluetooth module (spare unit only)

How to install the `dump` image on a spare M3PL, check its Bluetooth module, and then try the track
metadata patch. **The steps have run on one spare unit (2026-12-29)**, except step 7 and the parts of step 2
that need a backup through the board. What the images change, and why:
[avrcp-module-patch.md](research/avrcp-module-patch.md).

**If you can open the case, do not start here.** First read the module's original firmware through the board, and
prove that it can be written back: [module-recovery.md](research/module-recovery.md#order-on-the-spare-unit).

**If the case stays closed,** you cannot back up the original firmware, and the first flash erases it for good.

**Risk:** a bad flash can end Bluetooth on that unit for good. No known way to recover the module works
with the case closed. The images are built from the A09/A16 firmware, not the M3PL's own, so
audio, volume or pairing may break even if the flash works. Do not use a unit you need.

**Rules**

- `dump` is the first flash. It shows that the module accepts these images, and it can read the flash back.
- **Each flash leaves only the new image.** The module writes the slot not in use, and the new image erases the
  old one the first time it starts ([evidence](research/avrcp-module-patch.md#backup-and-recovery-2026-12-25)).
- Every flash needs a higher `--version-code` than the one before.
- Never turn the player on with `BTUPG.HEX` in it. The player's settings enable a Bluetooth upgrade at
  power-on, so the file alone may start one.
- Do not power off or unplug anything during a flash. The two slots take turns, so every second flash
  writes slot 0. During that flash, slot 0 has no boot code. Only the chip's boot ROM decides whether the module
  still starts after a power cut then, and nobody has read that ROM
  ([details](research/avrcp-module-patch.md#backup-and-recovery-2026-12-25)).
- Disconnect every Bluetooth device before a flash, and turn off Bluetooth on paired ones so that they do not
  reconnect. On the spare unit, `avrcp` failed once, probably with a laptop connected, and installed with nothing connected.
- A flash removes the paired devices (human test, spare unit, 2026-12-30). Pair them again afterwards.
- Restart the player right before each flash, and play nothing in between. The module can crash if it runs
  out of memory during an upgrade.
- At any **Stop**, change nothing more on the player and keep every file.

## 1. Check the new unit (changes no firmware)

1. Settings → About Player → System Info shows `Ver: AGP-M3-V1.0`, `Date: 2025-07-04`. **Stop** if it
   differs; the notes here are for that version. A player with the [player patch](research/player-metadata.md#the-patch) shows
   `MDL-` and a version instead, with the same date.
2. Record how Bluetooth behaves with a receiver you know: pairing, audio, volume from both ends,
   pause and skip, reconnecting after a restart. Step 4 compares against this.
3. Connect it to the laptop once while `sudo btmon` runs
   ([procedure](research/avrcp-metadata-test.md#test-2--protocol-linux--btmon)). The remote name should
   be `ZS285AH_TARNS`, or `AGPTEK M3PL` if `avrcp` or `avrcp-debug` is installed. **Stop** if it differs, because the unit
   may have another module.
4. Back up the main firmware with the [read-only ADFU dry-run](backup.md).
   This does not cover the Bluetooth module.
5. Copy any files you want to keep off the player.

## 2. Build the images

Install [Podman](https://podman.io/docs/installation). [`container.sh`](../tools/container.sh) uses it to run each command below in a
Debian 13 container that has the right compiler, so your own Linux distribution does not matter. The first run takes a few minutes.

To build on another system:

- **Mac** with Apple silicon and macOS 26 or later: install Apple's [`container`](https://github.com/apple/container) and run `container system start`. The script uses it if Podman is not installed.
- **Windows 11** (not tested): install a Linux distribution in WSL and Podman inside it, clone this repo there, and run the commands in its terminal.

Backing up and flashing have only been tested on Linux.

Download the stock files into `firmware/`: the player's firmware, `btupg.hex` from the A09 Bluetooth package ([source](research/bt-upgrade-format.md)) and
`actions-cipher-matrix.json`. The script checks each by its hash.

```bash
bash tools/container.sh bash tools/fetch_firmware.sh
```

Test the images this compiler builds, in an emulator:

```bash
bash tools/container.sh bash tools/run_tests.sh
```

**Stop** if any line starts with `FAIL` or `never ran`. The last line must be `coverage:` with the same number twice: every
instruction of the patches ran in the tests. That does not test every possible input, or the radio.

Build `dump`:

```bash
mkdir -p work/module
bash tools/container.sh python3 tools/module_patch.py dump work/module/dump.hex --version-code 0x70701
sha256sum work/module/dump.hex
```

The tool refuses any other vendor image. Its `status` line compares the build with a list of known ones:

| `status` | Meaning |
|---|---|
| `known build, has run on a player` | The same code has run on a player. |
| `known build, passes the emulator tests, but not on a player yet` | The same code has passed the tests above, but nobody has flashed it. |
| `unknown build` | Another compiler version or a changed patch gave different code. **Do not flash it unless the tests above pass with the same compiler.** |

The hash of the whole file also depends on the version code. The `zephyr` line does not.

You can build without the container too. The packages are in [`tools/containers/`](../tools/containers/). Debian 13 and Rocky Linux 10 give the known builds.
Fedora 45 has a newer compiler and gives an `unknown build`. Ubuntu 26.04 and Alpine 3.25 have no package for the compiler.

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

3. Restart the player without the card and without a USB cable. Turn Bluetooth off and on again. Without that, the spare unit refused
   several upgrades, for an unknown reason. Then insert the card. If an upgrade starts by itself, continue at item 5.
4. Open Bluetooth, choose **BT Upgrade**, and confirm `BTUPG.HEX`.
5. Wait for 100% and the result message. If the upgrade failed or was refused, do not restart yet.
6. Take the card out and look for `BTUPG.HEX` on the laptop. The player should delete it after a successful
   upgrade and keep it after a failed one. If it is still there, delete it.
7. Restart the player without the card.

**Stop** if the upgrade failed or was refused. Do not retry with a higher version code. A refusal can mean
that the module's own version is higher or its board name differs. Record the message.

### If a flash is interrupted

This covers a power loss, a crash and a stuck percentage. An interruption in the last moments of a flash can
destroy the new image at the next start, and nothing afterwards prevents that
([details](research/avrcp-module-patch.md#backup-and-recovery-2026-12-25)). At any other point, one complete
image is left.

1. Take the card out **before** you turn the player on again.
2. **Bluetooth works:** repeat step 3 with the same file. If the module refuses it, the new image may already be
   installed. Continue with step 4 and start no further upgrade.
3. **Bluetooth does not start: stop.**

## 4. Check Bluetooth

Repeat the checks from step 1.2. Track metadata is not expected yet.

**Stop** if Bluetooth does not start, or if audio, volume or pairing got worse. If the laptop can still
connect, do steps 5 and 6 first, because they only read. With an `original.hex` from step 2, step 7 is the way
to put the original firmware back.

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

## 6. Check the module's flash

Build `avrcp` and check that it fits:

```bash
python3 tools/module_patch.py avrcp work/module/avrcp.hex --version-code 0x70703
python3 tools/module_check.py work/module/flash.bin --fits work/module/avrcp.hex
```

Expect one slot with version `0x70701`, `slot is empty` for the other, and `PASS: the update fits this module`.
**Stop** on an error.

Copy `flash.bin` and `avrcp.hex` to a second disk and record their SHA-256. `flash.bin` contains Bluetooth
pairing keys, so do not publish it. It does not contain the original firmware.

## 7. Restore the original

This needs the `original.hex` from step 2, so it needs a backup through the board. Without one, skip this step;
going on to step 8 then needs another explicit exception to the project's backup rule.

Repeat step 3 with `original.hex`, then step 4. Bluetooth should behave exactly as in step 1.2.

**Stop** if it does not, or if the upgrade is refused.

## 8. Flash `avrcp`

Repeat step 3 with `avrcp.hex`, then step 4. Connect a receiver that shows metadata, then choose a tagged track
from the file list. The title, artist and album should appear and follow track changes. There is no cover art.

A Linux laptop works as a receiver too, with one part of BlueZ off. With it on, BlueZ closed the control channel after about 3.5 seconds.
This lasts until the next reboot:

```bash
sudo rm -f /run/systemd/system/bluetooth.service.d/no-avrcp.conf
sudo mkdir -p /run/systemd/system/bluetooth.service.d
printf '[Service]\nExecStart=\nExecStart=/usr/libexec/bluetooth/bluetoothd --noplugin=policy\n' |
  sudo tee /run/systemd/system/bluetooth.service.d/no-policy.conf
sudo systemctl daemon-reload
sudo systemctl restart bluetooth
bluetoothctl power on
sudo btmgmt class 4 20
```

The last command makes the laptop look like a speaker, so that the player lists it. In `bluetoothctl`, enter `agent on`, `default-agent`, `discoverable-timeout 0`,
`discoverable on` and `pairable on`, and connect from the player. While a song plays, `menu player` and then `show` print its tags, position and settings.
Remove `no-policy.conf` before step 9.

## 9. Log what a receiver asks

The `avrcp-debug` image is `avrcp` built with `--debug`, which adds a log in the module's memory. It shows which track info and volume
messages a receiver and the module exchange, and whether the receiver opens the browsing channel and asks for the
[player list](research/avrcp-module-patch.md#player-list).

1. Build it with a version code above the installed one, then repeat step 3 with `avrcp-debug.hex`:

   ```bash
   python3 tools/module_patch.py avrcp work/module/avrcp-debug.hex --debug --version-code 0x70707
   ```

2. Prepare the laptop as in step 5, up to pairing, then disconnect it.
3. Connect the receiver. Play two songs from the file list, 20 seconds each. Press volume up twice and down twice on the
   player, then change the volume on the receiver once.
4. Disconnect the receiver. **Leave the player and its Bluetooth on**, because a restart clears the log.
5. Connect the laptop and read the log right away:

   ```bash
   python3 tools/module_trace.py AA:BB:CC:DD:EE:FF work/module/trace.txt
   ```

6. Put the laptop back as in step 5.

The log keeps the last 96 entries, and each volume press takes four. Flash `avrcp` again, with a higher version code, when you are done.

## Undo

With a backup through the board, build the original again with a higher version code than the last image flashed,
and flash it as in step 3:

```bash
python3 tools/module_check.py work/module/original.bin --fits work/module/dump.hex \
  --restore work/module/original-2.hex --version-code 0x70708
```

This works only while the module still starts and accepts upgrades. Without a backup, the `stock` image
from `module_patch.py` removes `dump`, `avrcp` or `avrcp-debug`, but it installs the A09/A16 firmware, not the original.
