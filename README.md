# Mandal

Firmware research toolkit and patcher for the AGPTEK M3PL digital audio player.

Mandal patches stock firmware that you supply. It does not ship vendor binaries.

**Status: experimental.** The patches run on one test unit, and there is no installer or release yet. The Bluetooth part replaces the firmware of a separate chip. That firmware cannot be backed up without opening the case, and a failed update can leave Bluetooth dead for good. Progress: [docs/research/STATUS.md](docs/research/STATUS.md).

## What gets better

Compared with stock firmware 20250704. "Works" means it works on the test unit. "Untested" means it is built and passes simulated tests, but has not been checked on a player yet.

### On the player

| | Stock | With Mandal | Status |
|---|---|---|---|
| Song titles | Always the file name | The title from the song's tags. The file name is used only if there is none | Works |
| Album order | Often alphabetical by file name | By track number | Works |
| Albums with several discs | Discs are mixed together | Disc 1 first, then disc 2 | Works |
| Genres in older MP3 files (ID3v2.2) | Shown as unknown | Read from the file | Works |
| Tags in WAV files | Not read, so the file name is shown | Title, artist, album, genre and track number | Works |
| Damaged or half-downloaded songs | Some can freeze the player | The song's file name is shown, or the tags found so far | Works |
| Genre in M4A files | Often missing | Read from the file | Works |
| Accents and non-English letters in Ogg and APE files | Garbled | Shown correctly | Works with Western accents. Other alphabets are untested |
| Libraries with more than 2,048 songs | Some albums play in the wrong order | By track number | Untested |
| Version in System Info | `AGP-M3-V1.0` | `MDL-` and the Mandal version, so you can tell it is installed | Works |

Song lists change after the player rebuilds its music library.

Your music stays on the player when you install Mandal. The player part resets the settings, and both the player and the Bluetooth part remove the paired devices, so you need to pair them again.

### On your Bluetooth speaker, headphones or car

Stock sends no song info at all. What you see also depends on what your device can show.

| | With Mandal | Status |
|---|---|---|
| Title, artist and album | Shown, and updated with each song | Works |
| Track number | Sent, with the album's number of tracks if the song's tag has it, such as `3/12` | Works |
| Song length and position | Sent, and right after you skip within a song | Works |
| Connecting during a song | The current song is shown, not the one before it | Works |
| Pairing with a code | When you connect from the player, it shows the six-digit code and asks if it is the one on your device. Stock shows no code, and some cars, such as a Kia, then refuse to pair | Works with a laptop. Untested in a car |
| Bluetooth name | `AGPTEK M3PL` instead of `ZS285AH_TARNS` | Works |
| Genre | Sent | Works |
| Device type | Announced as a portable audio player. Stock says it is a video recorder, so some devices show the wrong icon | Works with a laptop |
| Phone features | Not announced. Stock connects as a phone as well, so a car could list the player as one | Untested |
| Volume from the player | Accepted by more devices. Some refuse the stock player's volume | Works |
| Volume changed on your device | The player's volume buttons continue from there. With stock, the next press jumps back to the old volume | Works |
| Volume steps | Each press of a volume button counts. With stock, a press can do nothing if your device rounds the volume | Untested |
| Buttons the player does not have | Rewind, fast forward and mute are refused. Stock reports them as done | Untested |
| Long names | Up to 72 characters of the title, 52 of the artist and album, and 40 of the genre. Some file types and non-English letters fit fewer | Untested |
| Progress display | Regular position updates for devices that ask for them | Untested |
| Connecting while paused | Shown as paused, not as stopped | Works if the song has played over Bluetooth before. Otherwise untested |
| Muting your device | It stays muted. The stock player may turn it back up, once per connection | Untested |
| Position after a new connection | The first song starts at 0, and a song that was cut off keeps its place | Untested |
| Shuffle and repeat | Can be shown and changed from the device, if it has buttons for them. The player's own screen follows. A change starts with the next song | Works |
| Battery | Normal, low, almost empty, charging or full, for devices that show it. Not a percentage | Untested |

### Not possible yet

- No cover art over Bluetooth, and no browsing of your music from the speaker or car.
- Play and pause act as one button, as in stock. If a device sends "pause" while the player is paused, the music starts.
- Albums with similar names, such as "Greatest Hits 1980" and "Greatest Hits 1990", are listed as one album, as in stock.

Details and limits: [player](docs/research/player-metadata.md) and [Bluetooth](docs/research/avrcp-module-patch.md).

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
- [`module_check.py`](tools/module_check.py): check that a module flash dump holds complete firmware and that an update fits it, and rebuild the original as an update file.

Bluetooth module guides, for a spare unit only: [backup through the board](docs/research/module-recovery.md) first, then [flashing](docs/module-flash.md).

## Credits

Modelled on [Koensayr](https://github.com/SeanathanVT/koensayr), the Innioasis Y1 patcher, and the Y1 community's [koensayr-auto](https://github.com/ryan-specter/koensayr-auto) release pipeline.

## License

GPL-3.0. See [LICENSE](LICENSE).
