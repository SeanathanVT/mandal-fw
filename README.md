# Mandal

> Firmware research toolkit and patcher for the AGPTEK M3PL digital audio player

(The project name is a Star Wars deep cut: MandalMotors made the M3-A Scyk interceptor; M3-A → M3PL.)

## Overview

Mandal patches stock firmware that you supply. It does not ship vendor binaries.

**Status: experimental.** The patches run on one test unit, and the releases have no installer. The Bluetooth part replaces the firmware of a separate chip. That firmware cannot be backed up without opening the case, and a failed update can leave Bluetooth dead for good. Progress: [docs/research/STATUS.md](docs/research/STATUS.md).

## Features

**On the player**

- Song titles from the tags instead of the file names
- Albums in track order in every supported format, also with several discs, over 100 tracks or a large library
- Albums with the same name by different artists stay apart, if the songs have an album artist tag
- Similar names stay apart, such as "Greatest Hits 1980" and "Greatest Hits 1990". Stock mixes names that start with the same 8 letters
- Longer titles, artist, album and genre names
- Tags from WAV files, and from many files where stock misses some or all of them, such as those with long lyrics or large covers
- Genres from M4A and older MP3 files, and names for genres stored as a number, such as `(17)`
- Accents, other alphabets, curly quotes and emoji no longer turn into wrong or repeated letters. The player may not be able to draw every emoji
- Names no longer run into each other, shrink to one letter or show the album artist by mistake
- M4A files without an artist are listed under `Unknown Artist`, as in the other formats. Stock has `Unknown Author` for them
- Damaged or half-downloaded songs no longer freeze the player
- System Info shows the Mandal version

**On your Bluetooth speaker, headphones or car**

- Title, artist, album, genre, track number, number of tracks and position. Stock sends no song info at all
- The right song and play status, also if you connect during a song or while paused
- Shuffle and repeat can be shown on the connected device and changed from there
- Battery status, for devices that show it
- The player's volume buttons work with more devices, every press counts, and they continue from a volume set on the connected device
- A muted device stays muted when the player connects
- Rewind, fast forward and mute are refused, because the player does not have them. Stock reports them as done
- Pairing with a code, which some cars require
- The player appears as `AGPTEK M3PL`, a portable audio player. Stock appears as `ZS285AH_TARNS`, a video recorder that is also a phone

Most of this works on the test unit. These parts have only passed simulated tests: the low battery status, and the number of tracks and the longest titles over Bluetooth from some formats. The full list, compared with stock, and what is still being tested: [feature status](docs/features.md).

## Known limitations

- No cover art over Bluetooth, and no browsing of your music from the speaker or car.
- Play and pause act as one button, as in stock. If a device sends "pause" while the player is paused, the music starts.
- The lists show the first 4,000 songs that the player finds, as in stock.
- If a song has several artist tags, only the first artist is shown, as in stock. Some MP3 files store them as one text, such as `First/Second`, which is shown whole.
- Two albums with the same name are listed as one if their songs have no album artist tag.
- A connected device shows `?` in place of an emoji.

## Install

The releases contain only source code. You build both parts yourself on Linux and write them to the player, at your own risk. Do not use a player you need. Only the test unit's stock version, 20250704, is supported.

**Set up once.** The script checks for the packages it needs and offers to install them on systems with `dnf` or `apt`. It also downloads and builds [`actions_flash`](https://github.com/ilyakurdyukov/actions_flash), the USB tool:

```bash
git clone https://github.com/SeanathanVT/mandal-fw.git
cd mandal-fw
bash tools/setup.sh
source .venv/bin/activate   # in each new terminal
```

**Install the player part.** Before `backup`, `flash` and `undo`: switch the player off, unplug it, switch it on and connect it again.

| Command | What it does |
|---|---|
| `mandal fetch` | Downloads the stock files, checked by hash |
| `mandal backup` | Backs up the player. This only reads |
| `mandal build` | Builds the patched firmware from your backup |
| `mandal flash` | **Writes** it to the player and verifies it |
| `mandal undo` | **Writes** your backup to the player, which removes the patch |
| `mandal status` | Shows the player, your backup and what was installed last |

Do not unplug the player or switch it off until `flash` or `undo` prints `DONE`. Closing the terminal does not stop a write. If one fails, leave the player connected and run the command that is shown.

**Several players:** finish one before you connect the next, and run `backup`, `build` and `flash` for each. They all look the same over USB, so `mandal status` shows what was installed last on any of them.

Settings > About Player > System Info then shows `MDL-` and the version, such as `MDL-0.7.0`, or `MDL-0.7.0+2` if you built two commits after that release. Backups are kept in `~/.local/share/mandal`. Details and risks: [player guide](docs/recovery.md#5-stock-reflash-test).

**Install the Bluetooth part,** which is optional: [module guide](docs/module-flash.md). Read its risks first: the first flash erases the original Bluetooth firmware for good, unless you opened the case and backed it up.

Your music stays on the player. The settings are reset, and you need to pair your devices again.

## Tools

The `mandal` command runs these for the player part:

- [`player_patch.py`](tools/player_patch.py) builds the player part.
- [`adfu_flash.py`](tools/adfu_flash.py) **writes** a firmware image to the player and verifies it.

For the Bluetooth part:

- [`module_patch.py`](tools/module_patch.py) builds it.
- [`receiver_check.py`](tools/receiver_check.py) checks with a Linux laptop what the player sends over Bluetooth.

All tools: [tools/README.md](tools/README.md). How the firmware works: [docs/research](docs/research/).

## Contributing

Questions, bug reports and test results from other players or cars are welcome as [issues](https://github.com/SeanathanVT/mandal-fw/issues). Give the version from System Info and the device you connected.

For code, run the tests before you open a pull request. They run the patched firmware in emulators, and fail if any instruction of a patch was never run:

```bash
bash tools/container.sh bash tools/run_tests.sh
```

Never commit vendor files. `firmware/` and `work/` are ignored by git for that reason.

## Credits

Modelled on [Koensayr](https://github.com/SeanathanVT/koensayr), the Innioasis Y1 patcher, and the Y1 community's [koensayr-auto](https://github.com/ryan-specter/koensayr-auto) release pipeline.

## License

GPL-3.0. See [LICENSE](LICENSE).
