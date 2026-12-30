# Remaining AVRCP gaps

What the [module patch](avrcp-module-patch.md) and the [player patch](player-metadata.md) do not do yet, and whether they can.
This is a code reading. Four gaps found are built since: the play status after connecting while paused,
[shuffle and repeat](avrcp-module-patch.md#shuffle-and-repeat), the [battery status](avrcp-module-patch.md#battery-status),
and the [notices for the start and end of a song, the system status and the song list](avrcp-module-patch.md#notices-at-a-new-song).

Six [faults in what is served](#faults-in-what-is-served) are fixed in the patches. The fixes have not run on a player yet.
Three more findings are [not fixed](#found-not-fixed). The main one: the player announces itself as a phone.

Date: 2026-12-29. Module addresses (`0xbf…`) are for the A09/A16 `zephyr.bin`, player addresses for firmware 20250704.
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

The module patch has 2,104 of its 6,532 bytes free, `trace` has 1,160.

## Faults in what is served

Found by sending whole frames through the module's receive function (`0xbf04c098`) in the emulator, and by reading the `btmon` captures.
The six in this table are fixed in the patches and pass the emulator tests. No fix has run on a player yet.

| Fault | Origin | Effect | Fix |
|---|---|---|---|
| The module announces itself as a VCR | Stock | A wrong icon, for example | [Portable audio player](avrcp-module-patch.md#device-type) |
| The Controller record declares category 1, not 2 | Stock | BlueZ refuses the player's volume | `0xbf0b05a0`: `0x0001` to `0x0002` |
| The Target record declares category 2 | Stock | Volume buttons are mandatory for it, and the player has none | `0xbf0b00a4`: `0x0002` to `0x0011` (category 1 and player settings); requests for the player's own volume are rejected |
| Every button is accepted | Stock | A receiver is told that rewind or mute worked | Not implemented, for all but the five that work |
| Commands of other companies are answered as AVRCP | Stock and patch | Wrong answer to a vendor's own command | Not implemented |
| The position is wrong at two moments | Patch | See [below](#wrong-position) | One line in each patch |

### Volume category

The sender of SetAbsoluteVolume is a category 2 Controller. Table 4.5 excludes the command and its event without category 2.

**Confirmed:**

- The stock Controller record (`0x110e`, `0x110f`, table `0xbf0b053c`) has the features `0x0001`, in the emulator and in a capture.
- BlueZ 5.86 and 5.88 answer SetAbsoluteVolume with "invalid parameter" unless that record has category 2 (`avrcp_volume_supported` in
  `profiles/audio/avrcp.c`). The laptop refused all 22 volume commands in seven captures that way.
- A Sonos accepts the volume without it.
- Android's current source has the same roles: a category 1 Target and a category 2 Controller. It does not list `VolumeChanged`, and rejects a registration for it
  and SetAbsoluteVolume, with the same errors as the patch (`system/profile/avrcp/device.cc`, `system/btif/avrcp/avrcp_service.cc`).
- No receiver sent SetAbsoluteVolume to the player in nine captures. The laptop registered for the player's `VolumeChanged` 15 times.

The specification (6.13.2) expects the device that plays the sound to receive the command. The player's own registration for the receiver's volume is unchanged:
in the emulator, a new level from the receiver still reaches the player.

**Hypothesis:** with `0x0002`, as in the patch, BlueZ accepts the volume. A capture of the changed image would confirm it, and must show that a Sonos still does.

### Buttons

The stock handler (`0xbf04bf98`) accepts every operation, also as a status request and for the vendor-unique group commands, whose reply it
cuts short. The player acts on play, stop, pause, next and previous only. Rewind, fast forward, volume and mute are dropped.
The patch refuses them. Android accepts every button in the same place, so a receiver that reacts badly to a refusal is possible. **Hypothesis:** none does. A test in a car would show it.

**Confirmed** (code read): play and pause act as one toggle. `btengine.ap` turns play into pause while music plays (`0x1e8afa9e`), and pause into
play while it does not (`0x1e8afaaa`). A receiver that sends pause to a paused player starts it. Stop is always sent as pause. This stays as in the stock
player until a test in a car. **Open:** what the player does with a second pause if the toggle is removed.

### Wrong position

**At the first song after connecting**, both captures show 0, then 4 seconds, then 0 again within 85 ms. **Confirmed** (code read and emulator): a song that
starts from its beginning does not clear the engine's stored time (`0x200910`), and the patched player sends that time with the tags. The next check,
up to 250 ms later, corrects it. With 4.3 seconds stored, the emulator sends the same 4, then 0. Where the 4 seconds come from is unknown. The patch clears the time at such a start.

**After a reconnect**, one capture shows a paused song at 94 of 94 seconds. **Confirmed** (emulator): the module's clock runs on when the connection
ends during a song. A 94-second song at 8 seconds reads 94 of 94 ten minutes later, and paused. The patch stops the clock in the disconnect handler (`0xbf04bca0`).
With two receivers connected, the position of the other one stops too.
**Hypothesis:** this is what happened in the capture. A song that had played to its end would look the same. The capture described in
[STATUS.md](STATUS.md) would tell them apart.

## Found, not fixed

### Phone, headset and speaker roles

The stock module announces services that a music player does not have, and connects to a receiver as a phone.

**Confirmed** (service records of the spare unit; the emulator returns the first six):

| Service | Registered at | True for this player |
|---|---|---|
| A2DP Source, AVRCP Target, AVRCP Controller | `0xbf06f5e2`, `0xbf06f5ee`, `0xbf06f5e8` | Yes |
| A2DP Sink (a speaker) | `0xbf06f5dc` | No |
| Hands-Free (a headset, `0x111E`) | `0xbf06f5f4` | No |
| Hands-Free Gateway (a phone, `0x111F`) | `0xbf06f5fa` | No |
| HID (a remote control) | `0xbf04d6d0` | Unknown: no capture shows a HID connection |

**Confirmed** (captures): the player also opens the phone connection itself. In all seven captures of a full connection it searches the laptop for Hands-Free and connects
to that channel. The laptop never starts the hands-free exchange, so the player closes the channel after 6 to 8 seconds and tries once more.

**Confirmed** (code read):

- The auto-connect code (`0xbf037eae`) connects every wanted profile that is missing: hands-free, audio, AVRCP, HID. In transmitter mode the first is the
  phone role (`0xbf03d6bc`).
- The wanted bit for hands-free is `0x40` of byte 30 in the connection entry. Two places set it: a connect request (`0xbf0377ee`) and the stored
  reconnect data (`0xbf038ade`).
- Asked for its phone number, the phone role answers `1234567` (`0xbf0ad6cc`).

**Hypothesis:** a car lists the player as a phone, and may take the phone slot or show a phone without signal. A test in a car would show it.
A car does not need this role to show metadata: a [Koensayr](../koensayr-notes.md) Y1 announces no hands-free service and works with cars.

**Possible fix:** load 0 in place of the bit at `0xbf0377d6` and `0xbf038ad0`, and remove the calls at `0xbf06f5dc`, `0xbf06f5f4` and `0xbf06f5fa`.
All are changes in place, so they use none of the patch's free space. **Confirmed** (emulator prototype): audio and AVRCP are still wanted on both paths, and of the first six services
only the three true ones remain. **Open:** pairing, reconnecting and playback on a player, and the purpose of the HID record.

### Volume on connecting

**Confirmed** (captures and `trace` logs): the player sends its own volume with SetAbsoluteVolume as soon as AVRCP connects. It registers for the
receiver's volume about a second later. The first level the receiver then reports does reach the player, but by then the receiver has been told the player's level.

**Hypothesis:** a car that accepts the volume jumps to the player's level at each connection. BlueZ refused the command before the
[category fix](#volume-category), so the fix can make this visible on more receivers. The laptop test of the new images would show it.

### Loose answers

**Confirmed** (emulator). No capture or log shows a receiver that sends any of these.

| Command | Answer | Specification |
|---|---|---|
| Unknown AV/C opcode | None | Not implemented |
| Position notice with interval 0 | Accepted | The interval is greater than 0 |
| Song attributes for an identifier other than 0 | The current song | Other values are reserved |
| Parameter length longer than the frame | Answered | Invalid |
| Command marked as a fragment | Answered as a whole one | Commands are not fragmented |
| Wrong command type, or a subunit other than the panel | Answered as usual | Not implemented |
| UNIT INFO | Company `0x0003e0`, the Bluetooth ID of Actions | An IEEE company ID |
| Frame for another profile | Right error, label of an earlier frame | The label of the command |
| AVCTP fragment bits | Ignored | Matters only for commands over 672 bytes |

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
player list, GetTotalNumberOfItems and General Reject. A compiled draft of all this has 2,296 bytes. That is 192 bytes too many for
`meta` and 1,136 for `trace`. The draft has not run, and fixes usually add code, so the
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

First, the images with the [fixed faults](#faults-in-what-is-served) have to run on the spare unit. If the [phone role](#phone-headset-and-speaker-roles)
is removed too, that belongs in the same module flash.

After the player list, every mandatory item for a category 1 Target is served. In the logs so far, a Sonos does not ask for it. A laptop with BlueZ can test it.
