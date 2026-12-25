# AVRCP module patch: scope

Scope for a patch to the ATS2851 module firmware that serves track metadata over AVRCP. This is
offline work only. **Nothing here is approved for flashing**; see [Gates](#gates-before-any-flash).

Date: 2026-12-25. Target image: the A09/A16 `btupg.hex` (7.7.0_2211110908, sha256 `83518a9a…`),
decrypted as described in [bt-upgrade-format.md](bt-upgrade-format.md#partition-cipher). It is not
the M3PL's own image. Addresses are for its `zephyr.bin`, loaded at `0xbf000000`.

---

## Why the module

The stock host sends track info to the module, and the module image discards it. The evidence is in
[bluetooth.md](bluetooth.md#avrcp-analysis). No host change is needed.

## Changes

| # | Change | Where | State |
|---|---|---|---|
| 1 | Store the `0x31` fields (title, album, genre, artist, total time) | `0xbf012b34`, a log-only handler | Entry point **Confirmed**. A free RAM area of about 200 bytes is not yet located |
| 2 | Answer GetElementAttributes (`0x20`) from the stored fields | `0xbf04c2b4`, the Target branch | Entry point and response helpers **Confirmed** |
| 3 | Set the category 1 (player) bit in the Target SDP SupportedFeatures (`0x0002` to `0x0003`) | record at `0xbf0b0040` | Location **Confirmed**. **Hypothesis:** some Controllers need it before they ask for metadata |
| 4 | Support EVENT_TRACK_CHANGED (`0x02`) and notify when new `0x31` data arrives | RegisterNotification branch `0xbf04c422`, event bitmap at connection offset 128 | The bitmap's initial value is not found. Without this change a Controller may show stale data |

Response helpers in the image: `0xbf04bd60` (create vendor PDU), `0xbf04befc` (send),
`0xbf0702d8` (append big-endian u16), `0xbf0702ac` (append u8), `0xbf070250` (append bytes),
`0xbf070310` (append big-endian u32).

`0x32` (elapsed time) is out of scope. It would improve GetPlayStatus but is not metadata.

**Code space:** `zephyr.bin` ends in 28 zero bytes and its longest `0x00`/`0xff` run is 386 bytes, so
there is no obvious gap for new code. The candidate is the UART test shell at about
`0xbf00f000`-`0xbf00ffff`. **Hypothesis:** the shell is unused in a player. Its callers need checking
before it is overwritten.

## Building the image

1. Patch the decrypted `zephyr.bin` without changing its size.
2. Encrypt it with the published matrix and `K`.
3. Update its CRC32 in the file table and in `ota.xml`, then the `ota.xml` CRC32 in the file table,
   the data CRC32 (`0x018`) and the header CRC32 (`0x004`), in that order.

## Offline checks

- Decrypting and re-encrypting the four stock partitions gives identical bytes. **Confirmed.**
- After a patch, the decrypted images differ only at the intended addresses, and all CRC32s verify.
- The patched functions run in a MIPS16e emulator with the helpers stubbed. The `0x20` response bytes
  match the AVRCP format for: all attributes requested, a subset requested, empty fields, and fields
  at maximum length.

## Open questions, answerable offline

- The text encoding of the host's tag strings. AVRCP Controllers expect UTF-8 (character set `0x006a`).
- Whether the module's UART receiver accepts the 72-byte title packet.
- Where the event bitmap is initialised.
- Which RAM is free.

## Gates before any flash

All five are needed. None is met.

1. **Identify the M3PL's module firmware.** Read its SDP records and name/version from a Linux
   machine. This only reads from the player.
2. **Back up the module, or hold its exact stock image.** No read-back method is known. Hard rule 2
   blocks flashing without one.
3. **Prove a recovery path for the module.** `mbrec.bin` contains the string `jump_to_adfu`, which
   suggests the module has its own recovery mode. How to reach it on a closed M3PL is unknown.
4. **Show that a modified image is accepted.** No signature check was found in this build's strings.
   That does not prove that the M3PL's module has none.
5. **Human approval** for the specific image and command (hard rules 1 and 6).

**Risk:** a bad module image could leave Bluetooth permanently unusable. The main firmware is a
separate image with a verified backup, but that backup does not cover the module.

## Recommended research order

1. Capture `btmon` during a connection to a Linux machine, or sniff the Sonos link. It shows the SDP
   records, whether `0x20` is requested, and how the module replies. It covers gate 1.
2. Resolve the offline questions above.
3. Look for a module read-back or recovery path (gates 2 and 3). If none exists, stop here.
4. Build the patch and run the offline checks.
