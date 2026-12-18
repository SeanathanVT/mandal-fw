# Koensayr notes

Studied at upstream `SeanathanVT/koensayr` `d1cf517`, fork `ryan-specter/koensayr-auto` `16f6533`, mirror `y1-community/koensayr-auto-mirror` `c9f8cd0`.

## Licensing

All three repos are GPL-3.0. Mandal is GPL-3.0, so code can be reused with attribution and the license notice kept. REA (`morluto/rea`) is MIT and is used as a tool, not linked or vendored.

## What transfers to the M3PL

- **Patch stock, don't replace it.** User supplies the vendor package; Mandal patches it.
- **`KNOWN_FIRMWARES` allowlist.** Koensayr hashes a normalized `system.img` (de-sparsed, trimmed to the ext4 size), not the download archive, so repackaged downloads still match. Mandal should hash the innermost stable artifact too. For the M3PL that is the `.fw` image inside the RAR (see [firmware-manifest.md](firmware-manifest.md)), or a decoded form once the container is understood.
- **One flag per patch, `--all`, `--artifacts-dir`.** Koensayr's `apply.bash` uses a `require_value` guard for flags that take arguments and defaults staging to `staging/`.
- **Staging warning.** Koensayr documents that `git clean -dfx` wipes `staging/`. Mandal's brief asks for a staging location that `git clean` can't wipe; Koensayr's `--artifacts-dir` is the mechanism.
- **Byte patchers as stdlib-only Python** (`src/patches/patch_*.py`) with per-patch offset tables in `docs/PATCHES.md`.
- **Release tooling.** `tools/release.sh` (fork) cuts a CHANGELOG section and a `v<semver>` tag. `.github/workflows/build-firmware-releases.yml` builds per-firmware assets from a source tag and release tag. The mirror's `mirror.config.json` republishes releases as portable packages for the community updater.

## What is Y1, MediaTek or Android specific

- MTKClient flashing (`tools/setup.sh`, `--mtkclient-dir`). The M3PL is an Actions Semiconductor device flashed over ADFU by Actions' Windows tool.
- `system.img` loop-mount, `simg2img`, ext4 size normalization.
- APK, smali, `build.prop`, `su` and `adbd` work. Only relevant if the M3PL turns out to run Android, which current evidence doesn't support (see [research/platform.md](research/platform.md)).
- AVRCP patching of the MediaTek BT stack (`mtkbt`, `libextavrcp*.so`) and the Thumb-2 trampoline helpers.
