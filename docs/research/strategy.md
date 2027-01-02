# Strategy — Phase 2 branch decision

Status: **approved** 2026-12-18; Phase 3 executed the same day — results in
[INVESTIGATION.md](../INVESTIGATION.md) §8. Branch chosen per the CLAUDE.md
Phase 2 decision tree; every claim tagged **Confirmed** (evidence) or **Hypothesis**
(what would confirm it). Predecessor: [INVESTIGATION.md](../INVESTIGATION.md).

> **The plan as approved, not the current procedure.** Do not flash the stock package with the vendor tool, as Phase 4 below
> suggests: [recovery.md](../recovery.md) explains why and has the tested way. The first patch is the
> [player patch](player-metadata.md#the-patch), not one of the Phase 5 candidates.

## Branch: RTOS blob

**Confirmed.** The firmware is an Actions Semiconductor USDK130 blob environment on a
`us215a` platform, ARM Thumb-2 (Cortex-M class) CPU:

- No kernel banner, init, or filesystem in any of the 174 extracted files; the body is a
  SQLite database of `.ap`/`.drv`/`.sty` modules ([platform.md](platform.md)).
- `FW_TYPE` = `US215A`, `SDK_TYPE` = `USDK130`, SDK build `20121228_SVN9494`.
- ARM Thumb-2 instruction patterns in `ADFUS.BIN`, `PLOG/welcome.bin`, `HWSC/nandhwsc.bin`.

The Android/Koensayr branch and the embedded-Linux branch do not apply; no GPL source
request is needed for the container scheme (GPL Rockbox tooling already documents it).

## What Phase 1 + cross-device research already established

The update container is fully understood without touching the device:

- **Container:** Actions FWU v3 — ECIES session-key envelope (233-bit binary curve) +
  RC4 body. Key derivation is from data inside the file: the "encryption" is obfuscation,
  **not a trust boundary**. Decryptor: [`tools/fwu.py`](../../tools/fwu.py), verified
  against the AGPTEK A02 stock firmware and the a02-os hash pins. **Confirmed.**
- **Body:** SQLite firmware database; `FileTable` holds 174 files (141 `FWIM` modules,
  `ADFUS` loader, per-NAND tables). **Confirmed.**
- **On-device updater** (its menu is [hidden on the M3PL](../recovery.md#2-on-device-self-update-upgradehex)): `FWIM/fwupdate.AP` (76,800 B) and `FWIM/FWDec.al` are present in
  the M3PL — the same pair a02-os reversed on the A02: Tools → Firmware upgrade →
  `tools.ap` finds `UPGRADE.HEX` in the internal-disk root → `fwupdate.AP` decrypts it via
  `FWDec.al`, extracts `FWIMAGE.FW` (the LFI) + `FLASH_ID.BIN`, checks the NAND ID, writes
  the LFI to the firmware area, then reads it back and checks the header checksum and every
  per-file checksum. **Confirmed for the A02** (a02-os reversal, 2026-09-28);
  **Hypothesis for the M3PL** — would confirm: Ghidra/REA disassembly of `fwupdate.AP`
  (identical tool version + identical module pair makes divergence unlikely).
- **Integrity scheme:** checksums only (sum16 header, sum32 per-file); **no signature found
  anywhere**. **Confirmed for the A02** updater flow; **Hypothesis for the M3PL** (same
  confirmation path as above). This means a patched image is accepted iff its checksums are
  self-consistent — no vendor key or signing step needed.
- **Formats:** LFI (0x2000 header, 240-entry directory from sector 16, zero-padded 512 B
  files), AFI archive (0x20 header + 126 entries), UPGRADE.HEX wrapping (official sector 0 +
  blocks A/B reused, ATJ2127 per-sector cipher, `rounds = max(1, 16 − size>>25)`) — all
  specified in a02-os `a02fw.py`, kept at `work/ref/a02fw.py` (git-ignored). **Confirmed**
  as reference implementations.
- **Per-NAND files that must survive any repack:** `brecf644..649.bin` (BREC),
  `fwscf644..` + `cardfwsc.bin` (FWSC), `nandhwsc.bin` (HWSC), `nandmbrc.bin` (MBREC),
  `flash_id.bin` (NAND_ID, 37,248 B support table). The `f644` suffix is a NAND-family
  marker. **Confirmed** present; fitted NAND part **Hypothesis** — would confirm: board
  photo, or decoding the `flash_id.bin` table.

## Patch surface (Phase 5 candidates, ranked)

All data-only unless noted; code patches need Ghidra (REA is installed — see [rea.md](rea.md)).
Vetted 2026-12-18 ([first-patch.md](first-patch.md)): `alarm1.mp3` is the recommended data-only
change; the boot animation and device name are **not patchable** via the updater path.

1. **Boot/welcome animation** — `PLOG/welcome.bin` + `WELD/welcome.res`: visible at every
   power-on, low risk. **Hypothesis** on exact role; would confirm: flash it and observe.
2. **UI style defaults** — the 21 `.sty` modules (colors/themes); e.g. default theme in
   `setting.sty`/`config.sty`. Visible in settings; reversible by reflash.
3. **Strings** — device name (`INF_DEVICE_NAME_32` = "Mutimedia Player", vendor typo),
   about/legal text. Lowest risk, low visibility.
4. **`.ap` app modules** — ARM Thumb-2 code (music, bt, study…): full behavior patches,
   highest value, highest effort (disassembly + repack + re-encryption of module checksums).

## Plan, phase by phase

### Phase 3: repack round trip

Two artifacts, two verification levels:

1. **`.fw` rebuild (host-flash path):** decrypt with `tools/fwu.py`, keep the database
   bytes untouched, re-encrypt with the recovered session key reusing the official sector 0
   and blocks A/B. With unchanged plaintext this is provably byte-identical (RC4 stream +
   fixed envelope); the script must assert this, not assume it. This is the no-op test for
   the format we control. **Confirmed approach** — components proven in Phase 1.
2. **LFI + UPGRADE.HEX build (on-device-update path):** `build_lfi` from the FWIM set in
   table order → AFI{`FWIMAGE.FW`, `FLASH_ID.BIN`} → `wrap` with the official envelope and
   ATJ2127 sector cipher. No official M3PL `UPGRADE.HEX` exists to compare against (the
   agptek.com package ships only the `.fw`), so verification is: `parse_lfi`-style checksum
   validation in-script, then the device as final validator (Phase 4/5, human). The A02
   path proves the construction works on sibling hardware with the same tool version.
   **Hypothesis:** M3PL's `fwupdate.AP` accepts the same UPGRADE.HEX layout.

Exit: script-verified round trip (byte-identical `.fw` no-op + validator-accepted LFI/
UPGRADE.HEX build), committed under `tools/`.

### Phase 4: recovery + backup

- Stock reflash path: AGPTEK flashing tool over ADFU (forced-flash method in the upgrade
  PDF). Human tests; we document exact steps in `docs/recovery.md`.
- Backup per hard rule 2: verified stock package exists (hashes in
  [firmware-manifest.md](../firmware-manifest.md)); a read-only ADFU flash dump of
  two units is done and verified (2026-12-23, [firmware-manifest.md](../firmware-manifest.md)).

### Phase 5: first harmless patch

Pick from the ranked list above after the Phase 3 round trip passes. Suggested: boot
welcome animation or a `.sty` color default — visible, data-only, trivially revertible by
reflash. Full pipeline: patch → rebuild LFI/UPGRADE.HEX (or `.fw`) → human flashes →
confirms → reverts.

### Phase 6/7: patcher CLI + release

As specified in CLAUDE.md: `mandal` CLI with `KNOWN_FIRMWARES` allowlist (M3PL 20250704 +
any future verified stock images), one flag per patch, `--dry-run`, no-op byte-identical
test in CI. Release only after human approval (hard rule 6).

## Open questions blocking nothing yet

| Question | Blocks | Would confirm / resolution |
|---|---|---|
| Exact ARM core (M3 vs M4) | Phase 5 code patches | Ghidra/REA decode done — confirms Thumb-2 but not the exact core; board photo declined, no known path |
| ~~Does M3PL `fwupdate.AP` verify anything beyond checksums?~~ | ~~Phase 5~~ | Resolved: checksum-only, no signature ([module-re.md](module-re.md)) |
| ~~Fitted NAND part (`f644` family)~~ | ~~Flash-id edge cases~~ | Resolved: ID `8984643ca5000000`, driver `fwscf651.bin` ([recovery.md](../recovery.md)) |
| ~~Device VID:PID normal + ADFU modes~~ | ~~ADFU tooling~~ | Resolved: `10d6:1101` normal / `10d6:10d6` ADFU |
| ~~Second M3PL firmware version~~ | ~~Key-derivation cross-check~~ | Done: 4 versions cross-validated ([nand-boot-analysis.md](nand-boot-analysis.md)) |

## Risks

1. **Wrong NAND ID check → device refuses the write.** Recoverable: forced-flash reflash
   path exists (Phase 4 document). Mitigation: preserve all per-NAND files byte-for-byte.
2. **M3PL updater diverges from A02.** Same tool version (V2.10.07), same module pair,
   same container — divergence judged unlikely but unproven until disassembly or a device
   test. Mitigation: host-flash path (`.fw`) does not depend on the updater at all.
3. **Byte errors in a hand-built image brick the unit until reflash.** Mitigation: all
   builds verified by script before any flash; never flash an unverified artifact.