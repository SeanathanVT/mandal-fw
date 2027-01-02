# AVRCP module patch

A patch to the ATS2851 module firmware that serves track metadata over AVRCP. It is built and passes
its emulator tests. **It runs on one spare unit, and a Bluetooth speaker shows its track info. Nothing here is approved for flashing another unit**; see
[Gates](#gates-before-any-flash).

Date: 2026-12-26. Target image: the A09/A16 `btupg.hex` (7.7.0_2211110908, sha256 `83518a9a…`),
decrypted as described in [bt-upgrade-format.md](bt-upgrade-format.md#partition-cipher). It is not
the M3PL's own image. Addresses are for its `zephyr.bin`, loaded at `0xbf000000`.

---

## Why the module

The stock host sends track info to the module, and the module image discards it. The evidence is in
[bluetooth.md](bluetooth.md#avrcp-analysis). Track numbers, seeking and tags for a receiver that connects during a song also
need the [player patch](player-metadata.md#bluetooth-messages).

## Images

[`tools/module_patch.py`](../../tools/module_patch.py) builds four update files from the user's own
`btupg.hex`. Sources are in [`patches/module_avrcp/`](../../patches/module_avrcp/).

| Image | Contents | Purpose |
|---|---|---|
| `dump` | Stock plus a flash read-out over Bluetooth | Backup, read by [`tools/module_dump.py`](../../tools/module_dump.py) |
| `avrcp` | Stock plus song info, player settings, battery status, a player list, pairing codes, and the right device type and roles | The feature |
| `avrcp-debug` | `avrcp` plus a log of pairing, AVRCP and volume messages | [Diagnosis](#changes-in-avrcp-debug), read by [`tools/module_trace.py`](../../tools/module_trace.py) |
| `stock` | Vendor code, version code raised | Removes the others again |

The version code must be higher than the installed one, or the updater skips the file (`0xbf0306ce`).

## Changes in `avrcp`

| Where | Change |
|---|---|
| `0xbf00dfe4`-`0xbf00f96c` | New code, 5,196 bytes, over the thread of the `tr_uartm` app |
| `0xbf00b794`-`0xbf00c188` | The [player list](#player-list), 2,028 bytes, over the factory self-test app `att` |
| `0xbf0096f8`, `0xbf00b6b4` | `att` is no longer added to the app-switch list, and the function that starts it returns at once |
| `0xbf04c864`, `0xbf044b9a`, `0xbf0451b4`, `0xbf044ee4` | The browsing channel is registered, asks for its mode, checks the receiver's, and the mode is announced |
| `0xbf0096e8` | `tr_uartm` is no longer added to the app-switch list |
| `0xbf09ac6c` | The key map entry "key 7, short press: next app" is disabled |
| `0xbf09acf8` | The key map entry "key 42, short press: transmitter or receiver mode" is disabled |
| `0xbf06f5dc`, `0xbf06f5f4`, `0xbf06f5fa`, `0xbf0377d6`, `0xbf038ad0` | The module is no longer a [phone, headset or Bluetooth speaker](avrcp-gaps.md#phone-headset-and-bluetooth-speaker-roles) |
| `0xbf012b34` | The log-only `0x31` handler calls `meta_rx`, which stores title, album, genre, artist, track number, number of tracks and total time, and takes the user's answer to a [pairing code](avrcp-gaps.md#pairing-code) |
| `0xbf012b58` | The log-only `0x32` handler calls `position_rx`, which stores the play position and the player's settings |
| `0xbf0b2450` | The AVRCP vendor-command pointer goes to the new handler, which passes on anything it does not serve |
| `0xbf04cfa2` | The call that reports play, pause and stop goes to `play_state` |
| `0xbf055f7e` | The settings lookup goes to `get_setting`, which returns `AGPTEK M3PL` for the device name (`BT_NAME`). The name stored in flash does not change |
| `0xbf0b00a4` | Target SDP SupportedFeatures `0x0002` to `0x0051` (category 1, player, with application settings and browsing). **Hypothesis:** some Controllers need it before they ask for metadata |
| `0xbf0b05a0` | Controller SDP SupportedFeatures `0x0001` to `0x0002`: category 2, the role that [sends the volume](avrcp-gaps.md#volume-category) |
| `0xbf0b2468` | The button pointer goes to `pass_through`, which refuses [buttons that do nothing](avrcp-gaps.md#buttons) |
| `0xbf04c15c` | Frames with an unknown AV/C opcode also reach `pass_through`, which refuses them |
| `0xbf0b2824` | The disconnect pointer goes to `disconnected`, which stops the [module's clock](avrcp-gaps.md#wrong-position) and clears that receiver's notice registrations first |
| `0xbf059f98` | Class of Device `0x2f042c` (VCR) to `0x28041c` (portable audio player), [see below](#device-type) |
| `0xbf045b2e`, `0xbf045b40` | The Target's service record has nine attributes instead of five, [see below](#service-record) |
| `0xbf079a1a` | The module waits 21 seconds, not 5, for the receiver's yes to a [pairing code](avrcp-gaps.md#pairing-code). No effect seen with a laptop |
| `0xbf05a814` | A volume goes to the nearest step, so [no press is lost](avrcp-gaps.md#lost-volume-presses) |
| `0xbf073e14` | The startup clear covers 4 more bytes, `0xbfc2b53c`, which hold the patch's pointer |

Every request gets an answer:

| Request | Answer |
|---|---|
| GetElementAttributes (`0x20`) | Title, artist, album, track number, number of tracks, genre and total time. The title is always present, empty if unknown |
| GetPlayStatus (`0x30`) | Length, position and play state. Length and position are `0xffffffff` while the length is unknown |
| GetCapabilities (`0x10`) | The original handler, with the events `0x01` to `0x0b` below. `VolumeChanged` is [not listed](avrcp-gaps.md#volume-category) |
| RegisterNotification (`0x31`) | `PlaybackStatusChanged` (`0x01`), `TrackChanged` (`0x02`), `TrackReachedEnd` (`0x03`), `TrackReachedStart` (`0x04`), `PlaybackPositionChanged` (`0x05`), `BatteryStatusChanged` (`0x06`), `SystemStatusChanged` (`0x07`), `PlayerApplicationSettingChanged` (`0x08`), `NowPlayingContentChanged` (`0x09`), `AvailablePlayersChanged` (`0x0a`) and `AddressedPlayerChanged` (`0x0b`). Other events are rejected, invalid parameter |
| Player settings (`0x11` to `0x14`) | Repeat (off, one song, all) and shuffle (off, on), [see below](#shuffle-and-repeat). Other settings and values are rejected, invalid parameter |
| SetAddressedPlayer (`0x60`) | Accepted for player 1, the only one. Other IDs are rejected, invalid player ID |
| GetFolderItems (`0x71`), GetTotalNumberOfItems (`0x75`), on the browsing channel | One player, [see below](#player-list) |
| The receiver's battery (`0x18`) | Accepted, no effect |
| Continue and abort (`0x40`, `0x41`) | Rejected, invalid parameter: no reply is ever split |
| SetAbsoluteVolume (`0x50`) | Rejected, invalid command: the [volume is the receiver's](avrcp-gaps.md#volume-category) |
| Buttons | Play, stop, pause, next and previous are accepted. Others are not implemented |
| Commands with another company's ID, and unknown AV/C opcodes | Not implemented |
| A parameter length longer than the frame | Rejected, invalid parameter |
| Character sets (`0x17`) | Rejected, invalid command, as on an Android phone (Koensayr, Trace 33). Support is optional, and text is always UTF-8 |
| Anything else | Rejected, invalid command |

Three faults of the stock image in these answers are fixed (**Confirmed** in its code). The faults in its records, buttons and position are in
[avrcp-gaps.md](avrcp-gaps.md#faults-in-what-is-served).

- It sends nothing for a request it does not know (`0xbf04c2ce`), so the receiver has to wait for a timeout.
- It keeps one transaction label for all events (`session + 147`). In a `btmon` capture of the spare unit
  (2026-12-29), a play state change carries the label of the volume registration. The specification requires the label
  of the event's own registration.
- It answers GetPlayStatus with error, no length and no position.

New tags replace the old ones in one step when the player has sent all of them, so a query during a track change
never returns a blank or mixed track. `TrackChanged` reports `0xffffffffffffffff` until the first track is known.

`PlaybackPositionChanged` is sent once per registration: after the interval the receiver asked for, on play, pause and stop, at a
new track, and when the player reports a seek of more than 2 seconds. The player, the list of players and the
system status ("on") never change, so their three events only get the first (interim) answer.

**Confirmed** (spare unit, 2026-12-29, version code `0x70707`): with all events offered, a Bluetooth speaker registers for `PlaybackStatusChanged`,
`TrackChanged` and `AddressedPlayerChanged`, and gets the interim answer to each. It does not register for the position or the list of players, and does not
send SetAddressedPlayer. Those three pass their emulator tests only. Pause, play, next and previous in the speaker's app control the
player (human test).

**Play status of a new connection.** The firmware takes the play state from the audio channel (`0xbf03ac38`) and drops it while no
receiver is connected (`0xbf04cf94`), so every connection starts as "stopped", also with a paused song. The patch reports "paused"
whenever a song is loaded and no sound is sent. The player also reports a pause ([avrcp-gaps.md](avrcp-gaps.md#paused-songs)), so that the position stops if the connection was lost
during a song. **Confirmed** (spare unit, 2026-12-29, version code `0x7070c`, `btmon` on a laptop): a connection with a paused song gets
"paused" in its first answer. In that capture the position was the song's full length (94 of 94 seconds), and stayed there
when sound started again, until the next song. The likely cause is fixed ([avrcp-gaps.md](avrcp-gaps.md#wrong-position)). **Confirmed** (spare unit, 2026-12-30): a song keeps its place over a reconnect.

**A receiver whose AVRCP channel opens after the sound has started** misses the change to "playing". **Confirmed** (spare unit, 2026-12-30, version code `0x70713`, log of
[`receiver_check.py`](../../tools/receiver_check.py)): the laptop was told "stopped" when it registered and "paused" when it asked during a song, and got no notice of the play status in that
connection. The position went on. The patch takes "playing" from the player's report and the running clock, and sends the notice when the song or the report
arrives after the registration. **Confirmed** (spare unit, 2026-12-30, version code `0x70715`): the same laptop is told "stopped" when it registers, and gets the notice
"playing" 20 ms after the first song's.

**An open audio stream does not mean that a song plays.** The module opens the stream 2 seconds after connecting, also with a paused song, and sends silence. **Confirmed** (spare unit,
2026-12-30, version code `0x7071a`, [`receiver_check.py`](../../tools/receiver_check.py)): the player stays paused, and the laptop is told "playing", with a running position. The patch
lets the player's report of a pause count more than the stream, and the same test passes with version code `0x7071b`. The player reports a pause and its end within a quarter of a second. The stock player reports neither, so with it the stream decides.
**Confirmed** (emulator): the status stays "paused" and the position stands still until the player reports the end of the pause.

### Shuffle and repeat

1. The player reports its settings with the tags and after each change: a position message (`0x32`) from `0xff00` on, a time that no
   song reaches. The low byte is `0x80`, plus `0x20` while paused, `0x10` for shuffle, and repeat (0 off, 1 one song, 2 all).
2. A receiver's choice goes to the player as a key message (UART command `0x01`) with the same byte as its key number. The
   [player patch](player-metadata.md#bluetooth-messages) stores it, and the engine uses it for the next song.
3. The module answers with the settings that the player reported last, and sends `PlayerApplicationSettingChanged` when they differ
   from the report before.

- Until the first report, the module answers with the player's defaults: repeat all, shuffle off.
- The player's fourth repeat mode plays the start of each song. AVRCP has no repeat value for it, so the player reports it as off. Any
  change by a receiver ends it.
- The player takes a choice while a song plays or is paused. One made while it is stopped waits for the next song.
- Both images are needed. With the older player image, a receiver's choice is accepted but has no effect.
- The player's own screens follow a change by a receiver ([how, and the limits](player-metadata.md#shuffle-and-repeat-on-the-players-screens)).

**Confirmed** (spare unit, 2026-12-29, version code `0x7070c`): a laptop (BlueZ) turns shuffle on and off and sets all three repeat modes. Each
of the five changes is accepted, and `PlayerApplicationSettingChanged` follows 33 to 234 ms later. The icons on the player follow, one song
repeats, and a change made on the player reaches the laptop (human test).

### Battery status

A receiver that registers for `BatteryStatusChanged` gets the player's battery status, and a notice when it changes.

| AVRCP status | The player's [level and charger state](player-metadata.md#battery-level) |
|---|---|
| 0 normal | Level 2 to 5 |
| 1 warning | Level 1 |
| 2 critical | Level 0, at which the player asks to turn off |
| 3 external power | Charging |
| 4 full | Charged, still plugged in |

- The status comes with the [settings report](#shuffle-and-repeat), in the free bits 2, 3 and 6 of its low byte.
- Until the first report, and with an older player image, the module answers "normal".
- The player reports only while a song is loaded. AVRCP has no percentage.

**Confirmed** (spare unit, 2026-12-30, with a laptop): "normal", "external power" and "full" follow the charger, each with a notice. "Warning" and "critical" pass their emulator tests only.

### Notices at a new song

A new song completes up to five registrations, in this order: `TrackReachedEnd`, `PlaybackPositionChanged`, `TrackChanged`,
`TrackReachedStart`, `NowPlayingContentChanged`. The position comes before the new song, as on an Android phone
(Koensayr, Trace 82).

- **End of a song.** The module compares its own clock with the song's length. A song that is skipped earlier gives no notice. A skip or a
  pause in the last 2 seconds counts as the end. After the last song, the notice comes when the sound stops. A song of
  unknown length has no end notice.
- **Start of a song.** Also sent when the player goes back to the beginning of the same song.
- **List of songs being played.** The specification (5.10) lets a player without a shared list use the current song as the list, so
  it changes with every song. For a fixed list of several songs, a new song alone should not complete this event (6.9.5). An Android phone
  sends it with every song as well (Koensayr, Trace 82).

**Confirmed** (spare unit, 2026-12-29, version code `0x7070c`, `avrcp-debug` log): a Bluetooth speaker registers for `NowPlayingContentChanged`. A new song
completes `TrackChanged`, then `NowPlayingContentChanged`, and the Bluetooth speaker registers for both again. It asks for the tags once, 16 ms after
the notices. A laptop (BlueZ) registers for the position as well, and gets position 0, `TrackChanged` and `NowPlayingContentChanged` in this
order within 9 ms, at all four new songs of a `btmon` capture. The first song of two captures
also got a notice with 4 seconds 56 to 59 ms later, and was back at 0 within another 26 ms ([cause and fix](avrcp-gaps.md#wrong-position)). **Confirmed** (spare unit, 2026-12-30): at the end of a song, a laptop
gets `TrackReachedEnd`, `TrackChanged`, `TrackReachedStart` and `NowPlayingContentChanged` in this order.

### Player list

A receiver opens a second L2CAP channel (PSM `0x1b`) and asks which players there are. The answer is one: ID 1, `AGPTEK M3PL`, type audio, with the
current play status. Source: [`browse.c`](../../patches/module_avrcp/browse.c).

| Command | Answer |
|---|---|
| GetFolderItems (`0x71`), list of players | The player. A first item above 0 gives "range out of bounds" |
| GetTotalNumberOfItems (`0x75`), list of players | 1 |
| Both, for folders, search results or the songs being played | Error "player not browsable" |
| SetBrowsedPlayer, ChangePath, GetItemAttributes, Search (`0x70`, `0x72`, `0x73`, `0x80`) | Error "player not browsable", because the player offers no folders. SetBrowsedPlayer with an ID other than 1 gives "invalid player" |
| Anything else | General Reject (`0xa0`) |

- **Features of the player.** Play, stop, pause, next, previous and "advanced control" are set, "browsing" is not. Android's
  current source sends the same for a player without folders, plus rewind and fast forward (`gfi.cc`), which [do nothing here](avrcp-gaps.md#buttons). The service record does declare browsing, because the channel exists.
- **The channel** uses Enhanced Retransmission Mode, as AVRCP requires, with one frame under way in each direction and frames of up to 335 bytes. An answer that is not acknowledged within 2 seconds
  is followed by a poll every 12 seconds. The channel closes when as many polls as the receiver allows get no reply. A receiver that
  says it is busy gets no answer until it is ready.
- **Other channels** refuse that mode, because the stock code would agree to it and then fail. Their setup is otherwise as in stock.
- One receiver at a time can have the channel.
- **Buffers** come from the same pools as in stock code: the default one for answers, and the signalling one (`0xbfc25264`, 4 buffers of 56 bytes) for the reply to a
  configuration request. The player list does not fit in a signalling buffer.

**Confirmed** (emulator, with the module's own L2CAP and network buffer code): the channel opens in either order of configuration, survives lost, damaged, repeated and out-of-order frames, closes on a
protocol error, and opens again. Without encryption the stock code refuses it. The configuration requests of the other channels are the same bytes as in stock.

**Confirmed** (source read): the options fit what Linux (`l2cap_core.c`) and Android (`l2c_fcr.cc`) ask for and accept. BlueZ opens the channel by itself when
the record has the browsing feature, and Android only opens a channel for this in Enhanced Retransmission Mode.

**Confirmed** (spare unit, 2026-12-30, version codes `0x7071a` and `0x7071b`):

- A laptop (BlueZ 5.88) opens the channel by itself and shows a player of type audio with the name `AGPTEK M3PL`, also after each of two reconnects (version code `0x7071a`).
- A car asks for the channel (`avrcp-debug` log, version code `0x7071b`). Its song info and controls work as before (human test).
- A Bluetooth speaker still pairs and works.

**Hypothesis:** the car also asks for the list. Its first requests were no longer in the log. A log read soon after connecting with a paused song would show them.
A car that sees the browsing feature may also offer a menu for songs, which would stay empty.

**The self-test app is unused.** **Confirmed** (scan of the image for every pointer and every MIPS16 or MIPS32 jump into its 2,548 bytes): apart from the crash log's symbol table and the
list of apps, only two places lead there, the startup list (`0xbf0096f8`) and a factory test command (`0xbf00b6b4`, from `0xbf00a53c`). The patch closes both. Its variables
(`0xbfc25520`-`0xbfc25577`) have no other user, and two of them now hold the channel's registration and memory pointer.

### Service record

A receiver reads the AVRCP Target record before it uses the profile. The stock record has no names and no browse group. `avrcp` adds
four attributes. AVRCP requires only `0x000d`, for the browsing channel:

| Attribute | Value |
|---|---|
| Browse group list (`0x0005`) | Public browse root (`0x1002`), so a search for all public services finds the record |
| Additional protocols (`0x000d`) | L2CAP PSM `0x1b` and AVCTP 1.4, the [player list's](#player-list) channel |
| Service name (`0x0100`) | `AV Remote Control Target` |
| Provider name (`0x0102`) | `AGPTEK` |

The reason is in the traces of
[Koensayr's investigation](https://github.com/SeanathanVT/koensayr/blob/main/docs/INVESTIGATION.md):

- A car registered for no events in one capture, and 143 times in the next, after a provider name was added to the player's
  record (Trace 78). **Hypothesis:** the name helps. It is not the only factor: the car also registered in an older capture without
  the name, and did not in a later one with it.
- That change had replaced the browse group list. Another car then read the capabilities and sent nothing more (Trace 87).
  So the record needs both.

The new table is in the patch (`target_record`). The stock code that registers the record (`0xbf045b1c`) gets its address and length.
**Confirmed** (spare unit, 2026-12-29, version code `0x7070c`): a `btmon` capture of a new pairing shows both names. In the emulator, the module's own
SDP server returns all nine attributes, also in several parts to a receiver with a small limit.

### Device type

A device announces its type as a Class of Device when it connects. **Confirmed** (code read, and connection requests in nine `btmon` captures): the stock
transmitter mode announces `0x2f042c` (`0xbf059f7c`), a VCR that also offers networking, positioning and rendering. The patch announces `0x28041c`:

- Major class Audio/Video, minor class Portable Audio.
- Services Audio and Capturing. BlueZ gives an audio source Capturing as well (`get_uuid_mask` in `src/adapter.c`).

**Confirmed** (emulator): the module's function returns the new value in transmitter mode, and the stock headset value in receiver mode.
**Confirmed** (spare unit, 2026-12-30): a laptop, a car and a Bluetooth speaker connect with it.
**Hypothesis:** a receiver shows a fitting icon. One that showed the wrong icon for the stock player would confirm it.

### Compared with the specification

Checked against AVRCP 1.6.3 (Table 4.5, Appendix E) and the conformance form `AVRCP.ICS.p20` (Table 7), for a category 1 Target:

| Requirement | Status | `avrcp` |
|---|---|---|
| GetCapabilities, GetElementAttributes, GetPlayStatus, RegisterNotification | Mandatory | Yes |
| `PlaybackStatusChanged`, `TrackChanged` | Mandatory | Yes |
| Title attribute | Mandatory | Yes |
| Continue and abort | Mandatory | Always rejected, because no reply is split |
| SetAddressedPlayer, `AddressedPlayerChanged`, `AvailablePlayersChanged` | Mandatory | Yes, for one player |
| Player list: GetFolderItems, GetTotalNumberOfItems, on a browsing channel | Mandatory | Yes |
| `PlaybackPositionChanged` | Optional | Yes |
| Player settings: repeat and shuffle, `PlayerApplicationSettingChanged` | Optional | Yes |
| `BatteryStatusChanged` | Optional | Yes |
| `TrackReachedEnd`, `TrackReachedStart`, `SystemStatusChanged`, `NowPlayingContentChanged` | Optional | Yes |
| Buttons: play, stop | Mandatory | Yes, but play is a [toggle](avrcp-gaps.md#buttons) |
| Declared categories | Mandatory | Yes: Target category 1, Controller category 2 |
| Group navigation, folder browsing, cover art | Optional | No |

So `avrcp` serves every mandatory item, with one deviation: play is a toggle. What each missing item would take: [avrcp-gaps.md](avrcp-gaps.md).

**The position is the module's own clock.** It starts at each track change, and stops on pause and when the receiver disconnects. The stock player never sends
the elapsed time (`0x32`), so with it the position is wrong after a seek. The patched player sends it after a seek and when a
receiver connects, in whole seconds.

**Track numbers arrive inside the genre packet.** Its last three bytes are a zero, the track number and the number of tracks. The
patched player sends 52 bytes, with at most 40 of genre (**Confirmed** on the spare unit: genre `Punk`, track 3 of 15). The stock player
sends 20, and the module looks for no numbers there. **Confirmed** on the spare unit (2026-12-29, version code `0x70706`): the module serves the numbers and
the position to a laptop. The Bluetooth speaker asks for the numbers, and never asked for the position in the logs.

**Confirmed** (static analysis of this image):

- **The overwritten code is unused in a player.** `tr_uartm` makes the module the UART master. Startup
  launches `btmusic` or `tr_line_in` (`0xbf0096a4`). Nothing outside the overwritten body branches into
  it; its only other references are the app's own thread start and the crash log's symbol table.
- **`tr_uartm` can no longer be reached by cycling apps.** In the stock image, "next app" goes from
  `tr_line_in` straight to `tr_uartm`. A short press of key 7 on the module's ADC key input
  (`0xbf09ac6c`, a reading of 10 to 43) and the end of USB disk mode (`0xbf014394`) both send "next app".
  With the list entry removed, the cycle is `tr_line_in`, `btmusic`. The key 7 entry is disabled as
  well, because leaving `tr_line_in` would probably stop the audio. **Hypothesis:** the M3PL does not wire
  that key input; board inspection would confirm it.
- **The player does not request the switch.** No builder for the module commands that change the app or
  send key events (`0x2e`, `0x2f`) was found in `btengine.ap` (20250704).
- **The pointer's address is free.** `0xbfc2b53c` is the alignment gap between the end of `.bss` and the
  next object. Its only reference is the startup clear's end marker.
- **Memory use is one allocation of 840 bytes** (844 in `avrcp-debug`), kept until a restart, from the module's heap of 7 pages of
  2 KiB. The firmware panics when that heap runs out (`0xbf074b18`), so the patch reads the free page count
  (`0xbfc2923c`) first. With fewer than two free pages, the module runs without metadata and tries again at
  the next command. The [player list](#player-list) adds 280 bytes, only once a receiver opens its channel. An upgrade needs three free pages. **Confirmed** (emulator): the module's updater still
  completes with both allocations, and with the log. **Hypothesis:** enough pages are free in normal use.
  Reading that byte on a running module would confirm it.
- **Stack use is small.** The longest new path on the UART thread takes 308 of its 2,048 bytes, 316 in `avrcp-debug`, and
  the notices take up to 268 of the work queue's 1,280 (`0xbf076d20`), both without the
  module's own buffer allocation. Requests that
  the patch passes on take up to 64 bytes more than in the stock image, on a 1,536-byte stack. The player list takes up to 404 bytes of that stack. An
  answer to a service record request takes 644 in the stock image, and 732 with the patch's longer record (**Confirmed**, emulator).
- **Replies fit.** Network buffers are 680 bytes (10 in the pool, descriptor `0xbfc25234`). The longest
  reply is 309 bytes.
- **The host sends UTF-8.** `mengine.ap` (`0x1a1718a0`) converts UTF-16 tags to UTF-8, passes
  tags with a UTF-8 byte-order mark through, and converts anything else through a code page. It encodes
  surrogates one by one and can cut a character at the field limit, so the module code repairs the text.
  Characters above U+FFFF, such as emoji, become `?`.

**Confirmed** (spare unit, 2026-12-29):

- A Bluetooth speaker shows title and artist from the player (human field test). The stock player showed none
  ([STATUS.md](STATUS.md)).
- In a `btmon` capture, the module accepts the `TrackChanged` registration and answers GetElementAttributes. The
  stock module did not offer `TrackChanged`. Audio ran for 104 seconds with no gap over 0.25 seconds.
- **The player sends tags on time.** In a second capture, the module announced nine track changes 15 to 60 ms before
  the new song's audio began, and served the tags 15 to 60 ms after each notice. A receiver that updates seconds later is
  adding that time itself, or needs something else from the module.
- **The first notice comes with the first song.** The player opens the audio stream on connecting and sends
  silence. The replies hold no attributes until a song starts.
- **With the stock player, the title is always the file name, and long text is cut.** Both happen in the player, before the module
  gets the text. Cause, limits and a player patch: [player-metadata.md](player-metadata.md).
- **The second version of `avrcp` runs** (version code `0x70704`). The speaker's app shows title, artist and
  album; its web app shows no album. A laptop reads the play status and position from version code `0x70707`.
- **Absolute volume works with a Bluetooth speaker.** A laptop (BlueZ) [refuses it](avrcp-gaps.md#volume-category) from images before the category fix, and accepts it from later ones. In `avrcp-debug` logs, the Bluetooth speaker accepts every level the module sends within about 50 ms, and its app
  follows the player's volume buttons. Its web app does not.
- **With the images of 2026-12-29, a Bluetooth speaker showed the first song late, together with its sound.** With those of 2026-12-30 (module version code
  `0x70711`), the sound starts after about 2 to 3 seconds, also after Bluetooth was turned off and on and after a restart (human test). Which change
  did that is unknown. Before, both started about 14 to 18 seconds into the first song (human timing), also when the player was connected for 88 seconds before it. The log shows the Bluetooth speaker asking for the
  tags and getting them within 30 ms of the song's notice. In the second `btmon` capture, the first song's audio leaves the
  player within 0.5 seconds of its notice. A phone plays its first song on the same Bluetooth speaker almost at once.
  **Confirmed** (static analysis): the module opens the audio stream 2 seconds after any receiver connects, whether or not
  music plays (`0xbf03f94c`, called every 10 ms from `0xbf03fd44`), and suspends it when its line input stops. That silence is not
  the cause: with a song already playing when the Bluetooth speaker connects, its sound starts about as late (human test). The stream
  itself looks normal in three `btmon` captures: SBC at 44.1 kHz, bitpool 48, in real time from the first second. The cause is unknown.
- **A song that started before the receiver connected shows the previous song's tags.** The player sends tags only when a song
  starts while Bluetooth audio is connected, and the module keeps the last tags it got across a reconnect. The
  [player patch](player-metadata.md#bluetooth-messages) sends them on connecting, and the Bluetooth speaker then shows the right song (human test, 2026-12-29).

The two captures are from the first version of `avrcp`. It answered GetPlayStatus and unknown requests like the stock image.

Cover art is not possible with this patch: the player's commands carry only text, numbers and times ([details](avrcp-gaps.md#cover-art)).

## Changes in `avrcp-debug`

Everything in `avrcp`, and calls at five more places go through a logger: every outgoing AVRCP message (`0xbf04bf1c`),
the player reading and setting the volume (`0xbf012408`, `0xbf0124c0`), volume events to the player (`0xbf010572`), and
events of the Bluetooth controller (`0xbf062812`), of which it keeps connections, pairing steps and their error codes. The user's answer to a pairing code is logged too.
Incoming AVRCP messages, new tags, play states and the [browsing channel's](#player-list) steps, commands and answers are logged in the patch's own handlers. Buttons and commands of other companies are not logged.

The log keeps the last 96 entries in RAM, 1,544 bytes, allocated at the first connection, pairing step or AVRCP message. Volume and tag events before
that are not logged. A restart clears it. An entry holds a time, the message type and its first 8 parameter
bytes. It holds no song text, addresses, keys or codes. Repeated messages raise a counter. A GetElementAttributes request
with the identifier `MNDT` plus an entry number returns up to 15 entries.

**Confirmed** (spare unit, 2026-12-29): it installs with version code `0x70705`, logs a Bluetooth speaker session, and reports the name
`AGPTEK M3PL`. The log is read back from a laptop.

## Changes in `dump`

New code at `0xbf00dfe4`, the vendor-command pointer, the `tr_uartm` list entry and the key 7 entry,
nothing else. A GetElementAttributes request with the identifier `MNDL` plus a flash address returns 256
bytes, read with the flash driver call the image's own shell uses (`0xbf0711fe`). It has no write path.

The whole 2 MiB flash is readable, including the stored pairing keys. Do not publish a dump, and do not leave
the image installed.

**Confirmed** (spare unit, 2026-12-29): `dump` installs through the player's **BT Upgrade** menu, starts, plays
audio and reads its flash. Two full reads matched (SHA-256 `1ec4d58582cfb5fff1af0fd3dcba5b936721ca68ba1cbaacbe08b109d8dcf03a`).
Slot 1 equals the update file byte for byte, so a raw read returns the encrypted bytes. Slot 0, which held the
original firmware, is erased ([why](#backup-and-recovery-2026-12-25)).

## Offline checks

[`tests/test_module_avrcp.py`](../../tests/test_module_avrcp.py) runs the built images in a MIPS emulator.
UART packets go through the firmware's own command dispatcher (`0xbf011468`), and replies and notices
through its own packet and work-queue code. Only hardware, scheduler and allocator calls are replaced.

[`tests/test_module_update.py`](../../tests/test_module_update.py) runs the image's own updater, heap and
boot block (`mbrec.bin`) against a virtual flash chip:

- The planned flashes work from either starting slot, and the boot block then starts the new image.
- The new image erases the old slot at its first start.
- Refused, damaged and truncated files erase the unused slot. The running slot stays intact.
- After a power cut at any of over 100 sampled points per starting slot, the running slot is intact and the
  boot block starts a complete image.
- While that is the old image, flashing the same file again works. This was tried around every progress record.
- Once it is the new image, there is one point where its own first start destroys it
  ([below](#backup-and-recovery-2026-12-25)).
- When the heap runs out, the module panics.

Not covered, and only answerable on hardware: timing and interactions between threads, the boot ROM, the
M3PL's own module firmware, and how real receivers respond.

## Backup and recovery (2026-12-25)

This section covers what is possible through the player. Routes through the board, with the case open:
[module-recovery.md](module-recovery.md).

Static analysis of the A09/A16 image. Statements about the M3PL's own module are a
**Hypothesis** until its version is known.

- **Two firmware slots.** **Confirmed** (`param.bin` partition table): a 2 MiB flash with slots 0
  and 1, each holding boot, parameters, system and data partitions. NVRAM (settings) is shared.
- **Slot selection is weak.** **Confirmed** (`mbrec.bin`, `0xbfc38750`): the boot code picks the
  slot with the higher version code, slot 0 on a tie. It falls back to the other slot only when the
  chosen system image lacks the `ACTHHTCA` header. An image that starts and then crashes does not
  trigger a fallback.
- **An update writes the boot block near the end.** **Confirmed** (updater run in the emulator): it erases
  the whole unused slot before it checks the file, writes and verifies system and data, then writes the boot
  block, then the version block. While it writes slot 0, the boot block at flash address 0 is missing for
  over 99% of the steps. **Hypothesis:** the boot ROM then loads the boot block from slot 1. The spare
  unit starting after a full power-off with slot 0 erased would confirm it, as would a copy of
  the ROM ([module-recovery.md](module-recovery.md#debug-shell)).
- **The new image erases the old one.** **Confirmed** (`zephyr.bin`): `main()` calls `ota_upgrade_init`
  (`0xbf031048`) at startup (`0xbf00962c`, through `0xbf00a374`). When the progress record says that an update is
  complete, that call erases the unused slot and writes a new record. The spare's flash shows the result: slot 0
  is erased, and the last `OTA_BP` record (`0x1fb738`) is the one the emulator writes at that point, with no
  sign of a second upgrade. After the first start, there is no older image to fall back to.
- **An interrupted update continues with the same file.** **Confirmed** (same run): the module stores its
  progress in the settings area. It refuses a file with another version code once (-11), and accepts it on
  the second try.
- **One interruption point is dangerous.** **Confirmed** (same run, both starting slots): the version block is
  written, so the new image starts, but the progress record still says that the write is under way. The updater
  setup at that start then erases parts of the running image. With the new image in
  slot 0, both version blocks are lost and the boot block enters ADFU. With it in slot 1, the updater asks
  for an erase of `0xfffff000` bytes from `0x3000`, and the flash driver passes that to the boot ROM without a
  size check (`0xbf018ed4`). This is 1 of about 14,100 flash and settings writes in an update. Only an
  uninterrupted flash avoids it.
- **No read-back over the player's UART link.** **Confirmed:** no command handler returns flash contents. `0x2c` returns
  three config values; `0x36`, `0x42`, `0x43` and `0x44` only log.
- **The updater is part of the image it replaces.** **Confirmed** (`zephyr.bin`): UART `0x20` enter,
  `0x22` data, `0x21` exit, `0x23` reboot. `0x20` prepares and erases the unused slot and requires a
  matching board name and a higher version code. A patch that breaks the UART service also removes
  the way to replace it.
- **Recovery mode (ADFU) needs the module's own USB port.** **Confirmed:** no command on the player's
  UART link starts it. The ways in are listed in
  [module-recovery.md](module-recovery.md#recovery-mode-adfu). **Hypothesis:** the module's USB lines are
  not wired to the player's USB socket, so you cannot reach ADFU without opening the case; board
  inspection would confirm it.
- **The module reports its version on request.** **Confirmed:** command `0x06` sub-type `3` returns
  the full version code (`0xbf0116a2`); the request is `AA 00 02 06 03 F5`. The M3PL host already
  sends `0x06` with a sub-type argument (`btengine.ap` file offset `0x5800`), so a host-side patch
  could ask for sub-type `3` and display the result without writing to the module.

## Gates before any flash

All five are needed. With the case closed, `dump` can only go ahead as an exception to gates 2 and 3. The human
granted one for a single flash of `dump` on the spare unit (2026-12-29). It does not cover later flashes.

1. **Identify the M3PL's module firmware.** **Partly met:** the
   module names itself `ZS285AH_TARNS` (2026-12-25 capture), and the A09/A16 image was built from an
   Actions project named `zs285ah`. Its service records match that image
   ([bluetooth.md](bluetooth.md#avrcp-analysis)). Its version code was `0x10101`: the progress records of the
   spare's first flash store the version that was running (flash `0x1fb018`). The A09/A16 image has `0x70700`, so
   the original is another build.
2. **Back up the module, or hold its exact stock image.** **Not met.** The tools to read it through the
   board of a spare unit are built and pass their emulator tests
   ([module-recovery.md](module-recovery.md)). The `dump` image can read the flash, but not the original, because
   its first start erases it. The spare's original is gone.
3. **Prove a recovery path for the module.** **Not met.** Writing the original back through ADFU would
   prove one that does not depend on the installed image; that writer does not exist yet.
   `module_check.py --restore` can rebuild the original from a backup through the board. Flashing it proves the way back, but only for a module that still
   starts and accepts upgrades. The boot code's slot fallback does not catch an image that boots and then
   crashes.
4. **Show that a modified image is accepted.** **Met on the spare unit** (2026-12-29): `dump` runs. The updater and the boot block of the A09/A16
   image accept it in the emulator. That boot block carries an RSA-2048 public key (`mbrec.bin` `0x3c`-`0x23f`:
   the modulus and both of its Montgomery constants verify). **Hypothesis:** the boot ROM uses the key to check
   the boot block, which these images do not change. **Hypothesis:** the ROM accepts the A09/A16
   boot block too. The spare's slot 0 is erased, so Bluetooth working after a full power-off would confirm it.
5. **Human approval** for the specific image and command (hard rules 1 and 6).

**Risk:** a bad module image could leave Bluetooth permanently unusable. The main firmware is a
separate image with a verified backup, but that backup does not cover the module.

## Proposed order, on a spare unit only

First try to read the original firmware through the board, as in
[module-recovery.md](module-recovery.md#order-on-the-spare-unit). Step-by-step instructions for the
flashes: [module-flash.md](../module-flash.md).

**`dump` is the first flash.** It changes the least and can read the flash back. It does not preserve the original.

Each step needs the human's approval and stops the sequence if it fails. Each needs a higher
`--version-code` than the one before.

1. `dump`: check that audio, volume and pairing still work, read the flash, and check with
   [`tools/module_check.py`](../../tools/module_check.py) that `avrcp` fits. **Done** on the spare unit.
2. The original, rebuilt by `module_check.py --restore`: Bluetooth works as it did before `dump`. This proves the
   way back, for as long as the module starts and accepts upgrades. It needs a backup through the board, so the
   spare unit cannot do it.
3. `avrcp`: a receiver shows title, artist and album, and follows track changes. **Done** on the spare unit;
   all three appear in the speaker's app. The installed version: [STATUS.md](STATUS.md#next-needs-the-human).
4. `avrcp-debug`: logs what a receiver and the module exchange. **Done** on the spare unit.
