# Feature status

What the patches change, compared with stock firmware 20250704. What they do not change: [known limitations](../README.md#known-limitations).

- **Verified on device:** checked on a real M3PL, the one test unit.
- **Emulator only:** built and passes simulated tests, but not checked on a player yet.

## On the player

| | Stock | With Mandal | Status |
|---|---|---|---|
| Song titles | Always the file name | The title from the song's tags. The file name is used only if there is none | Verified on device |
| Album order | Often alphabetical by file name | By track number | Verified on device |
| Albums with several discs | Discs are mixed together | Disc 1 first, then disc 2 | Verified on device |
| Albums with 100 or more tracks, more than 36 tracks on a disc or more than 7 discs | Often in the wrong order | By disc and track number, up to 64 discs with 1,023 tracks each | Emulator only |
| Genres in older MP3 files (ID3v2.2) | Shown as unknown | Read from the file | Verified on device |
| Tags in WAV files | Not read, so the file name is shown | Title, artist, album, genre and track number, with accents and non-English letters | Verified on device |
| Long artist, album and genre names in the lists | Cut after 12 letters in many files, such as FLAC, M4A and newer MP3 files | Up to 27 letters. Names with other letters than Western European ones, or with emoji, can still end after 12 | Verified on device, except for the longer names with accents or curly quotes and genres of over 17 letters |
| Similar names, such as "Greatest Hits 1980" and "Greatest Hits 1990" | One entry for all names with the same first 8 letters | One entry for each name | Verified on device |
| Albums with the same name by different artists | One entry, with the songs mixed | One entry for each album artist, if the songs have that tag. Artists whose names start with the same 25 letters count as one, or 11 letters in other alphabets than Western European ones. Compilations stay whole | Verified on device, except for artists that start with the same 11 letters |
| Track and disc numbers in Ogg files | Not read | Read from the file | Verified on device |
| FLAC and Ogg files with long lyrics or a large cover in their tags, and long texts in APE tags | Tags stored after them can be missing | Read from the file | Verified on device |
| A few Ogg files, depending on the sizes in their first pages | All tags are missing | Read from the file | Verified on device |
| MP3 files with less common ID3 tags: UTF-16 text that is big-endian, unsynchronised or without a byte-order mark, and some ID3v2.4 options | Some or all tags are missing | Read from the file | Verified on device |
| MP3 files with APE tags and no ID3v2 tags | Not read | Read from the file | Verified on device |
| APE files that also have an ID3v1 tag | Names end after 30 letters | The full names from the APE tag | Verified on device |
| M4A files with a 64-bit sound size before the tags | All tags are missing | Read from the file | Verified on device |
| Disc numbers in M4A and WMA files | Not read, so discs are mixed together | Disc 1 first, then disc 2 | Verified on device |
| Album artist or sort names stored before the album or artist in APE and M4A files | Can be shown as the album or artist | The right album and artist | Verified on device |
| Emoji in FLAC, M4A and newer MP3 files | The letter before it is repeated four times | Read from the file. The player may not be able to draw it, and a Bluetooth device gets `?` | Verified on device |
| Accents in FLAC, M4A and newer MP3 files whose tags are not in UTF-8, as they should be | A letter is repeated, such as `Bjjrk` for `Björk` | Shown correctly for Western accents | Verified on device |
| Artist and album names that start with a space, in many files | Only the first letter is shown | The whole name, without the space | Verified on device |
| MP3 files with old ID3v1 tags | Full fields run on into the next one, and a long comment can give a wrong track number | Shown correctly | Verified on device |
| Damaged or half-downloaded songs | Some can freeze the player | The song's file name is shown, or the tags found so far | Verified on device |
| Track numbers such as `3/12` in WMA files | Read as another number, so the album is out of order | Read correctly | Emulator only |
| APE tags with an empty field | The tags after it are missing | Read from the file | Emulator only |
| Genres that start with a digit in APE tags | Another genre is shown, such as `SouthernRock` for `80s Pop` | Shown as written | Emulator only |
| Genres stored as a number, such as `17` or `(17)` | The name is shown for a few files only | The name in every format, such as `Rock` | Emulator only |
| Genre numbers from 127 to 147 | The name of another genre, or none | The right name | Emulator only |
| Curly quotes, dashes and `€` in tags | FLAC, M4A and newer MP3 files that were converted from older MP3 files can show a wrong character | The same character in every format | Emulator only |
| Long titles | The file name is shown instead | Up to 55 letters in the lists and 91 on the Now playing screen, the same in every format. Titles with other letters than Western European ones, or with emoji, can end after 26 and 44 | Emulator only |
| M4A files without an artist | Listed under `Unknown Author` | Listed under `Unknown Artist`, as in the other formats | Emulator only |
| Genre in M4A files | Often missing | Read from the file | Verified on device |
| Accents and non-English letters in Ogg and APE files | Garbled | Shown correctly | Verified on device |
| Libraries with more than 2,048 songs | Some albums play in the wrong order | By track number | Verified on device |
| Version in System Info | `AGP-M3-V1.0` | `MDL-` and the Mandal version, so you can tell it is installed | Verified on device |

Song lists change after the player rebuilds its music library.

Your music stays on the player when you install Mandal. The player part resets the settings, and both the player and the Bluetooth part remove the paired devices, so you need to pair them again.

## On your Bluetooth speaker, headphones or car

Stock sends no song info at all. What you see also depends on what your device can show.

| | With Mandal | Status |
|---|---|---|
| Title, artist and album | Shown, and updated with each song | Verified on device |
| Track number | Sent, with the album's number of tracks if the song's tags have it, such as `3/12` | Verified on device. The number of tracks in M4A, WMA, FLAC and Ogg files: emulator only |
| Song length and position | Sent, and right after you skip within a song | Verified on device |
| Song info when connecting during a song | The current song is shown, not the one before it | Verified on device |
| Pairing with a code | When you connect from the player, it shows the six-digit code and asks if it is the one on your device. Stock shows no code, and some cars then refuse to pair | Verified on device with a car and a laptop |
| Bluetooth name | `AGPTEK M3PL` instead of `ZS285AH_TARNS` | Verified on device |
| Genre | Sent | Verified on device |
| Device type | Announced as a portable audio player. Stock says it is a video recorder, so some devices show the wrong icon | Verified on device with a laptop |
| Phone features | Not announced. Stock connects as a phone as well, so a car could list the player as one | Verified on device with a car and a laptop |
| Volume from the player | Accepted by more devices. Some refuse the stock player's volume | Verified on device |
| Volume changed on your device | The player's volume buttons continue from there. With stock, the next press jumps back to the old volume | Verified on device |
| Volume steps | Each press of a volume button counts. With stock, a press can do nothing if your device rounds the volume | Verified on device with a car and a laptop |
| Buttons the player does not have | Rewind, fast forward and mute are refused. Stock reports them as done | Verified on device with a laptop |
| Long names | Up to 72 characters of the title, 52 of the artist and album, and 40 of the genre. Accents and non-English letters fit fewer. The same in every format | Verified on device with a laptop for MP3, emulator only for the full title in FLAC, Ogg, M4A, APE and some MP3 files |
| Progress display | Regular position updates for devices that ask for them | Verified on device with a car and a laptop |
| Connecting while paused | Shown as paused, not as stopped | Verified on device |
| Play status when connecting during a song | Shown as playing, also if your device opens its remote control connection after the sound has started | Verified on device with a laptop |
| Muting your device | It stays muted. The stock player may turn it back up, once per connection | Verified on device with a laptop |
| Position after a new connection | The first song starts at 0, and a song that was cut off keeps its place | Verified on device with a laptop |
| Shuffle and repeat | Can be shown and changed from the device, if it has buttons for them. The player's own screen follows. A change starts with the next song | Verified on device |
| Player list | A device that asks which players there are gets `AGPTEK M3PL`. Your songs cannot be browsed from the device | Verified on device with a laptop |
| Battery | Normal, low, almost empty, charging or full, for devices that show it. Not a percentage | Verified on device with a laptop for normal, charging and full. Low and almost empty: emulator only |

Details and limits: [player](research/player-metadata.md) and [Bluetooth](research/avrcp-module-patch.md).
