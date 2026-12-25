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

## Backup and recovery (2026-12-25)

Static analysis of the A09/A16 image. Every statement about the M3PL's own module is a
**Hypothesis** until its version is known.

- **Two firmware slots.** **Confirmed** (`param.bin` partition table): a 2 MiB flash with slots 0
  and 1, each holding boot, parameters, system and data partitions. NVRAM (settings) is shared.
- **Slot selection is weak.** **Confirmed** (`mbrec.bin`, `0xbfc38750`): the boot code picks the
  slot with the higher version code, slot 0 on a tie. It falls back to the other slot only when the
  chosen system image lacks the `ACTHHTCA` header. An image that starts and then crashes does not
  trigger a fallback.
- **No read-back.** **Confirmed:** no UART command handler returns flash contents. `0x2c` returns
  three config values; `0x36`, `0x42`, `0x43` and `0x44` only log.
- **The updater is part of the image it replaces.** **Confirmed** (`zephyr.bin`): UART `0x20` enter,
  `0x22` data, `0x21` exit, `0x23` reboot. `0x20` prepares and erases the unused slot and requires a
  matching board name and a higher version code. A patch that breaks the UART service also removes
  the way to replace it.
- **Recovery mode (ADFU) needs the module's own USB port.** **Confirmed** (triggers found): GPIO 5
  low at power-on (`mbrec.bin` `0xbfc387a2`), both parameter blocks invalid (`0xbfc3882e`), or reboot
  type `0x1000`, which only `switch_to_adfu_work_handler` (`0xbf05ff44`, in the USB mass-storage
  code) sets. No UART command sets it. **Hypothesis:** the module's USB lines are not wired to the
  player's USB socket, so ADFU is unreachable without opening the case; board inspection would
  confirm it.
- **The module reports its version on request.** **Confirmed:** command `0x06` sub-type `3` returns
  the full version code (`0xbf0116a2`); the request is `AA 00 02 06 03 F5`. The M3PL host already
  sends `0x06` with a sub-type argument (`btengine.ap` file offset `0x5800`), so a host-side patch
  could ask for sub-type `3` and display the result without writing to the module.

## Gates before any flash

All five are needed. None is met.

1. **Identify the M3PL's module firmware.** **Partly done** (2026-12-25 `btmon` capture): the
   module is `ZS285AH_TARNS` / `f4:4e:fd:42:09:9c`, and its live AVRCP Target matches the A09/A16
   image (no `TrackChanged`, no `GetElementAttributes`). The exact build number is still unread;
   the `0x06` sub-type `3` reply or a fresh SDP query (unbonded) would give it. Read-only.
2. **Back up the module, or hold its exact stock image.** **No path found.** No UART read-back
   exists, and ADFU (the only other route) needs the module's USB port, probably not reachable
   without opening the case. Hard rule 2 blocks flashing without a backup.
3. **Prove a recovery path for the module.** **Same wall.** The boot code has an ADFU mode, but no
   way to reach it through the player was found, and its slot fallback does not catch an image that
   boots and then crashes.
4. **Show that a modified image is accepted.** No signature check was found in this build's strings.
   That does not prove that the M3PL's module has none. The updater also requires a higher version
   code and a matching board name, so even a stock re-flash needs a repackaged image.
5. **Human approval** for the specific image and command (hard rules 1 and 6).

**Risk:** a bad module image could leave Bluetooth permanently unusable. The main firmware is a
separate image with a verified backup, but that backup does not cover the module.

## Recommended research order

1. ~~Capture `btmon` during a connection to a Linux machine.~~ **Done 2026-12-25**
   (`work/m3pl-avrcp-002.btsnoop`): the module serves no `TrackChanged` and no
   `GetElementAttributes`; absolute-volume sync only. Gate 1 is partly covered (identity known,
   build number still unread).
2. Resolve the offline questions above.
3. ~~Look for a module read-back or recovery path (gates 2 and 3).~~ Done 2026-12-25: none found
   through the player ([Backup and recovery](#backup-and-recovery-2026-12-25)). Only board access
   (the module's USB port) would give one. Without it, treat the patch as offline study only.
4. Build the patch and run the offline checks.
