# Mandal

Firmware research toolkit and patcher for the AGPTEK M3PL digital audio player.

Mandal patches stock firmware that you supply. It does not ship vendor binaries.

**Status: experimental.** The patches run on one test unit, and there is no installer or release yet. The Bluetooth part replaces the firmware of a separate chip. That firmware cannot be backed up without opening the case, and a failed update can leave Bluetooth dead for good. Progress: [docs/research/STATUS.md](docs/research/STATUS.md).

## Features

**On the player**

- Song titles from the tags instead of the file names
- Albums in track order, including albums with several discs and large libraries
- Tags from WAV files, and genres from M4A and older MP3 files
- Accents in Ogg and APE files are shown correctly
- Damaged or half-downloaded songs no longer freeze the player

**On your Bluetooth speaker, headphones or car**

- Title, artist, album, genre, track number and position. Stock sends no song info at all
- Shuffle and repeat can be changed from the connected device
- The player's volume buttons continue from a volume set on the connected device
- Pairing with a code, which some cars require

These work on the test unit; pairing with a code has only been tried with a laptop so far. The full list, compared with stock, and what is still being tested: [feature status](docs/features.md).

### Not possible yet

- No cover art over Bluetooth, and no browsing of your music from the speaker or car.
- Play and pause act as one button, as in stock. If a device sends "pause" while the player is paused, the music starts.
- Albums with similar names, such as "Greatest Hits 1980" and "Greatest Hits 1990", are listed as one album, as in stock.

## Quick start: the read-only ADFU dry-run

The dry-run reads the whole firmware image off the player over ADFU and never writes to NAND. It is the verified backup the project requires before any patch work. You need the stock `.fw` (see [docs/firmware-manifest.md](docs/firmware-manifest.md)), a Linux machine, and the player. The commands are for Fedora; the package names are RHEL-family.

**1. Install the dependencies**

```bash
sudo dnf install git make gcc libusb1-devel arm-none-eabi-binutils-cs
```

**2. Build `actions_dump`**

The repo is `actions_flash`; `make` builds the `actions_dump` binary.

```bash
git clone https://github.com/ilyakurdyukov/actions_flash.git ~/actions_flash
cd ~/actions_flash
make
```

**3. Allow USB access without sudo (one-time)**

```bash
sudo tee /etc/udev/rules.d/80-actions.rules >/dev/null <<'EOF'
SUBSYSTEMS=="usb", ATTRS{idVendor}=="10d6", ATTRS{idProduct}=="10d6", MODE="0666", TAG+="uaccess"
SUBSYSTEMS=="usb", ATTRS{idVendor}=="10d6", ATTRS{idProduct}=="1101", MODE="0666", TAG+="uaccess"
EOF
sudo udevadm control --reload-rules && sudo udevadm trigger
```

**4. Cold-boot the player and switch it into ADFU**

Power switch off, wait a few seconds, on. Let it reach normal mode, then connect USB.

```bash
lsusb | grep 10d6                      # expect 10d6:1101 (normal)
cd ~/actions_flash
./actions_dump --id 10d6:1101 adfu_reboot
lsusb | grep 10d6                      # now 10d6:10d6 (ADFU)
```

**5. Run the dry-run**

From the repo root, set `ACTIONS_DUMP_DIR` to your build directory and run it. Quote the firmware path if the extracted filename contains spaces.

```bash
export ACTIONS_DUMP_DIR=~/actions_flash
python3 tools/adfu_dryrun.py <stock.fw> work/
```

When it finishes, power switch off, unplug, replug, on. The read session leaves recovery half-working until you do.

## Tools

Research tooling under [`tools/`](tools/):

- [`fwu.py`](tools/fwu.py): decrypt and re-encrypt Actions FWU v3 firmware containers.
- [`repack.py`](tools/repack.py): no-op repack round trip and LFI/UPGRADE.HEX build.
- [`nand_gate.py`](tools/nand_gate.py): the read-only NAND safety gate, proves a flash driver cannot erase or program.
- [`gate_check.py`](tools/gate_check.py): grounds the gate's constants in the real stock flash drivers.
- [`adfu_prep.py`](tools/adfu_prep.py): ADFU session-file prep, chip-record search and image helpers.
- [`adfu_check.py`](tools/adfu_check.py): human-run ADFU prep integration check, no device needed.
- [`adfu_dryrun.py`](tools/adfu_dryrun.py): read-only rehearsal of the ADFU flash procedure.
- [`adfu_flash.py`](tools/adfu_flash.py): **writes** a firmware image to the player over USB and verifies it (tested on one unit, with its own firmware and patched images). Read [recovery](docs/recovery.md#5-stock-reflash-test) first.
- [`player_patch.py`](tools/player_patch.py): build a firmware image that shows song titles from tags, plays albums in track order and sends full song info to Bluetooth receivers, from the stock firmware and a backup of the unit (tested on one unit).
- [`module_patch.py`](tools/module_patch.py): build Bluetooth module update files, including the AVRCP metadata patch (tested on one unit).
- [`module_shell.py`](tools/module_shell.py): read the module's flash or boot ROM through its debug shell, with the case open.
- [`module_adfu.py`](tools/module_adfu.py): read the module's flash over its own USB lines in recovery mode, with the case open.
- [`module_dump.py`](tools/module_dump.py): read the module's flash over Bluetooth once the `dump` image runs on it.
- [`module_trace.py`](tools/module_trace.py): read the AVRCP and volume log of the `trace` image over Bluetooth.
- [`receiver_check.py`](tools/receiver_check.py): check with a Linux laptop what the player sends to a Bluetooth receiver, step by step.
- [`fetch_firmware.sh`](tools/fetch_firmware.sh): download the stock files that the patchers and tests need, checked by hash.
- [`run_tests.sh`](tools/run_tests.sh): run every test in parallel. Each pull request runs it on GitHub.
- [`module_check.py`](tools/module_check.py): check that a module flash dump holds complete firmware and that an update fits it, and rebuild the original as an update file.

Bluetooth module guides, for a spare unit only: [backup through the board](docs/research/module-recovery.md) first, then [flashing](docs/module-flash.md).

## Credits

Modelled on [Koensayr](https://github.com/SeanathanVT/koensayr), the Innioasis Y1 patcher, and the Y1 community's [koensayr-auto](https://github.com/ryan-specter/koensayr-auto) release pipeline.

## License

GPL-3.0. See [LICENSE](LICENSE).
