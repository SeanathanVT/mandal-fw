# AVRCP metadata field test

> **Result:** the stock M3PL showed no track metadata on a Bluetooth speaker, and its module does not offer the
> `TrackChanged` event. Whether it would answer GetElementAttributes (`0x20`) is still unknown.
>
> - **Test 1 (2026-12-19):** the Bluetooth speaker, an independently verified AVRCP 1.6 controller, displayed
>   nothing for properly tagged tracks.
> - **Test 2 (2026-12-25, Fedora 45):** audio streamed. The module (`ZS285AH_TARNS`) reported two
>   events, `PlaybackStatusChanged` (`0x01`) and `VolumeChanged` (`0x0d`). The host never sent
>   `0x20`. It also rejected the module's `SetAbsoluteVolume` commands, so this run does not show
>   volume sync working.
>
> Recorded in [STATUS.md](STATUS.md) and [bluetooth.md](bluetooth.md#avrcp-analysis).

Empirical test plan to answer the one question public reverse-engineering could not:
**does the M3PL's ATS2851 module actually serve AVRCP track metadata to a
connected receiver, and if not, is it capable of doing so?**

Stack facts this builds on are in [bluetooth.md](bluetooth.md). This document is a
procedure, not a finding — record the observed outcome back into
[STATUS.md](STATUS.md) when the test is run.

Date: 2026-12-19. Hardware available: a Linux box with a Bluetooth adapter, and a
metadata-display receiver (car stereo / speaker / TV).

---

## The question

The ATS2851 is an AVRCP 1.6.2 **TG/CT** chip (vendor spec), and the M3PL names itself a
Bluetooth **transmitter** — i.e. an A2DP **source**. In AVRCP terms the source that holds
the media is the **TG (Target)**, and a car stereo / speaker / TV is the **CT (Controller)**
that pulls metadata from it. So the desired behaviour is exactly what the silicon is built
for. The unknown is whether the *module firmware* (`BTUPG.HEX`, not in the package)
is configured to serve it. Only a real connection can tell us.

Two independent tests, cheapest first. Test 1 needs no tools; Test 2 needs the Linux box.

---

## Roles (why these tests are valid)

| Device | A2DP role | AVRCP role | What it does |
|--------|-----------|------------|--------------|
| M3PL | **Source** (transmits) | **TG** (Target) | Holds the music; would *expose* title/artist/album |
| Car stereo / speaker / TV | Sink (receives) | **CT** (Controller) | Would *query + display* the metadata |
| Linux + BlueZ | Sink (receives) | CT | Would *query* the metadata (shown by `btmon`) |

The metadata the M3PL would expose already exists on-device: the music player reads local
ID3 tags (TIT2/TPE1/TALB/TRCK). The test is purely whether the module passes them over AVRCP.

---

## Test 1 — behavioural (metadata-display receiver)

**Goal:** see with your own eyes whether track info appears on a real CT. ~5 minutes, no tools.

1. Prepare a track with **clean, correct tags** (see [ID3 hygiene](#id3-hygiene)). Put it on
   the M3PL as the first/only file so nothing is ambiguous.
2. Power the M3PL, open its Bluetooth menu, and put it in pairing/discoverable state.
3. On the receiver (car stereo / speaker / TV), pair and connect to the M3PL
   (its name is `ZS285AH_TARNS`, or `AGPTEK M3PL` with the [module patch](avrcp-module-patch.md)).
4. Play the tagged track on the M3PL. Let it run past the first few seconds.
5. Watch the receiver's display for **title / artist / album**.

**Record:** did metadata appear? (yes / no / partial). Screenshot or photo if possible.

- **Yes** → the module *does* serve metadata. The capability is already live; there is
  nothing to patch, and the original goal is met. Stop here and record it.
- **No / blank** → the module is not serving it (or the receiver never asked). Go to Test 2
  to find out which.

---

## Test 2 — protocol (Linux + `btmon`)

**Goal:** capture the actual AVRCP exchange and read the module's responses. This
distinguishes "module refuses" from "receiver never asked."

**Sanity check first (optional, 2 min):** connect a *phone* to the Linux box and confirm the
desktop shows now-playing info. If a phone works, BlueZ's AVRCP-CT path is healthy and the
M3PL should trigger the identical flow. If a phone shows nothing, fix BlueZ first (the M3PL
result would be meaningless).

**Capture:**

1. Start the monitor in one terminal:
   ```
   sudo btmon
   ```
   (or `sudo btmon -w ~/m3pl-bt.log` to save a pcap-able log for later decoding).
2. In a second terminal:
   ```
   bluetoothctl
     power on
     agent on
     default-agent
     scan on
   ```
3. When the M3PL appears (`ZS285AH_TARNS`, or `AGPTEK M3PL` with the module patch), note its MAC, then:
   ```
     pair <MAC>
     trust <MAC>
     connect <MAC>
   ```
4. Play the tagged track on the M3PL.
5. In the `btmon` output, filter for AVRCP:
   ```
   sudo btmon | grep -iE 'avrcp|AV/C|GetCapabilities|GetElement|RegisterNotification|ElementAttributes'
   ```

**What to look for** (AVRCP PDU IDs, from the AVRCP 1.6 spec):

| PDU | ID | Direction | Meaning |
|-----|----|-----------|---------|
| GetCapabilities | `0x10` | CT→TG | Does the module answer at all? |
| RegisterNotification | `0x31` | CT→TG | Does it register for track-change events? |
| GetElementAttributes | `0x20` | CT→TG | **The metadata query — the crux.** |
| GetElementAttributes response | `0x20` | TG→CT | Does it return Title/Artist/Album, or empty / "Not implemented"? |

Attribute IDs in the response: `0x01` Title, `0x02` Artist, `0x03` Album, `0x04` Track,
`0x06` Genre, `0x07` PlayingTime.

**Record:** whether `0x20` is answered, and with what. A paste of the relevant `btmon` lines
is the evidence.

**Caveat:** BlueZ must act as an A2DP *sink* for the M3PL to connect and for the AVRCP-CT path
to fire. If the M3PL will not pair/connect to the Linux box at all, that is itself a result
(record it) — it means the module only initiates/accepts certain sink types, and Test 1's
receiver is the more reliable CT.

---

## ID3 hygiene

A blank display is only meaningful if the tags are good. Verify the test file before trusting
a "no":

```
ffprobe -hide_banner "track.mp3"          # MP3: look for title/artist/album
metaflac "track.flac" | head              # FLAC: Vorbis comments
```

Requirements: title, artist, album all present, plain ASCII (avoid exotic encodings for the
first test), and the file is the first track so "now playing" is unambiguous. If your files
fail this, re-tag them first — a malformed tag is the most common false negative.

---

## Reading the results

| Observation | Meaning | Consequence for the project |
|-------------|---------|------------------------------|
| Test 1: metadata **appears** | Module serves AVRCP metadata | **Goal already met.** No patch needed. Record + stop. |
| Test 1 blank, but Test 2 shows `0x20` answered **with data** | Module serves it; the Test-1 receiver never asked/displayed | Receiver-side limitation. Try a different CT. |
| Test 1 blank, and Test 2 shows `0x20` **empty / "Not implemented" / unanswered** | Module is **not** configured to serve metadata | The capability exists in silicon but is disabled in `BTUPG.HEX`. Patching requires the module firmware (see below). |
| M3PL won't connect to Linux at all | Module restricts sink types | Test 1's receiver is the authoritative CT; rely on it. |

---

## If the answer is "module does not serve metadata"

That outcome means the module firmware does not implement the response. The routes are in
[bluetooth.md](bluetooth.md#feasibility-of-enabling-avrcp-metadata):

1. Patch the module firmware ([avrcp-module-patch.md](avrcp-module-patch.md)).
2. Ask AGPTEK/Actions for a metadata-enabled module or the host-protocol doc.
3. Accept the limitation.

This test does **not** decide which — it only establishes whether the question is worth
pursuing at all.

---

## After the test

Record the observed outcome (which test, yes/no, and the `btmon` paste if Test 2 ran) into
[STATUS.md](STATUS.md) under Confirmed/Open, so the feasibility verdict is grounded in a
measurement rather than the vendor spec.