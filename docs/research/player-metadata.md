# Track metadata in the player

How the player reads, stores, shows and sends song tags, and a patch for its main faults.
**It runs on one spare unit (2026-12-29)**. The tests below cover each fix of the tag reader on that unit with at least one song. Most damaged tags and rare combinations only pass their emulator tests.

**Confirmed** (spare unit, 2026-12-30, human test with 18 generated songs): an album with two discs plays in order, and genres from ID3v2.2 and M4A files,
tags of WAV files (`INFO` and ID3, after the sound), and accents in Ogg and APE files show correctly in the lists.
With 2,200 other generated songs in 110 albums, albums 1, 103 and 110 are in track order. A laptop gets long Latin, Cyrillic and Japanese texts from MP3 tags
up to the [limits](#text-limits), and `Unknown` for a missing genre. In the emulator, stock puts albums 103 to 110 in title order.

**Confirmed** (spare unit, 2027-01-01, human test with 27 generated songs): two albums with the same name and different [album artists](#album-artist) are listed
separately with three songs each, in MP3 (ID3v2.3 and APE tags), FLAC, WMA, M4A and Ogg files. A compilation with one album artist is one album. Ogg, M4A and WMA albums
with two discs play in order. These show the right tags: a FLAC file with 3,600 bytes of lyrics before its other tags, an MP3 with big-endian UTF-16 in ID3v2.4, an MP3 with only an APE tag,
a FLAC title with an emoji, which a Bluetooth speaker gets as `?`, and an MP3 whose title and artist start with a space. The built-in speaker, the headphone jack and Bluetooth song info work.

**Confirmed** (spare unit, 2027-01-01, human test with 40 generated songs, each of which fails in the stock reader or tests the album artist): all titles, artists and albums are right, the songs play, and
a Bluetooth speaker shows the names of those played to it. They cover:

- Tags behind a cover of over 2 MB in FLAC, behind a cover and lyrics in Ogg, and behind a long genre in an APE tag, and an Ogg file that stock [misses](#ogg-pages)
- [ID3v2](#id3) in UTF-16 that is big-endian (v2.2), unsynchronised (v2.3 and v2.4) or without a byte-order mark, v2.4 with an extended header, a length, a group or the sizes of v2.3, and a text of 256 bytes
- Full ID3v1 fields, and a long ID3v1 comment that is no track number
- APE files with an ID3v1 tag, and with an album artist or sort names before the album and artist
- M4A files with a 64-bit size, and with the album artist before the artist
- [Emoji](#utf-8) in M4A and ID3v2.4, and Latin-1 in FLAC, M4A and ID3v2.4. Cyrillic and Japanese in Ogg and APE, and UTF-8 in a WAV file
- Artists and albums that start with a [space](#spaces) in FLAC, M4A, WMA and MP3
- [Album artists](#album-artist) in ID3v2.2, ID3v2.4, WAV and APE files

**Confirmed** (spare unit, 2027-01-02, human test with 322 generated songs): these show correctly in the lists and on the Now playing screen, and the built-in speaker, the headphone jack and Bluetooth work.

- [Sort numbers](#sort-numbers): albums with 120 tracks, with discs of 45 and 5 tracks, with ten discs, and with tracks 250 to 261 are in order. So are WMA tracks stored as `1/12` to `10/12`, and M4A songs on disc 100 or without a track number
- [Text limits](#text-limits): titles of 100 letters end at the same place in FLAC, Ogg, M4A, WMA, APE, MP3 and WAV files. An artist of 27 letters and a genre of 26, both with accents, are shown in full in these formats
- [Windows punctuation](#windows-punctuation): an album with curly quotes and a dash in its name is one entry for 11 songs in these formats, also with the control characters that bad conversions leave
- [Genre numbers](#genre-numbers): `17` is `Rock` and `128` is `Club-House` in each format. `80s Pop` in an APE tag is shown as written, also after an empty field
- [Album artists](#album-artist): albums with one name stay apart for `The Rolling Stones` and `The Rolling Band`, and for two Japanese names. Spaces around a name and blank names make no difference
- An M4A file without an artist is under `Unknown Artist`, and an MP3 with each frame twice shows the first ones

Date: 2026-12-29. Firmware 20250704. Addresses starting with `0x18` to `0x1d` are overlay addresses
([how `.ap` files map](#overlays)). What the Bluetooth module does with the tags:
[avrcp-module-patch.md](avrcp-module-patch.md).

---

## The path of a tag

```text
file ─┬─ playlist.ap ── MUSIC.LIB ── song, artist, album and genre lists
      ├─ music.ap ───── now-playing screen, dialogs
      └─ mengine.ap ─── btengine.ap ── UART 0x31 ── module ── AVRCP ── receiver
```

**Confirmed** (every call to the reader in the 20250704 apps): each app has its own copy of one tag reader and opens
the file again. Nothing is passed from the library to the other two.

| App | Reader | Called from | Result goes to |
|---|---|---|---|
| `playlist.ap` | `0x1c02204c` | `0x1804119c` music scan, `0x1806115c` audiobook scan | `MUSIC.LIB` |
| `music.ap` | `0x1c0e2000` | `0x180c1000` | Now-playing screen: title, artist, album |
| | | `0x182c148c` | Title in the add, delete and playlist dialogs |
| | | `0x181811a8` | One field for Audible files |
| | | `0x1c062076` | A record with path and tags |
| `mainmenu.AP` | `0x1c102000` | `0x18061094`, `0x1c062076` | Title |
| `mengine.ap` | `0x1d091e00` | `0x1a171600` | Bluetooth |

The Bluetooth sender runs at each normal playback start (`0x1a0b1844`) while Bluetooth is the output. It converts the
text to UTF-8 (`0x1a1718a0`) and hands it to `btengine.ap` ([bluetooth.md](bluetooth.md#track-metadata-path)).

## Faults in the stock player

**Confirmed** (code read, then run in an ARM emulator):

1. **The title is always the file name.** The reader fetches the title tag, then writes the file name over it without a
   check. It fills in artist, album and genre only when they are empty. This code is in all four apps. `playlist.ap`
   does it a second time after the reader returns (`0x18041006`). This explains the file names in the lists, on the
   now-playing screen and on a receiver.
2. **Albums play in title order when track numbers are UTF-16.** The scan's number parser (`0x180410a4`) reads one-byte
   digits only. ID3 UTF-16, ID3v2.4 UTF-8 and FLAC track numbers reach it as UTF-16, so all songs get "no number", and
   the sort falls back to the title, which is the file name.
3. **Disc numbers are ignored.**
4. **A one-character UTF-8 tag makes the reader write to address 1** (`strb r0, [r7, #1]` with `r7` = 0, `playlist.ap`
   `0x1c950f10`). Track "2" in ID3v2.4 is enough. **Hypothesis:** the hardware ignores the write, because address 1 is not
   RAM. Playing such a file on a stock unit would confirm it.
5. **Similar names merge.** Each list groups by the first 8 bytes of its own field, ignoring case. The album list looks at the album name alone: "Greatest Hits 1980"
   and "Greatest Hits 1990" become one album, and so do equal names by two artists. "The Beatles" and "The Beatles Revival Band" become one artist.
6. **Songs after number 2,048 lose their track number.** The scan writes the track numbers in blocks and never writes the last, partial one (end of `0x18041234`).
   In a library of 110 albums with 20 songs each, the last 8 albums play in title order. With 2,040 songs, none does.

The order of faults 1 and 2 matters: with only the title fixed, those albums would play in alphabetical order.

## The patch

[`tools/player_patch.py`](../../tools/player_patch.py) builds a firmware image (`FWIMAGE.FW`) from the stock `.fw` and the backup
of the unit to flash, whose own files it keeps ([why](firmware-map.md#touch-controller-firmware)). Sources are in
[`patches/player_tags/`](../../patches/player_tags/). No file changes size.

| App | File offset | Change |
|---|---|---|
| all four | `0xc5d4`, `0x2add4`, `0x185d4`, `0x175d4` | The file name is used only when the title is empty |
| all four | `0x15c00`, `0x38800`, `0x1c800`, `0x24000` | [One routine stores the texts of every format](#one-routine-for-every-text) (808 bytes, 816 in `playlist.ap`), in place of the stock UTF-8 converter and its fault 4 |
| all four | `0x2134`, `0x2128`, `0x2080`, `0x21a0` | The size of the bank with that code |
| all four | `0x15132`, `0x37d32`, `0x1bd32`, `0x23532` | The MP4 parser calls it |
| all four | `0x1356a`, `0x3616a`, `0x1a16a`, `0x2196a` and `0x136cc`, `0x362cc`, `0x1a2cc`, `0x21acc` | So does the WMA parser, which also reads [track numbers](#number-of-tracks) such as `3/12` |
| all four | `0x13eb2`, `0x36ab2`, `0x1aab2`, `0x222b2` | So does the APE parser |
| all four | `0x14800`, `0x37400`, `0x1b400`, `0x22c00` and `0x14688`, `0x37288`, `0x1b288`, `0x22a88` | [One new parser](#ogg-pages) for the comments of Ogg and FLAC files, in place of the stock ones |
| all four | `0xbcec`, `0x2a4ec`, `0x17d38`, `0x16cec` and `0x130ea`, `0x35cea`, `0x19cea`, `0x214ea` | [Genre numbers](#genre-numbers) become names in every format |
| all four | `0x126c0`, `0x352c0`, `0x192c0`, `0x20ac0` | The names of the [genres 128 to 147](#genre-numbers) |
| all four | `0xbd26`, `0x2a526`, `0x17d72`, `0x16d26` | One read can copy more than 64 bytes to a field |
| all four | `0x1312c`, `0x35d2c`, `0x19d2c`, `0x2152c` | The reader's ID3v2.2 table names the genre tag (`TCO`) |
| all four | `0xbc50`, `0x2a450`, `0x17c9c`, `0x16c50` and two more in each | A FLAC, Ogg or APE line over 64 bytes ends there, without stray bytes |
| all four | `0xc684`, `0x2ae84`, `0x18684`, `0x17684` | M4A files without an artist get `Unknown Artist`, not `Unknown Author`. Audiobooks (AAX) keep it. The library scan gives M4A songs and audiobooks one file kind, so `text.s` tells them apart there |
| all four | `0x13e8e`, `0x36a8e`, `0x1aa8e`, `0x2228e` and `0x13f6a`, `0x36b6a`, `0x1ab6a`, `0x2236a` | An empty APE item no longer ends the search, and the first digit of a genre is no longer taken for a [genre number](#ape-tags) |
| `mengine.ap` | `0xc660` | The [number of tracks](#number-of-tracks) from M4A files |
| `mengine.ap` | `0xc731` | A receiver shows `Unknown` for a missing genre, not `Unknown Ge` |
| `playlist.ap` | `0x4004` | The same title rule in the scan |
| `playlist.ap` | `0x4270`, `0x19d16`-`0x1ac6f` | The reader's spare field (`TENC`, `TEN`) reads the disc number: `TPOS`, `TPA`, `DISC` |
| `playlist.ap` | `0x19994`, `0x19bbc` | The ID3v2 parser no longer stops after [seven known frames](#album-artist) |
| `playlist.ap` | `0x1873f` | A blank tag in that field stays blank, without the text `Unknown Drm` |
| `playlist.ap` | `0x40a4` | New [sort number](#sort-numbers) from the disc and track numbers |
| `playlist.ap` | `0x5436`, `0x9c00` | The sort within an album uses all of that number, in libraries of any size |
| all four | `0x151f6`, `0x37df6`, `0x1bdf6`, `0x235f6` | Track numbers above 255 in M4A files. Stock drops the first of their two bytes |
| `playlist.ap` | `0x18198`, `0x453c` | The scan reads the [album artist](#album-artist) and stores a number for it in the library |
| `playlist.ap` | `0x4254`-`0x426c`, `0x41b6`, `0x46b0`, `0x820` | The lists show [up to 27 letters](#text-limits) of an artist, album or genre |
| `playlist.ap` | `0x5020`, `0x5128`, `0x526c`, `0x55e0`, `0x838` | The lists keep [similar names](#similar-names) apart |
| `playlist.ap` | `0x41aa` | The scan reads the tags of WAV files |
| all four | `0x154e0`, `0x380e0`, `0x1c0e0`, `0x238e0` | [Tags of WAV files and M4A genres as text](#wav-and-m4a) (504 bytes, 600 in `playlist.ap` with the disc number of M4A files) |
| all four | `0x211c`, `0x2110`, `0x2068`, `0x2188` | The size of the bank with that code |
| all four | `0x150da`, `0x37cda`, `0x1bcda`, `0x234da` | The MP4 parser looks up tag names through that code |
| all four | `0x15304`, `0x37f04`, `0x1bf04`, `0x23704` | It also gets the sizes of the file's atoms from there |
| all four | `0xbe7c`, `0x2a67c`, `0x17ec8`, `0x16e7c` | MP3 files without ID3v2 texts go to the APE parser through that code |
| all four | `0x13dd6`, `0x369d6`, `0x1a9d6`, `0x221d6` and `0x13fc8`, `0x36bc8`, `0x1abc8`, `0x223c8` | An [APE tag](#ape-tags) before an ID3v1 tag is found |
| all four | `0x14080`, `0x36c80`, `0x1ac80`, `0x22480` | Whole names of APE items, and a check for UTF-8 (164 bytes, 272 in `playlist.ap` with the [album artist](#album-artist)) |
| all four | `0x20ec`, `0x20e0`, `0x2038`, `0x2158` | The size of the bank with that code |
| all four | `0x13ea8`, `0x36aa8`, `0x1aaa8`, `0x222a8`, and two more in each | The APE parser calls that code, finds what follows a long text, and reads to the last item |
| `playlist.ap` | `0x1a5c0`, `0x1a0ee`, `0x1a594`, `0x202c` | The [album artist](#album-artist) and the disc number of WMA files |
| all four | `0xbca6`, `0x2a4a6`, `0x17cf2`, `0x16ca6` | The reader no longer skips WAV and unknown files |
| all four | `0xbccc`, `0x2a4cc`, `0x17d18`, `0x16ccc` and `0xbea4`, `0x2a6a4`, `0x17ef0`, `0x16ea4` | The reader calls that code through the next one, and it picks the parser |
| all four | `0xc198`, `0x2a998`, `0x18198`, `0x17198` | [A parser that would never return is ended](#damaged-files) and [long comments](#formats) no longer hide tags (184 bytes, 380 in `playlist.ap` with the [album artist](#album-artist)) |
| all four | `0x1838`, `0x185c`, `0x1814`, `0x1868` | The size of the bank with that code |
| all four | `0xbd1a`, `0x2a51a`, `0x17d66`, `0x16d1a` | Every read of a parser goes through that code |
| `btengine.ap` | `0x3314` | A receiver that is [turned down to zero](avrcp-gaps.md#volume-turned-to-zero) stays there |
| `music.ap`, `mainmenu.AP`, `playlist.ap`, `setting.ap` | `0x20e24`, `0x105b8`, `0x1480c`, `0x18a24` | The volume buttons continue from a [level set on the receiver](avrcp-gaps.md#volume-changed-on-the-receiver) |
| The same four | `0x218ac`, `0x110ac`, `0x154ac`, `0x194ac` | So does the volume slider |
| `mengine.ap` | `0x5a90` | Every way to start a song reads its tags, also resuming at a position. A start from the beginning clears the [last stored time](avrcp-gaps.md#wrong-position) |
| `mengine.ap` | `0x7800` | New sender: tags, track number, number of tracks, play position, the shuffle and repeat settings, and the battery status |
| `mengine.ap` | `0x7aa0` | New text converter with [higher limits](#text-limits), which sends only whole characters, and the code that takes over a receiver's shuffle and repeat choice |
| all four | `0x124cc`, `0x350cc`, `0x190cc`, `0x208cc` and `0x1257e`, `0x3517e`, `0x1917e`, `0x2097e` | [ID3v1 texts](#id3) end at their last letter, and a long comment is no track number |
| all four | `0x1313c`, `0x35d3c`, `0x19d3c`, `0x2153c` | More [forms of ID3v2](#id3) (420 bytes) |
| all four | `0x20d4`, `0x20c8`, `0x2020`, `0x2140` | The size of the bank with that code |
| all four | `0x12de2`, `0x359e2`, `0x199e2`, `0x211e2` and eight more in each | The ID3v2 parser calls that code |
| all four | `0x12d04`, `0x35904`, `0x19904`, `0x21104`, and `0x12c70`, `0x35870`, `0x19870`, `0x21070`, and `0x12cca`, `0x358ca`, `0x198ca`, `0x210ca` | ID3v2.2 uses it for its UTF-16 texts |
| all four | `0xbf2c`, `0x2a72c`, `0x17f2c`, `0x16f2c` | The address of the [Ogg parser](#ogg-pages) |
| all four | `0x14534`, `0x37134`, `0x1b134`, `0x22934` | The FLAC parser looks for the comments in the first 256 MB of the file, not 2 MB, so a large cover before them does not hide them |
| `btengine.ap` | `0x7392`, `0x7444` | The genre packet holds 52 bytes, not 20, and the artist packet moves up behind it |
| `btengine.ap` | `0x2e5c` | A key number without a meaning goes to the unused byte `0x10e527` for `mengine.ap`. Stock drops it |
| `btengine.ap` | `0x2de0`, `0x6848`, `0x5800`, `0x6996` | A [pairing code](avrcp-gaps.md#pairing-code) from the module is stored, and the user's answer goes back |
| `bt.ap` | `0x5528`, `0x5584`, `0x592c`, `0x59ec`, `0x844` | While it connects, the player shows that code and asks the user to compare it |
| `btengine.ap` | `0x61e0` | A receiver's volume becomes the nearest level, so [no press is lost](avrcp-gaps.md#lost-volume-presses) |
| `music.ap`, `setting.ap` | `0x3d56`, `0x395c`, `0x3ec8`, `0x814` | When they open, both take over a receiver's shuffle and repeat choice |
| `mengine.ap` | `0x2ba4` | The check that runs four times a second also calls the sender while a receiver is connected |

Offsets are in the order `mengine.ap`, `music.ap`, `playlist.ap`, `mainmenu.AP`.

**Version text.** System Info shows `MDL-` and the value of `--version` (default `dev`) instead of `AGP-M3-V1.0`. The date stays
`2025/07/04`, so it still names the stock firmware below the patch. **Confirmed** (static): both texts are entries `0x94` and
`0x95` of `config.bin`, and among the `.ap` apps only the About screens of `setting.ap` read them (`0x180a15c6`, `0x182612fc`). The new
text stays inside the 12 bytes of the old one, so it holds at most 11 characters. **Confirmed** (spare unit, 2026-12-29): the screen shows `MDL-dev`.

- A song without a track number uses the digits that start its file name. Without those, it sorts after the others by title.
- The AVRCP specification asks a player without a title to identify the track in another way (1.6.3, Appendix E). The
  file name does that.
- The lists change only after the player rebuilds its library.

### Sort numbers

Stock sorts the songs of an album by one byte for each song, and reads two digits of a UTF-16 track number, so track 103 counts as 10.

With the patch, the record holds the disc number minus one in the upper 6 bits of the sort number and the track number in the lower 10, or `0xffff` for a song without a number.
Before the sort by album, `keys` in [`playlist.s`](../../patches/player_tags/playlist.s) reads these numbers from the records in the library file, one sector for two songs, into memory that is free at that time (`0x128000`).
The record has room for three digits of a track number in UTF-16. Tracks above 1,023 and discs above 64 count as these.

**Confirmed** (emulator): with ID3v2.2 to v2.4, FLAC, Ogg, M4A, WMA, WAV and APE files, and APE tags in MP3 files, an album with tracks up to 999 and discs up to 12 is in order.
So are albums with two discs of 125 tracks each in libraries of 2,048, 2,049 and 4,000 songs, the most that the player lists.
**Hypothesis:** the additional reads take no noticeable time. A scan on a player would confirm it.

### Bluetooth messages

The stock sender (`0x1a171600`) runs only when a song starts from its beginning with a receiver connected. The new one:

- reads the tags at every song start, with or without a receiver, and keeps them.
- sends them when a song starts, and within a quarter of a second after a receiver connects. It does not open the file for that:
  the tag reader and the decoder share one file handle (`0x1d011e30` returns the value it stores at `0x2008c8`, and
  `0x1a031950` stores it at `0x200808` for the decoder).
- sends the elapsed time after the tags (0 for a song that starts from its beginning), and when it differs by more than 2 seconds from the last check, as after a seek.
- sends up to 40 bytes of genre, then the numbers ([format](avrcp-module-patch.md#compared-with-the-specification)).
  Each number has one byte; above 255 none is sent. The stock sender cuts the genre at 8 to 10 characters.
- sends shuffle, repeat, [pause](avrcp-gaps.md#paused-songs) and the battery status with the tags and after each change ([format](avrcp-module-patch.md#shuffle-and-repeat)).
- stores a receiver's shuffle and repeat choice where the settings menu's own message does (`0x20093b`, `0x20093c`, handler `0x1a091a3c`). The
  engine reads both when a song ends (`0x1a0b1ae8`).
- passes that choice on to the player's own screens, [see below](#shuffle-and-repeat-on-the-players-screens).
- keeps the texts as UTF-8, so sending them again needs no conversion.

Apart from the changes in the table, `btengine.ap` stays as it is. Its handler for the position message (`0x332c`) builds UART command `0x32` with the same routines
as the commands the stock player uses (**Confirmed**, code read). An unpatched module ignores all of this.

**Memory.** The raw texts are read into 460 bytes of the sender's own bank (`0x1a171abc`), where the stock converter kept its output.
**Confirmed** (bank tables of all apps, emulator): during playback only `mengine.ap` puts code in that area, and the reader does not switch
that bank. The packet buffer grows by 32 bytes, to `0x304efb`. **Hypothesis:** those bytes are free. No app or driver refers to them, and
`video.ap` uses the area only from `0x304f00`. Songs play and their tags arrive intact on the spare unit (2026-12-29). Playing a video there, then a song, would test the rest.

A receiver's choice waits in `0x10e527`, in the data of `btengine.ap`. **Confirmed** (code read): only the stock code that clears `0x10e520`-`0x10e527`
at each Bluetooth start (`0x1e82fc0a`) touches it, so no old value is left over.

Eight bytes of variables are at `0x200a88`-`0x200a8f`, between two variables of the stock app that the code refers to.
No reference to them exists in `mengine.ap`. **Confirmed** (spare unit, 2026-12-29): with the patch, songs play, pause, skip, seek and
resume normally without Bluetooth, and a Bluetooth speaker that connects during a song shows its tags. Read from a laptop, the module serves
track 1 to 4 of 24 for four songs in a row, and a position that starts near 0 at each song (human test).

### Shuffle and repeat on the player's screens

**Confirmed** (code read): `music.ap` and `setting.ap` each keep a copy of the stored settings at `0x200488`, repeat at `+0x2d` and shuffle at
`+0x2e`. They load it when they open and store it when they close. No other `.ap` app has these two fields. The now-playing screen asks the engine for its
values only when it opens or when its own menu changes them, and a song started from a list sends the copy to the engine (`0x1804118c`). Without
more changes, a receiver's choice would not show on an open screen, and that copy could undo it.

- While either app is open, the engine writes a receiver's choice into its copy. For `music.ap` it also sets the flags with which the
  app's own menu asks for a new icon (`0x20001c`, `0x200003`).
- When either app opens later, it takes the values from the engine, but only if a receiver has changed them since the engine started.
- An open page of the Settings menu may show the old value until it is opened again.
- A choice is stored when either app closes. If neither is open before the player turns off, the old setting returns.

A folder that plays from the file browser has its own numbers for repeat all and off (4 and 5). A receiver's choice is stored with them there.

**Confirmed** (spare unit, 2026-12-29, human test): the icons follow a receiver's choice. The stock drawing code, run in the emulator, picks the
matching icon for each value.

### Battery level

**Confirmed** (code read): every app with a screen measures the battery voltage (`0xc001003c`, 10 bits, average of 7) and keeps the result in shared memory,
right beside the flag that says whether a receiver is connected. The engine
sends it to the module with the settings ([values](avrcp-module-patch.md#battery-status)).

| Address | Value |
|---|---|
| `0x202fca` | Level 0 to 5, from the limits `0x2c2`, `0x2ed`, `0x300`, `0x30c`, `0x335` (0 is almost empty) |
| `0x202fc9` | Charger: 0 not charging, 1 charging, 2 full |

[`tests/test_player_tags.py`](../../tests/test_player_tags.py) runs the stock and patched readers of all four apps, and
the scan and sort of `playlist.ap`, on generated files. It also runs the Bluetooth sender and the periodic check of `mengine.ap`. System calls and storage helpers are replaced, so real file
access, screens and timing are not covered.

**Revert:** flash the unpatched `FWIMAGE.FW` built from the same backup ([recovery.md](../recovery.md#5-stock-reflash-test)).

**Gate:** the stock reflash test passed on the spare unit ([recovery.md](../recovery.md#6-result-of-the-human-test)). Every new
image needs its own approval.

## Formats

**Confirmed** (stock and patched readers in the emulator). The table shows the stock reader. Title means the tag that is read before the file name replaces it.

| Format | Title, artist, album | Genre | Track number |
|---|---|---|---|
| MP3, ID3v2.3 and v2.4 | Yes | Yes, but a number such as `17` or, in UTF-16 and UTF-8, `(17)` is not turned into a name. Fixed by the patch | Yes |
| MP3, ID3v2.2 | Yes | No, the table has `XXX` in place of `TCO`. Fixed by the patch | Yes |
| MP3, ID3v1 | Yes, with the spaces that fill a field, and full fields run on. Fixed by the patch | Yes | Yes, but also a letter of a long comment. Fixed by the patch |
| MP3, [APE tag](#ape-tags) only | No. Fixed by the patch | No. Fixed by the patch | No. Fixed by the patch |
| FLAC | Yes | Yes | Yes |
| Ogg Vorbis | Yes, but non-ASCII text is garbled. Fixed by the patch | Yes | No. Fixed by the patch |
| Ogg Opus | Not playable: the player has no decoder and no entry for the file type | - | - |
| APE | Yes, but non-ASCII text is garbled. Fixed by the patch | Yes, but one that starts with a digit gets another name. Fixed by the patch | Yes |
| M4A, AAC | Yes | Only as a number (`gnre`), not as text (`©gen`). Fixed by the patch | Yes |
| WMA | Yes | Yes | Yes, but text such as `3/12` gives another number. Fixed by the patch |
| WAV | No, never opened for tags. Fixed by the patch | No. Fixed by the patch | No. Fixed by the patch |

Stock drops some [forms](#id3) of ID3 texts. Of several artists, the first is kept, unless they are [one text](#one-routine-for-every-text).

**Confirmed** (emulator): in stock, a FLAC or Ogg comment of over 512 bytes, such as lyrics, can hide every tag after it, depending on its position in the file. The reader keeps 512 bytes of the file in memory
and loads only the next 512 after a read, but a longer comment can end behind those. The patch loads the right ones, also after a title, artist, album or genre of that size in an APE tag.

### WAV and M4A

[`formats.s`](../../patches/player_tags/formats.s) adds these to each copy of the reader. It sits in the unused end of the MP4 parser's bank,
and the bank's size in the table grows from `0x4e0` to `0x6d8`, and to `0x738` in `playlist.ap`. The largest stock bank in the same memory has `0x75c`.

**Confirmed** (emulator): in all four apps the deepest stack use of the reader is that of stock: 168 bytes for ID3v2.4, and 176 in files with an extension of AAC. Texts of every length, and about 20,000 random and damaged files, need no more.

- **WAV:** title, artist, album, genre and track number from `INFO` (`INAM`, `IART`, `IPRD`, `IGNR`, `ITRK` or `IPRT`) and `id3` chunks, before or
  after the sound. The first text found for a field stays. The search ends after 32 chunks.
- **WAV texts** in `INFO` have no declared character set. Valid UTF-8 is read as such, also if the field ends within its first accented letter, and everything else in the code page of the menu language.
- **Unknown file types** are opened as well, and keep their file name.
- **M4A:** `©gen` is read in the same way as `gnre`. The sound can have a 64-bit size, which hides tags after it in stock. An album artist before the artist is no longer taken for it.
- **Disc numbers** of M4A and WMA files are read for the library. Those of M4A files above 99 count as 99, and the sort puts every disc from 64 on last.

**Not measured:** the time at the start of a big WAV file with its tags after the sound. The reader jumps there, and how fast the player does that is unknown.

### Number of tracks

**Confirmed** (emulator): with the patch, the Bluetooth sender gets it from these tags. The library and the player's screens do not use it.

| Format | Tag |
|---|---|
| ID3v2, APE, WAV | The track number in the form `3/12` |
| FLAC, Ogg | The same, or else a comment `TRACKTOTAL` or `TOTALTRACKS`. [`ogg.s`](../../patches/player_tags/ogg.s) reads it in both formats |
| M4A | The second number of `trkn`. The stock parser already puts it into the track text, which the reader then replaces with `No Track`. The patch stops that in `mengine.ap` |
| WMA | `WM/TrackNumber` in the form `3/12`. Stock takes each character for a digit, which gives 2912. [`wma_text.s`](../../patches/player_tags/wma_text.s) passes the text on, as for the other formats |
| ID3v1 | It has no such field |

### One routine for every text

**Confirmed** (emulator): each stock parser stores texts in its own way, so the same title ended after a different number of letters in each format: 26 to 55 in the library, and 31 to 63 on the Now playing screen.
[`text.s`](../../patches/player_tags/text.s) stores the texts of FLAC, Ogg, APE, M4A, WMA, and ID3v2 in UTF-16 and UTF-8. ASCII, Western accented letters and [Windows punctuation](#windows-punctuation) take one byte each, as in a Latin-1 tag. The first other letter
turns the text into UTF-16, or ends it if more letters than UTF-16 has room for come before it. The [limits](#text-limits) are then the same for all of these formats.

The player shows one-byte text in the code page of the menu language. So for each of these letters that is not ASCII, `text.s` asks the system (call 6, function `0x1b`) what its byte means there, and stores it as one byte only if that is the same letter.
**Confirmed** (the tables `V*.TBL` of the package): that holds for all 96 letters from `0xa0` on in Western languages, for some of them in others, and for none in Chinese, Japanese and Korean. There the text becomes UTF-16.
In those languages, the driver (`drv_ui.drv`, `0x12898`) takes each byte from `0x80` on and the next one for one letter, also the `€` that the Chinese table has at `0x80`. So `text.s` converts the byte with a letter behind it, and both have to come back.
The library keeps the bytes. After a change to a menu language with another code page, names with accents or Windows punctuation are shown wrong until the next scan, as stock does with Latin-1 tags at any time.

With the same long or short tags, missing tags and genre numbers, every format gives the same title, artist, album, genre, track number and number of tracks in the library, on the Now playing screen and over Bluetooth.
If a field has several values, the first one counts, also if it is blank. Only blank album artists never count, nor do blank disc numbers in ID3 tags.

These differences between the formats remain:

- ID3v1 has 30 letters, and no number of tracks, disc number or album artist.
- Latin-1 texts in ID3v2 and WAV files stay one-byte text in every menu language, as in stock. If the language is not a Western one, their accents and Windows punctuation can be shown as other letters, and the other formats can end such names earlier.
- WAV `INFO` has no disc number and no album artist. Of repeated fields, the first one that is not blank counts.
- WMA files that store the track number as a number, not as text, have no number of tracks.
- Lyrics3 tags are not read. If one is between an APE and an ID3v1 tag, the ID3v1 tag is used.
- Ogg files with FLAC sound show their file name.
- ID3v2.3 has no separate values. Programs join several artists to one text, such as `First/Second`, which cannot be told apart from a name such as `AC/DC`.

Stock reads tags from ID3v2 in UTF-16, WMA, Ogg and APE without a change of bank. With the patch, each of their texts takes two, as in FLAC and M4A. **Hypothesis:** the scan of a large library is not noticeably slower. Timing it on a player would confirm it.

### Windows punctuation

Windows programs write letters such as `’`, `“`, `”`, `–`, `…`, `€` and `Œ` as the bytes `80` to `9f`, in Latin-1 tags too. Latin-1 itself has only control characters there.

- **Confirmed** (`V1252.TBL` of the package): the player shows these bytes as such letters in Western menu languages. Other code pages have some of them, such as `’`.
- **Confirmed** (emulator): with the patch, every format stores them in one byte if the menu language has the letter there. So `Don’t Stop Me Now` is one album if some of its songs have a Latin-1 tag and others a FLAC or UTF-16 one.
- Some programs copy the bytes to other formats as the control characters `U+0080` to `U+009F`. `text.s` takes them for the same letters.

### Genre numbers

**Confirmed** (emulator): stock turns `(17)` into `Rock` only in one-byte ID3v2 text. With the patch, a genre that is a number from 0 to 147, as `17` or `(17)`, becomes its name in every format. Other numbers stay as they are.
Stock reads `(300)` as number 44. Its list of names also takes `Drum&Bass` and `Club-House` for one name, so each number from 128 to 146 gives the name of the next one, and 147 none. The patch corrects the list. The player's spelling of the names stays.

### UTF-8

**Confirmed** (emulator): stock has one converter for the UTF-8 of FLAC, M4A and ID3v2.4 tags. It does not know letters of four bytes, such as emoji, and repeats the letter before them four times.
It does the same for a byte that is not UTF-8, so `Björk` in Latin-1 becomes `Bjjrk`. [`text.s`](../../patches/player_tags/text.s) replaces it, and takes such a byte for a letter of Latin-1.
Whether the player's font has a given letter is a separate question. A receiver gets [`?` for each emoji](avrcp-module-patch.md).

### Spaces

**Confirmed** (emulator): stock drops the spaces at both ends of each text. If a UTF-16 text starts with one, its byte-order mark goes too, and the text is then read as one letter: `Q` for ` Queen`.
This affects ID3 tags in UTF-16, FLAC, M4A and WMA. [`text.s`](#one-routine-for-every-text) drops the spaces before a text, so stock finds none there and they take no room in a field.

### ID3

**Confirmed** (emulator): stock finds no text in ID3v2 tags of these forms. [`id3.s`](../../patches/player_tags/id3.s) adds them to the parser of v2.3 and v2.4, and [`id3v2_2.s`](../../patches/player_tags/id3v2_2.s) uses them for v2.2. The parsers also read the `id3` chunk of WAV files:

- Big-endian UTF-16, with a byte-order mark or, in v2.4, as encoding 2.
- Unsynchronised UTF-16, where a zero follows some `ff` bytes. In v2.2 and v2.3 the sizes do not count those zeros, so the patch also counts them when it skips a frame, such as a cover.
- v2.4 with an extended header, and v2.4 frames that start with a length or a group.
- UTF-16 without a byte-order mark, which is taken for little-endian.
- v2.4 frames with sizes in the form of v2.3, which some programs write. A byte of over 127 cannot be in a v2.4 size. Other sizes from 128 can be meant either way, so the patch looks
  at the place where the frame would end. The v2.3 size counts only if a frame name, padding or the end of the tag is there, and none of them at the place that the v2.4 size gives.

Stock also keeps only the low byte of a text's size, so 256 bytes read as empty. The patch reads such texts up to the size of the field.
In a damaged v2.4 tag, the frame behind can be broken too. If neither size leads to a frame, the v2.4 size counts. The tags after that frame can then be lost.

[`id3v1.s`](../../patches/player_tags/id3v1.s) copies the ID3v1 texts. A comment of 29 or 30 characters leaves no room for a track number, and stock takes its last but one letter for it.

### APE tags

**Confirmed** (emulator): stock reads them only in APE files, and only without an ID3v1 tag behind them. Otherwise it takes the ID3v1 texts, which end after 30 characters.
[`ape.s`](../../patches/player_tags/ape.s) looks for an APE tag at the end of the file and then before an ID3v1 tag.

- In MP3 files the order is ID3v2, APE, ID3v1. The texts come from one of them, and are not mixed.
- Stock ends the search at an item without a text. The patch goes on.
- Stock takes the character code of a genre's first digit for a genre number, so `17` becomes genre 49, `Gothic`. The patch reads the [whole number](#genre-numbers), and shows `80s Pop` as written.
- An APE tag without any of the known fields, such as one with only volume data, does not count.
- ID3v1 texts in an APE file keep their accents, because only those of the APE tag are read as UTF-8.
- Files with an extension of AAC are read in the same way as MP3 files.
- Stock compares only the start of a name, so `Album Artist` or `ArtistSort` takes the place of `Album` or `Artist` if it comes first. [`ape_name.s`](../../patches/player_tags/ape_name.s) compares the
  whole name. `TrackNumber` and `DiscNumber` still count as `Track` and `Disc`.

### Ogg pages

**Confirmed** (emulator): stock looks for the start of the comments without reading the pages of the file. It misses the start if the size of the last packet on that page leaves 3 when divided by 255. That is usually the
setup header behind the comments, or the comments if they have a page of their own. It also takes the page headers inside long comments, such as a cover before the other tags, for text. Then all tags or the rest of them are lost. Stock knows no track number either.
[`ogg.s`](../../patches/player_tags/ogg.s) replaces that parser, and the one for FLAC comments, which have the same form without pages. It reads the page headers, the track number and, in `playlist.ap`, the disc number.

### Damaged files

**Confirmed** (emulator): the stock parsers never return for some damaged files. An M4A file that ends in the sound, before its tags, and a FLAC file that ends
inside its picture are enough, so an incomplete download can freeze the player. All four copies of the stock reader do this. The stock
engine reads tags only while a receiver is connected. The patched one reads them at every song start, so without a fix it would freeze more often.

[`guard.s`](../../patches/player_tags/guard.s) counts the reads of a parser. It ends the parser at the first read past the end of the file, or
after 16,384 reads. **Confirmed** (spare unit, 2026-12-30): the library scan and playback get past both kinds of file, and both
freeze the stock reader in the emulator. The texts found so far stay, and the file name replaces a missing title. The code sits at the end of the reader's bank, whose size grows from
`0x598` to `0x650`, and to `0x714` in `playlist.ap`. **Confirmed** (bank tables): other banks in the same memory reach `0x6e0` in `mengine.ap` and `0x714` in `music.ap` and
`mainmenu.AP`. `playlist.ap` has no larger one. Its bank is at the same address as those of `music.ap` and `mainmenu.AP`, and no address in that app points behind it.

**Confirmed** (`fat16n.drv`, `fat32n.drv`, `exfatn.drv`): a seek past the end of a file fails and leaves the position as it is. The emulator does the same.

### Similar names

Stock sorts and groups each list by a key of 8 letters. `similar` in [`playlist.s`](../../patches/player_tags/playlist.s) runs after the sorts by album, artist and
genre. For songs with the same key, it reads the whole name back from the library file, sorts them by it, and gives each name its own key.
The next stock step only checks whether two keys are equal.

- The library file is open for reading and writing at that point. **Confirmed** (code read): stock reads, seeks and writes with the same open mode (`0x180e12ec`).
- Going back to the end of the written part is a seek inside the file. **Confirmed** (code read): stock creates it with 3,000 sectors before the scan (`0x180e1130`), and its own
  scan of M3U playlists also reads back, seeks forward and goes on writing (bank `0x188a1800`).
- The 8 KB at `0x126000` are free then, because the next step (`0x1c4021f8`) fills them with its result. **Confirmed** (emulator): random bytes there change nothing.
- Case is ignored, as in stock. The key and the names go through the same conversion to the menu's code page.
- Up to 239 names can share 8 letters. The names after those share one entry.
- An album stays one entry if its artists differ, so compilations stay whole. Albums with the same name are kept apart by their [album artist](#album-artist).
- An album whose name ends in `[Disc 1]` and `[Disc 2]` is two entries. The disc tag keeps the discs in one.
- If the menu language is not a Western one, an album is divided if some of its files have a name of over 12 letters with accents or Windows punctuation in Latin-1 and others in another encoding, because the [lengths](#text-limits) differ.

**Confirmed** (emulator): in six random libraries of 40 to 1,100 songs in five tag formats, and in one of 2,060 songs, each name has one entry, tracks are in order, and
the song records are the same as without this change.

**Confirmed** (spare unit, 2026-12-31, human test): 13 test songs whose album, artist and genre names mostly start with the same 8 letters are listed as six albums, in track order.
The artist and genre lists are right too. The headphone jack, the built-in speaker and Bluetooth song info still work.

**Not measured:** the exact scan time. The scan reads one more sector for each song in a group of similar names, in each of the three lists.
On the spare unit, the difference was not noticeable (human tests, before and with the [album artist](#album-artist)). With the album artist, the album list also needs this for names that fit in the 8 letters:
in the emulator, the sorts of 400 songs in 40 such albums read 400 sectors for the albums, 400 for one longer genre name that all songs share and 200 for the [sort numbers](#sort-numbers). Stock reads none. A library with thousands of similar names is untested.

### Album artist

Stock does not read this tag, so it lists two albums called `Greatest Hits` as one. The patch keeps them apart in three steps:

1. **Read.** Each parser gets its bytes through one function, which [`guard.s`](../../patches/player_tags/guard.s) already replaces. When it returns the name `TPE2`, `TP2` or `aART`,
   `album_artist` changes that to the name of the disc number and points the field to 26 free bytes of the record. For the other formats, `owner` in
   [`ogg.s`](../../patches/player_tags/ogg.s), [`ape_name.s`](../../patches/player_tags/ape_name.s) and [`wma.s`](../../patches/player_tags/wma.s) does this for `ALBUMARTIST` or `ALBUM ARTIST` (Ogg and FLAC), `Album Artist` or `AlbumArtist`
   (APE tags) and `WM/AlbumArtist`. [`text.s`](#one-routine-for-every-text) stores the text in every format.
   Stock stops reading an ID3v2 tag after seven known frames. With the album artist and the disc number, all seven are in use. A blank one of these two does not count as found, so the next one is read too, and a track number behind them would be lost. The patch goes on to the end of the tag.
2. **Store.** `names` turns the text into a number of three bytes in the record, and the patch makes stock copy 255 bytes of the record to the library, not 244.
3. **Sort.** `similar` compares the number after the name. For albums it no longer skips names that fit in the 8 letters, such as `Live`.

- Songs without an album artist join the first album of their name. Without any such tag, the list is as before.
- The number covers the first 25 letters, or 11 if the text needs UTF-16. Two artists whose names start with the same letters up to there count as one.
- Small letters count as capitals. The number is the same in every tag format, also for names with accents, so an album can mix them. In menu languages that are not Western ones, that holds for accented names of up to 11 letters only, because Latin-1 texts keep 25 letters there and other ones 11.
- A blank tag counts as none, and spaces do not count.
- Albums with the same name are in no particular order, and the list shows only the name. The covers tell them apart.

**Confirmed** (emulator): with ID3v2.2 to v2.4, FLAC, Ogg, M4A, WMA, WAV and APE files, and APE tags in MP3 files, each album artist gets one entry in track order, wherever the tag is in the file, and the other fields of the record are
the same as without the tag.

**Confirmed** (spare unit, 2027-01-01, human test): the album list shows two albums with the same full name as two entries, and each opens its own songs.

## Text limits

**Confirmed** (buffer sizes in each caller, emulator):

| Where | Title | Artist, album | Genre |
|---|---|---|---|
| Library | 56 bytes | 28 bytes | 28 bytes |
| Now playing | 92 bytes | 52 bytes | not read |
| Bluetooth, stock | 92 bytes, 64 read | 52 bytes | 20 bytes |
| Bluetooth, patched | 72 bytes of UTF-8 | 52 bytes of UTF-8 | 40 bytes of UTF-8 |

UTF-16 text takes two bytes per character, plus four for the byte-order mark and the end. The stock reader also copies at most 64 bytes of
an ID3 text, so a UTF-16 title ends after 31 characters. With the patch, a title in ASCII or with Western accents or Windows punctuation has up to 55 letters in the library, 91 on the Now playing screen and 72 over Bluetooth [in every format](#one-routine-for-every-text). One in UTF-16 has up to 26 and 44. In UTF-8, Latin letters take one byte, accented and Cyrillic ones two, Chinese and
Japanese ones three.

In the library of the stock player, UTF-16 leaves 12 letters of an artist, album or genre. ID3v2.4 UTF-8, FLAC, M4A and WMA tags are
stored the same way. Tags in one-byte text get 27 letters.

**Confirmed** (emulator and spare unit, 2026-12-30): with the patch, the scan stores these names as one-byte text, so 27 letters fit.
A letter that needs UTF-16 ends the name if more than 12 letters come before it. Otherwise the name stays in UTF-16, with 12 letters.
With 2,240 random songs in ten tag formats, some of them damaged, the order, the groups and the rest of each record are the same as without this change.
The reader writes the longer text to bytes `0x38` to `0xf6` of the record, which are filled in only later, so the scan needs no other memory.

**Confirmed** (code read): the album screen (`music.ap` `0x18361000`) shows nine covers and the name of the selected album. It copies up to 28 bytes
from the library (`0x1c9b0e9e`) into a 52-byte buffer. **Hypothesis:** a name that is too wide scrolls, because the result of the drawing call starts
or stops a timer (`0x18361392`). A long album name on a player would confirm it.

The track number field holds up to nine characters during the scan ([sort numbers](#sort-numbers)). The Bluetooth sender has room for `100/120`, and sends no number above 255.

## Library file

**Confirmed** (`playlist.ap` scan and sort run in the emulator): `MUSIC.LIB` has a 512-byte header, one 256-byte record per
song (at most 4,000), and sorted index tables.

| Record offset | Contents |
|---|---|
| `0x00` | Title, 56 bytes |
| `0x38`, `0x54`, `0x70` | Artist, album, genre, 28 bytes each |
| `0x8c` | Track number text, 8 bytes |
| `0x9a` | [Sort number](#sort-numbers), u16 |
| `0x9c`, `0xa8` | File position |
| `0xf4` | 12 bytes that stock does not copy to the library. The patch stores the number of the [album artist](#album-artist) in the first 4, and the disc number text from `0xf8` |

## What Bluetooth still lacks

Attribute numbers are from the AVRCP specification 1.6.3, Appendix E. Only the title is mandatory.

| Attribute | State | What it needs |
|---|---|---|
| 1 title | File name in stock, tag with this patch | - |
| 2 artist, 3 album, 6 genre, 7 playing time | Sent | - |
| 4 track number | Sent with this patch and the matching [module patch](avrcp-module-patch.md) | - |
| 5 total tracks | The same, where the tag has the form `3/12`. Also from [other tags](#number-of-tracks). ID3v1 gives none | - |
| 8 cover art | Not sent | An image path from the player over the 115200 baud UART, and an image server in the module. Neither exists |

## Overlays

**Confirmed** (tables at file offsets `0x80c`-`0x2800`): an `.ap` file holds code banks, listed as `{file offset, address, size}`.
Address bits above 17 are the bank number, and banks with the same low bits share RAM. The system copies a bank from
flash at each switch, which also resets its variables. The rest of the format is in [module-re.md](module-re.md).
