# Mandal

Firmware research toolkit and patcher for the AGPTEK M3PL digital audio player.

Mandal patches stock firmware that you supply. It does not ship vendor binaries.

**Status: experimental.** The patches run on one test unit, and there is no installer or release yet. The Bluetooth part replaces the firmware of a separate chip. That firmware cannot be backed up without opening the case, and a failed update can leave Bluetooth dead for good. Progress: [docs/research/STATUS.md](docs/research/STATUS.md).

## Features

**On the player**

- Song titles from the tags instead of the file names
- Albums in track order, including albums with several discs or over 100 tracks, and large libraries
- Tags from WAV files, and genres from M4A and older MP3 files
- Accents and non-English letters in Ogg and APE files are shown correctly
- Damaged or half-downloaded songs no longer freeze the player
- Longer titles, artist, album and genre names in the lists, and the same length in every file format
- Genres that are stored as a number, such as `(17)`, show their name
- Similar names stay apart, such as "Greatest Hits 1980" and "Greatest Hits 1990". Stock mixes names that start with the same 8 letters
- Albums with the same name by different artists stay apart, if the songs have an album artist tag
- Ogg albums play in track order, and M4A and WMA albums with several discs too
- Tags are found in more files, such as those with long lyrics, large covers, less common tag versions, or APE tags in MP3 files
- Names from old tags in MP3 and APE files no longer run into each other or end after 30 letters
- Emoji and some accents no longer turn into repeated letters
- Curly quotes, dashes and `€` look the same in every file format
- Names that start with a space no longer shrink to one letter
- The album artist is no longer shown as the album or artist in some APE and M4A files
- System Info shows the Mandal version, so you can tell that it is installed

**On your Bluetooth speaker, headphones or car**

- Title, artist, album, genre, track number and position. Stock sends no song info at all
- The right song and play status, also if you connect during a song or while paused
- Shuffle and repeat can be shown on the connected device and changed from there
- Battery status, for devices that show it
- The player's volume buttons work with more devices, every press counts, and they continue from a volume set on the connected device
- A muted device stays muted when the player connects
- Pairing with a code, which some cars require
- The player appears as `AGPTEK M3PL`, a portable audio player. Stock appears as `ZS285AH_TARNS`, a video recorder that is also a phone

All of this works on the test unit. Not tested there yet: the low battery status, the order of albums with 100 or more tracks, more than 36 tracks on a disc or more than 7 discs, the longer titles, genres stored as a number, and the latest fixes for FLAC, Ogg, M4A, WMA and APE files. The full list, compared with stock, and what is still being tested: [feature status](docs/features.md).

## Known limitations

- No cover art over Bluetooth, and no browsing of your music from the speaker or car.
- Play and pause act as one button, as in stock. If a device sends "pause" while the player is paused, the music starts.
- The lists show the first 4,000 songs that the player finds, as in stock.
- If a song has several artist tags, only the first artist is shown, as in stock.
- Two albums with the same name are listed as one if their songs have no album artist tag.
- A connected device shows `?` in place of an emoji.

## Install

There is no release yet. You build both parts yourself on Linux and write them to the player, at your own risk. Do not use a player you need. The guides cover the test unit's stock version, 20250704.

1. **Download the stock files**, checked by hash. This needs [Podman](https://podman.io/docs/installation), which works on any Linux distribution. [Mac and Windows](docs/module-flash.md#2-build-the-images):

   ```bash
   bash tools/container.sh bash tools/fetch_firmware.sh
   ```

2. **Back up the player.** This only reads: [backup guide](docs/backup.md).

3. **Build and write the player part.** Follow steps 2 to 5 of the [player guide](docs/recovery.md#5-stock-reflash-test). Its step 2 builds the stock image, which you keep to undo the patch. Then build the patched image from your own backup:

   ```bash
   bash tools/container.sh python3 tools/player_patch.py firmware/m3pl-20250704.fw work/player --from-device work/<session>/lfi_full.bin
   ```

   In step 4, write `work/player/FWIMAGE.FW` instead of `work/reflash/FWIMAGE.FW`. In step 5, the backup hashes differ, because the player now has the patch.

4. **Build and write the Bluetooth part:** [module guide](docs/module-flash.md). Read its risks first: the first flash erases the original Bluetooth firmware for good, unless you opened the case and backed it up.

Your music stays on the player. The settings are reset, and you need to pair your devices again.

## Tools

- [`player_patch.py`](tools/player_patch.py) builds the player part.
- [`module_patch.py`](tools/module_patch.py) builds the Bluetooth part.
- [`adfu_flash.py`](tools/adfu_flash.py) **writes** a firmware image to the player and verifies it.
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
