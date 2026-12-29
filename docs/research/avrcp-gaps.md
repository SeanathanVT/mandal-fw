# Remaining AVRCP gaps

What the [module patch](avrcp-module-patch.md) and the [player patch](player-metadata.md) do not do yet, and whether they can.
This is a code reading. The first two gaps found, the play status after connecting while paused and
[shuffle and repeat](avrcp-module-patch.md#shuffle-and-repeat), are built since.

Date: 2026-12-29. Module addresses (`0xbf…`) are for the A09/A16 `zephyr.bin`, player addresses for firmware 20250704.
Requirements are from AVRCP 1.6.3, Table 4.5 and chapters 8 and 9.

---

## Summary

| Gap | Specification | Possible | Work | Plan |
|---|---|---|---|---|
| Player list on a browsing channel | **Mandatory** | Yes | Large, module only | Build |
| Track reached start or end, system status | Optional | Yes | Small, module only | On request |
| Battery status | Optional | Yes | Small, module and player | On request |
| Next and previous album | Optional | Probably | Medium, module and player | On request |
| Now-playing list, play item | Mandatory only with folder browsing | Partly | Large, module and player | Leave out |
| Folder browsing, search | Optional | Not shown | Very large | Leave out |
| Cover art | Optional | Not in practice | Very large | Leave out |

The module patch has 2,828 of its 6,532 bytes free, `trace` has 1,884.

## Player list on a browsing channel

The only mandatory feature still missing. It needs a second L2CAP channel in Enhanced Retransmission Mode (9.3.4).

**Confirmed** (code read, and captures of the spare unit): the module cannot do this today.

- It answers the feature request with 0 (`0xbf044ee4`). In two `btmon` captures (2026-12-29) the reply reads `Enhanced Retransmission Mode: 0`.
- Its configuration handler reads the MTU option and ignores the retransmission option, yet answers "success" (`0xbf04520c`-`0xbf045364`).
- Data goes straight to the channel's handler, without sequence numbers or checksums (`0xbf0459de`-`0xbf045a14`).

**Confirmed** (code read): nothing prevents adding it.

- Services register at run time for any PSM (`0xbf0455d8`). AVRCP does so at one call (`0xbf04c864`), which can register PSM `0x1b` as well.
- Each channel has its own table of handlers, so the browsing channel stays apart from the control channel.
- The Target's service record is a table of five attributes, reached through a pointer and a count (`0xbf0c4aa4`). A longer copy in the
  patch can add the required Additional Protocol Descriptor List.
- Timers and spare memory are already in use by the patch.

Work: the feature reply, channel configuration, one frame in flight with checksum, acknowledgement and resend, then GetFolderItems for the
player list, GetTotalNumberOfItems and General Reject. A compiled draft of all this has 2,296 bytes. It fits `meta`, with 532 bytes to spare, but not
`trace`, which is 412 bytes short. **Hypothesis:** the finished code still fits. The draft has not run, and fixes usually add code.

Risk: once the module announces the mode, a receiver may ask for it on another channel, where the stock code would accept and then fail. The
patch must refuse it there. This touches the code that sets up every Bluetooth connection, so it belongs in its own image and its own flash.

## Smaller events

- **Track reached end, track reached start** (`0x03`, `0x04`): the module knows position and length, so it can tell a finished song from a skipped one.
- **System status** (`0x07`): one fixed answer, "powered on".
- **Battery** (`0x06`): the player has to send its level. It keeps [the level and the charger state](player-metadata.md#battery-level) in shared
  memory. The byte that carries shuffle and repeat has three bits free, enough for AVRCP's five values.

A Sonos registers for none of the optional events it is offered today ([evidence](avrcp-module-patch.md#changes-in-meta)).

## Next and previous album

**Confirmed** (code read): the engine knows the song's place in the current list and the list's length (`0x2009ce`, `0x2009cc`), and can open a song by
number (`0x1d031e34`). It has no "next album" command. The module accepts the vendor-unique key, but passes on only its number, not the group command
behind it (`0xbf04bf98`).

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

After that, every mandatory item for a category 1 Target is served. In the logs so far, a Sonos does not ask for it. A laptop with BlueZ can test it.
