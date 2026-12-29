# First patch — candidate vetting (Phase 5 prep)

Status: **vetted, awaiting human flash** (2026-12-18). Recommendation below; the flash test is
the Phase 5 exit (with [recovery.md](../recovery.md) as the revert path).

## Constraint that shapes every candidate

The on-device updater writes **only the `FWIM` files** into the LFI (`FWIMAGE.FW`); other
keywords (`PLOG`, `WELD`, `BREC`, …) are not part of that image. **Confirmed** for the A02
(a02-os `build_lfi`, device-verified); the M3PL carries the same `fwupdate.AP` + `FWDec.al`
pair — same flow assumed, unproven until a flash. Consequences:

- `PLOG/welcome.bin` + `WELD/welcome.res` (boot animation) are **not patchable** via this path.
- The device name (`INF_DEVICE_NAME_32` = "Mutimedia Player") lives **only in DB tables**, not
  in any FWIM file (full-tree scan: 0 hits, ASCII and UTF-16) — **not patchable** via this path.

## Candidates, ranked by evidence

| # | Candidate | Where | Reference found | Verdict |
|---|---|---|---|---|
| 1 | `FWIM/alarm1.mp3` (7,224 B, ID3v2.3 MP3) | FWIM | `alarm.ap` @17068 loads it **by name** — **confirmed in binary** 2026-12-19: string `alarm1.mp3` at `alarm.ap` file offset 0x42ac = 17068 ([module-re.md](module-re.md)) | **Recommended** — audible + visible, data-only, name stays |
| 2 | `FWIM/legal.txt` (71 B ASCII) | FWIM | none in tree | Weak — display path unproven |
| 3 | `FWIM/m_type.txt` (139 B format list) | FWIM | none in tree | Weak |
| 4 | `FWIM/setting.ini` (`[LANG] CHI=19`) | FWIM | none in tree | Weak — first-boot language semantics unknown |
| 5 | `.ap` code (any app) | FWIM | — | Not first-patch material: needs disassembly (REA) |

## The recommended change

Replace the **bytes** of `alarm1.mp3` with a different MP3; keep the filename (the alarm app
resolves it by name). Stock file is ID3v2.3 with a TIT2 tag; the player's own support list
(`m_type.txt`) says MP3 32–48 kHz, 5–192 kbps — stay inside that range for the replacement.

Why it is low-risk: media file, decoded by the same player that ships it; no fixed-size or
offset constraint in the LFI (per-file length is a u32, data zero-padded to 512 B, checksums
recomputed at build); revert = re-run without `--replace`.

Residual risk: if `alarm.ap` rejects the replacement's format, the alarm may stay silent until
reflash — the rest of the firmware is untouched. **Hypothesis** that any in-range MP3 plays;
would confirm: the flash test.

## Rebuild + flash procedure

1. `python3 tools/repack.py '<stock.fw>' work/patched --from-device <lfi_full.bin> --replace alarm1.mp3=/path/to/new.mp3`,
   with the backup of the unit to flash ([why](firmware-map.md#touch-controller-firmware))
   — prints replaced names, verifies the LFI and replays the updater checks, writes
   `UPGRADE.HEX` (exits nonzero on any failure).
   `UPGRADE.HEX` is of no use here, because its menu is hidden on the M3PL
   ([recovery.md](../recovery.md#2-on-device-self-update-upgradehex)); the USB writer takes the `FWIMAGE.FW` next to it.
2. Write it to the player. **Blocked:** [`tools/adfu_flash.py`](../../tools/adfu_flash.py) refuses changes outside the
   four player apps, and an image with a different size.
3. Set an alarm and listen for the new sound. Revert: repeat 1–2 without `--replace`.

## Verification already done (script, not device)

- Identity: `--replace alarm1.mp3=<stock copy>` → UPGRADE.HEX sha256
  `04767f8f83b7d06db4e96fbc21abea736cdfd649f6cd7c6e6cc71dc8573375e0` — byte-identical to the
  unpatched build (the hook introduces no drift).
- Delta: 1-byte change in the MP3 → all updater checks still pass, dir sum moves
  `0x6eaec5ff` → `0x6eaec6be`, UPGRADE.HEX sha256 `f1610249…` — checksums are recomputed, not
  cached.

## Open before the flash

- ~~The read-only ADFU dry-run backup (hard rule 2) is the current prerequisite~~ **Done
  2026-12-23:** the complete backup is verified (`work/2026-12-23T20-32-36/lfi_full.bin`,
  sha256 `7bd8be19…908`; [firmware-manifest.md](../firmware-manifest.md)). The prerequisite
  is satisfied for that unit. The [stock reflash test](../recovery.md#5-stock-reflash-test) comes first.
- Otherwise nothing agent-side. The human runs steps 1–3; outcome recorded in
  [recovery.md](../recovery.md) §6 and STATUS.md.