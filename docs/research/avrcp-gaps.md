# Remaining AVRCP gaps

What the [module patch](avrcp-module-patch.md) and the [player patch](player-metadata.md) do not do yet, and whether they can.
This is a code reading. Four gaps found are built since: the play status after connecting while paused,
[shuffle and repeat](avrcp-module-patch.md#shuffle-and-repeat), the [battery status](avrcp-module-patch.md#battery-status),
and the [notices for the start and end of a song, the system status and the song list](avrcp-module-patch.md#notices-at-a-new-song).

Thirteen [faults in what is served](#faults-in-what-is-served) are fixed in the patches. Both images with the fixes run on the spare unit (2026-12-30).
More findings are [not fixed](#found-not-fixed), each with a reason to leave it.

Date: 2026-12-30. Module addresses (`0xbf…`) are for the A09/A16 `zephyr.bin`, player addresses for firmware 20250704.
Requirements are from AVRCP 1.6.3, Table 4.5 and chapters 8 and 9.

---

## Summary

| Gap | Specification | Possible | Work | Plan |
|---|---|---|---|---|
| Player list on a browsing channel | **Mandatory** | Yes | Large, module only | Build |
| Next and previous album | Optional | Probably | Medium, module and player | On request |
| Now-playing list, play item | Mandatory only with folder browsing | Partly | Large, module and player | Leave out |
| Folder browsing, search | Optional | Not shown | Very large | Leave out |
| Cover art | Optional | Not in practice | Very large | Leave out |

The module patch has 1,512 of its 6,532 bytes free, `avrcp-debug` has 344.

## Faults in what is served

Found by sending whole frames through the module's receive function (`0xbf04c098`) in the emulator, and by reading the `btmon` captures.
The thirteen in this table are fixed in the patches and pass the emulator tests. Both images with the fixes run on the spare unit (2026-12-30): pairing, reconnecting,
playback, tags, the player's volume buttons and the Bluetooth speaker's controls work, and so do the built-in speaker and the headphone jack.
The buttons and the slider continue from a volume set on the Bluetooth speaker.

**Confirmed** (spare unit, 2026-12-30, module version code `0x70713`, [`receiver_check.py`](../../tools/receiver_check.py) on a laptop): rewind, fast forward, mute and volume buttons are refused, a muted
receiver stays muted, the first song after a connection starts at 0, a song keeps its place over a reconnect, and a song that was paused before the first connection
after a restart is shown as paused. With version code `0x70715`, the player announces no phone, headset or
Bluetooth speaker service.

Two more, the [pairing code](#pairing-code) and the [lost volume presses](#lost-volume-presses), are on the spare unit too. Both work there with a laptop and with a car.

| Fault | Origin | Effect | Fix |
|---|---|---|---|
| The module announces itself as a VCR | Stock | A wrong icon, for example | [Portable audio player](avrcp-module-patch.md#device-type) |
| The Controller record declares category 1, not 2 | Stock | BlueZ refuses the player's volume | `0xbf0b05a0`: `0x0001` to `0x0002` |
| The Target record declares category 2 | Stock | Volume buttons are mandatory for it, and the player has none | `0xbf0b00a4`: `0x0002` to `0x0011` (category 1 and player settings); requests for the player's own volume are rejected |
| The module acts as a phone, a headset and a Bluetooth speaker | Stock | A car may list the player as a phone | [Not announced and not connected](#phone-headset-and-bluetooth-speaker-roles) |
| Every button is accepted | Stock | A receiver is told that rewind or mute worked | Not implemented, for all but the five that work |
| Commands of other companies are answered as AVRCP | Stock and patch | Wrong answer to a vendor's own command | Not implemented |
| The position is wrong at two moments | Patch | See [below](#wrong-position) | One line in each patch |
| A receiver that registers again, or reconnects, can get a notice twice or without asking | Patch | Needless requests | One place for each receiver, cleared when it disconnects |
| Nothing is sent during a pause | Patch | No song info for a receiver that connects then | [Paused songs](#paused-songs) |
| The receiver's volume jumps back from zero | Stock | Mute is undone once per connection | [Volume turned to zero](#volume-turned-to-zero) |
| The player's volume buttons ignore a change made on the receiver | Stock | The next press sends the receiver back to the old level | [Volume changed on the receiver](#volume-changed-on-the-receiver) |
| No answer to an unknown AV/C opcode | Stock | The receiver has to wait for its timeout | [Not implemented](#malformed-commands) |
| A parameter length beyond the end of the frame is accepted | Stock and patch | A damaged command is answered as a whole one | [Invalid parameter](#malformed-commands) |

### Volume category

The sender of SetAbsoluteVolume is a category 2 Controller. Table 4.5 excludes the command and its event without category 2.

**Confirmed:**

- The stock Controller record (`0x110e`, `0x110f`, table `0xbf0b053c`) has the features `0x0001`, in the emulator and in a capture.
- BlueZ 5.86 and 5.88 answer SetAbsoluteVolume with "invalid parameter" unless that record has category 2 (`avrcp_volume_supported` in
  `profiles/audio/avrcp.c`). The laptop refused all 22 volume commands in seven captures that way.
- The Bluetooth speaker used for testing accepts the volume without it.
- Android's current source has the same roles: a category 1 Target and a category 2 Controller. It does not list `VolumeChanged`, and rejects a registration for it
  and SetAbsoluteVolume, with the same errors as the patch (`system/profile/avrcp/device.cc`, `system/btif/avrcp/avrcp_service.cc`).
- No receiver sent SetAbsoluteVolume to the player in nine captures. The laptop registered for the player's `VolumeChanged` 15 times.

The specification (6.13.2) expects the device that plays the sound to receive the command. The player's own registration for the receiver's volume is unchanged:
in the emulator, a new level from the receiver still reaches the player.

**Confirmed** (human test, 2026-12-30, spare unit): with `0x0002`, as in the patch, BlueZ accepts the volume. One press on the player moved the laptop's level from 61 to 66. The Bluetooth speaker still accepts it.

### Buttons

The stock handler (`0xbf04bf98`) accepts every operation, also as a status request and for the vendor-unique group commands, whose reply it
cuts short. The player acts on play, stop, pause, next and previous only. Rewind, fast forward, volume and mute are dropped.
The patch refuses them. Android accepts every button in the same place, so a receiver that reacts badly to a refusal is possible. **Hypothesis:** none does. A car works with the patch, but its
log does not show whether it sends one of these buttons. A log of a receiver that sends one would confirm it.

**Confirmed** (code read): play and pause act as one toggle. `btengine.ap` turns play into pause while music plays (`0x1e8afa9e`), and pause into
play while it is paused (`0x1e8afaaa`). A receiver that sends pause to a paused player starts it. Stop is always sent as pause. This stays as in the stock
player: after a pause on the player, one press in a car starts the music (human test, 2026-12-30).

**Confirmed** (emulator, stock and patched engine): a second pause leaves the song paused, and a second play leaves it playing. Both only repeat the
stream command to the module (`0x17` suspend, `0x16` start). What the module does with a repeated one is not tested.

- **Pause always pauses** is possible with one instruction (`0x1e8afaaa`: `movs r4, #1` to `#2`). No other button changes.
- **Play must stay a toggle.** Koensayr's notes say that a car, a TV and a Bluetooth speaker send play for both actions
  ([INVESTIGATION.md](https://github.com/SeanathanVT/koensayr/blob/main/docs/INVESTIGATION.md), Trace 55). With a strict play, they could not pause.

### Wrong position

**At the first song after connecting**, both captures show 0, then 4 seconds, then 0 again within 85 ms. **Confirmed** (code read and emulator): a song that
starts from its beginning does not clear the engine's stored time (`0x200910`), and the patched player sends that time with the tags. The next check,
up to 250 ms later, corrects it. With 4.3 seconds stored, the emulator sends the same 4, then 0. Where the 4 seconds come from is unknown. The patch clears the time at such a start.

**After a reconnect**, one capture shows a paused song at 94 of 94 seconds. **Confirmed** (emulator): the module's clock runs on when the connection
ends during a song. A 94-second song at 8 seconds reads 94 of 94 ten minutes later, and paused. The patch stops the clock in the disconnect handler (`0xbf04bca0`).
With two receivers connected, the position of the other one stops too.
**Hypothesis:** this is what happened in the capture. A song that had played to its end would look the same, and so would the
[missing pause report](#paused-songs), which also leaves the clock running. The capture described in [STATUS.md](STATUS.md) would narrow it down.

### Paused songs

A fault of the player patch. **Confirmed** (code read and emulator): the engine's state byte (`0x20090c`) is 0 stopped, 1 paused, 2 playing, 3 seeking and
4 fast forward or rewind. The first builds took 4 for paused and did nothing in state 1. A receiver that connected during a pause got nothing from the player,
other changes waited, and fast forward was reported as a pause.

The patch fixes this. The sender runs in every state but stopped, and only state 1 counts as paused. The pause handler is the only code that sets it (`0x1a0b1a10`), so a song
has always been read by then.

A receiver can register for the play status before the player has sent the paused song. Its first answer is then "stopped", and the module sends the change to "paused"
when the player reports the pause (**Confirmed**, emulator).

**Confirmed** (spare unit, 2026-12-30): a song paused before the first connection after a restart is shown as paused, with its title and position.

### Volume turned to zero

A fault of the stock player. **Confirmed** (code read and emulator): the first time in a connection that the receiver reports volume 0, the player sends its
last level back (`0x10f316`). The rule is meant for a receiver that starts at 0, but the flag for it (`0x10e529`) is cleared only by a 0. A receiver that is
turned down to 0 later, or muted, gets its old volume back once. This needs a receiver that reports its volume.

The patch clears the flag at the first level, whatever it is. A receiver that starts at 0 still gets the player's level.

### Volume changed on the receiver

A fault of the stock player. **Confirmed** (human test with a Bluetooth speaker, `avrcp-debug` log, code read and emulator): after a change on the receiver, a press on the stock player sends
the player's old level plus or minus one. In the log, the Bluetooth speaker reports 53, and the next press sends 78.

The player holds two levels. The live one (`0x202fc3`) is what the engine, the module and a receiver's report use. The stored one (offset `0x11` of the settings that
`0x202f88` points to) is where the volume buttons and the volume slider start. Every control of the player changes both. A report changes the live one only.

The patch ([`volume.s`](../../patches/player_tags/volume.s)) starts the buttons and the slider from the live level, up to the user's volume limit, and stores it.
It is in `music.ap`, `mainmenu.AP`, `playlist.ap` and `setting.ap`. The other apps, such as the radio and the file browser, keep the stock code.

**Confirmed** (human test with a Bluetooth speaker, 2026-12-30): one press moves the Bluetooth speaker by one step from its own level, and the slider opens at that level.

- The player has one level for all outputs, and sends the stored one when a receiver connects or disconnects. A press or an opened slider stores the receiver's level,
  so the headphones and the built-in speaker then start there too. A change on the receiver alone is not stored.
- An open screen does not show a change on the receiver by itself. The slider shows it when it opens.

### Malformed commands

**Confirmed** (emulator): the stock module gives no answer to an unknown AV/C opcode, and AVRCP commands were answered even if their stated parameter length was
longer than the frame. The patch answers "not implemented" and "invalid parameter". Android rejects both. All receiver commands in the captures have the right length.

### Phone, headset and Bluetooth speaker roles

The stock module announces services that a music player does not have, and connects to a receiver as a phone. The patch stops both.
A "speaker" here is a Bluetooth speaker that plays another device's music, not the player's built-in one. The amplifier and headphone settings are in the main
firmware's `config.txt` (`SETTING_AP_ID_PA_OUTPUT_MODE`, `MFP_EARPHONE_DETECT_PIN`), which this patch does not touch. **Confirmed** (spare unit, 2026-12-30): the built-in
speaker and the headphone jack work as before.

**Confirmed** (service records of the spare unit; the emulator returns the first six):

| Service | Registered at | In the patch |
|---|---|---|
| A2DP Source, AVRCP Target, AVRCP Controller | `0xbf06f5e2`, `0xbf06f5ee`, `0xbf06f5e8` | Kept |
| A2DP Sink (a Bluetooth speaker) | `0xbf06f5dc` | Removed |
| Hands-Free (a headset, `0x111E`) | `0xbf06f5f4` | Removed |
| Hands-Free Gateway (a phone, `0x111F`) | `0xbf06f5fa` | Removed |
| HID (a remote control) | `0xbf04d6d0` | Kept, purpose unknown. No capture shows a HID connection |

**Confirmed** (captures of the stock connection code): the player opens the phone connection itself. In all seven captures of a full connection it searches the
laptop for Hands-Free and connects to that channel. The laptop never starts the hands-free exchange, so the player closes the channel after 6 to 8 seconds and tries once more.

**Confirmed** (code read):

- The connect timer (`0xbf0379e8`) connects every wanted profile that is missing. The wanted flag for hands-free comes from a connect request (`0xbf0377d6`) or
  from the stored reconnect data (`0xbf038ad0`). The patch loads 0 in both places, so a pairing made with the stock image needs no reset.
- The stock module clears the same flag itself (`0xbf037956`) when a hands-free connection fails (`0xbf03d594`).
- Asked for its phone number, the phone role answers `1234567` (`0xbf0ad6cc`).

**Confirmed** (emulator): on a connect request, the stock module connects audio, AVRCP and then hands-free. The patched one connects audio and AVRCP, and
ends in the same finished state.

**Receiver mode.** The module can also change from transmitter to receiver, where it plays a phone's music as a Bluetooth speaker, and it stores that choice (`TR_SYS_MODE`). Without
the removed records that mode is useless. **Confirmed** (code read): the change comes from a short press of key 42 on the module's own key input
(`0xbf09acf8`, a reading of 44 to 85), the input that also has [key 7](avrcp-module-patch.md#changes-in-avrcp). The patch disables the press. `btengine.ap` has no
builder for the commands that select an input or send a key (`0x2e`, `0x2f`), so the player cannot ask for the mode.

**Confirmed** (spare unit, 2026-12-30): pairing, reconnecting and playback work without the phone role. After a new pairing, a car lists the player for music only (human test, version code `0x70715`). A receiver that was paired before may
keep the old list of services until it is paired again. A car does not need the role to show metadata: a [Koensayr](../koensayr-notes.md) Y1 announces no
hands-free service and works with cars.

### Pairing code

The test car does not pair with the stock image or with the patched one before version code `0x70712` (human test, 2026-12-30). The player lists the car and reports a failed pairing after 2 to 3 seconds. The car stays
in its pairing screen and shows nothing. When other devices pair with it, it shows a six-digit code to compare.

**Confirmed** (six pairings in the `btmon` captures, and code read): the stock player announces that it has no display and no input (IO capability 3) and does not ask for protection
against interception (requirement 4). Both follow from the missing callbacks for the code (`0xbf0667b4`, pointer at `0xbfc28f08`). The module can compare codes, but its command "pin code"
to the player only prints a line, and `btengine.ap` has no known message for it.

**Confirmed** (human test, 2026-12-30): with an `avrcp-debug` image (version code `0x70712`) that announces a display and a yes/no input and accepts every code, the car pairs and its AVRCP functions
work. A laptop then asks to compare a code too. Without a code comparison, the car refuses.

**The patch** ([`bt.s`](../../patches/player_tags/bt.s), [`btengine.s`](../../patches/player_tags/btengine.s) and `avrcp`) needs both images. When the player starts a connection:

1. `bt.ap` sends message `0x331a` with the value 2, and `btengine.ap` passes it on as UART command `0x31` with the sub-ID `0x10`.
2. For 15 seconds, the module then has callbacks at `0xbfc28f08`. The original code sees them and announces a display and a yes/no input.
3. The module sends the code as UART command `0x27`, which the stock player ignores. `btengine.ap` stores it in the unused word `0x10e54c`.
4. The connect loop of `bt.ap` (`0x180a1120`) opens the player's yes/no box (`0x18d61a3c`) with the text `Bluetooth: 123456`. The answer goes back like the first message, as 1 or 0.
5. After a yes, the player waits up to 22 seconds for the receiver.

- The box closes by itself after 4 seconds without a press. The patch opens it up to five times, then answers no. The back button is a no too.
- A receiver that can only display, or do neither, pairs without a question, as in stock. One with only a keyboard gets its code from the same box, and the answer has no effect.
- **At any other time the module pairs as in stock**, without a check. This covers a receiver that starts the pairing, and a player without the patch.

**A longer wait.** **Confirmed** (code read): after its own yes, the stock module waits 5 seconds for the other side's (`0xbf079a1a`, 16,000 clock ticks of
312.5 microseconds, for LMP opcode 65, `DHkey_Check`), then drops the connection with reason `0x22`. The patch waits 21 seconds.

**It does not help with a laptop.** **Confirmed** (`btmon` capture, 2026-12-30): with the patch, a yes on the player and no answer on the laptop still ends with reason `0x22`, 6.1 seconds after the code
appeared. Three connections with older images ended after 5.6 to 7.2 seconds. **Hypothesis:** the laptop's own Bluetooth controller gives up. All four cases are from the same laptop. A slow yes there
to a phone that has already said yes would confirm it.

**Confirmed** (emulator): each step above, with the original code of both chips around it. **Confirmed** (spare unit, 2026-12-30, module version code `0x70713`):

- The player shows the code of a laptop, and yes on both sides pairs them.
- A late yes on the player still pairs: 9.6 seconds after the code appeared, and 8.1 after the laptop's yes (`btmon` capture).
- A no on the player ends the attempt, and the player keeps working.
- A Bluetooth speaker pairs without a question.

**Confirmed** (human test, 2026-12-30, version code `0x70715`): the player and a car show the same code, and yes on both sides pairs them. The car reconnects after it is turned off and on.

**Confirmed** (human test, 2026-12-30, version code `0x70716`): without an answer on the player, the box closes and the player keeps working.

Not tested: a pairing that the other side starts.

**Confirmed** (human test and `avrcp-debug` log, 2026-12-30): a Bluetooth speaker, which announces no display and no input, still pairs with version code `0x70712`.

### Lost volume presses

A fault of the stock module. **Confirmed** (`avrcp-debug` log with a car and code read): the module converts a volume to a coarser scale (`0xbf05a80c`) and sends nothing if the new
level falls on the step of the old one (`0xbf0550f8`). The test car rounds each level to its own scale and reports that: 74 becomes 73. The player's next press asks for 70, which is on the
same step as 73, since both chips round down. Two of six presses in the log were lost this way.

The patch rounds to the nearest step in the module (`0xbf05a814`) and in the player (`0x1e8afbe0`), so 73 is on the step of 74 again. Both must round in the same way,
or a press in the other direction is lost. **Confirmed** (emulator): all 128 volumes give the same step on both sides, and each of the player's levels comes back unchanged.

**Confirmed** (spare unit, 2026-12-30): with a laptop that reports each level one lower, as the car does, all 12 of 12 presses are sent.

**Confirmed** (human test and `avrcp-debug` log, 2026-12-30, version code `0x70715`): with a car, three presses down and three up are all sent: 57, 53, 49, 53, 57, 61. The car still
rounds (57 becomes 55, 53 becomes 52), and the next press goes out.

**Hypothesis:** the module's scale has 31 steps, like the player's. That explains every press in both tests.

## Found, not fixed

### Volume on connecting

**Confirmed** (captures, `avrcp-debug` logs and code read): the player sends its own volume with SetAbsoluteVolume as soon as AVRCP connects. The status bar code of each app
does it when the connected flag changes (`0x18dc1d7c`). The player registers for the receiver's volume about a second later. A level other than 0 that the
receiver then reports becomes the [live level](#volume-changed-on-the-receiver).

**This is normal for a source.** Android does the same: it sends the level that it stored for the device, or half volume for a new one, and ignores the
level the receiver reports first (`AvrcpVolumeManager.switchVolumeDevice`, `Device::HandleVolumeChanged`). The difference is that Android stores a level per device.
The player has one level for headphones, speaker and Bluetooth.

A car that accepts the volume can jump to the player's level at each connection. BlueZ refused the command before the
[category fix](#volume-category), so the fix can make this visible on more receivers. No jump was noticed in a car (human test, 2026-12-30). Plan: leave it.

### Loose answers

**Confirmed** (emulator). No capture or log shows a receiver that sends any of these. "Android" is its current source.

| Command | Answer | Specification | Android | Plan |
|---|---|---|---|---|
| Position notice with interval 0 | Accepted | The interval is greater than 0 | Accepts it | Leave: a refusal could cost a car its progress bar |
| Song attributes for an identifier other than 0 | The current song | Other values are reserved | Accepts it | Leave |
| Wrong command type | Answered as usual | Not implemented | Accepts it | Leave |
| Command marked as a fragment | Answered as a whole one | Commands are not fragmented | Rejects it | Leave: harmless |
| Subunit other than the panel | Answered as usual | Not implemented | Not checked | Leave |
| UNIT INFO | Company `0x0003e0`, the Bluetooth ID of Actions | An IEEE company ID | Its own ID | Leave: there is no ID for this player |
| Frame for another profile | Right error, label of an earlier frame | The label of the command | Not checked | Leave |
| AVCTP fragment bits | Ignored | Matters only for commands over 672 bytes | Not checked | Leave |

## Player list on a browsing channel

The only mandatory feature still missing. It needs a second L2CAP channel in Enhanced Retransmission Mode (9.3.4).

**Confirmed** (code read, and captures of the spare unit): the module cannot do this today.

- It answers the feature request with 0 (`0xbf044ee4`). In two `btmon` captures (2026-12-29) the reply reads `Enhanced Retransmission Mode: 0`.
- Its configuration handler reads the MTU option and ignores the retransmission option, yet answers "success" (`0xbf04520c`-`0xbf045364`).
- Data goes straight to the channel's handler, without sequence numbers or checksums (`0xbf0459de`-`0xbf045a14`).

**Confirmed** (code read): nothing prevents adding it.

- Services register at run time for any PSM (`0xbf0455d8`). AVRCP does so at one call (`0xbf04c864`), which can register PSM `0x1b` as well.
- Each channel has its own table of handlers, so the browsing channel stays apart from the control channel.
- The Target's service record is a [table in the patch](avrcp-module-patch.md#service-record), which can take the required
  Additional Protocol Descriptor List.
- Timers and spare memory are already in use by the patch.

Work: the feature reply, channel configuration, one frame in flight with checksum, acknowledgement and resend, then GetFolderItems for the
player list, GetTotalNumberOfItems and General Reject. A compiled draft of all this has 2,296 bytes. That is 784 bytes too many for
`avrcp` and 1,952 for `avrcp-debug`. The draft has not run, and fixes usually add code, so the
finished code probably needs more room (**Hypothesis**). The draft carries its own copy of the service record, which the patch already has.

Risk: once the module announces the mode, a receiver may ask for it on another channel, where the stock code would accept and then fail. The
patch must refuse it there. This touches the code that sets up every Bluetooth connection, so it belongs in its own image and its own flash.

## Next and previous album

**Confirmed** (code read): the engine knows the song's place in the current list and the list's length (`0x2009ce`, `0x2009cc`), and can open a song by
number (`0x1d031e34`). It has no "next album" command. The module accepts the vendor-unique key, but passes on only its number, not the group command
behind it (`0xbf04bf98`). No request for it by a receiver is described in Koensayr's documents.

Work: read the group command in the module, and step through the list in the player until the album changes.
**Hypothesis:** stepping is quick enough. Each step reads the library, so it can only run between songs.

## Now-playing list, folder browsing and search

These need the player list's channel first. The list length and "play item N" could come from the engine, as above. The names are the problem:

- They are in `MUSIC.LIB`, up to 4,000 records of 256 bytes. The engine opens that file only to change songs (`0x1d051f62`), because it shares its
  file access with the decoder. **Hypothesis:** a second, independent access works while a song plays. The player's own list screens suggest it, but they are separate apps.
- Every page of a list becomes a request to the player, an answer over the UART in several packets, and a wait in the module. No such request and answer exists.
- The code does not fit beside the player list, so more of the module's own code would have to be shown unused and replaced.

## Cover art

It needs all of the following, and none exists:

- An image server (OBEX, Basic Imaging) in the module. The image has OBEX code for its phone book and message clients only. It also needs
  Enhanced Retransmission Mode.
- A 200 x 200 JPEG thumbnail (5.14.2.2.1). Pictures in songs have any size. The tag readers know the picture tags, but no JPEG encoder was found in the player's files, so
  it cannot make the thumbnail.
- The picture during playback, from the file the decoder is using.
- A faster link. At 115,200 baud, 100 KB take at least 9 seconds and 1 MB 90, on the link that also carries volume and keys. The module's heap has
  14 KiB, so it cannot hold a picture.

## Order

Next is the player list, alone, with the previous module image ready as the way back.

After the player list, every mandatory item for a category 1 Target is served. In the logs so far, the Bluetooth speaker does not ask for it. A laptop with BlueZ can test it.
