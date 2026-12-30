# Stock firmware manifest

| Version | File | SHA-256 | Size (bytes) | Source |
|---|---|---|---|---|
| 20250704 | `AGPTEK_M3PL(20250704).rar` (download) | `b81cf2a6fdec5c08bb165c7044a57e42266f3b51b8d91c5def96bfbc8e91b86e` | 86,709,342 | [AGPTEK M3PL firmware page](https://www.agptek.com/blog/m3pl-firmware-upgrade/); download: `https://www.hommiehk.com/mbt-image/Download/AGPTEK_M3PL(20250704).rar` (the link in the PDF, on `images.agptek.us`, does not answer, 2026-12-30) |
| 20250704 | `AGPTEK-M3PL(20250704) ` (firmware image, note trailing space) | `2fb58b38bce3f8c3237c12015e60d023c1afdf4a401244f6e6109490a466bc87` | 51,116,032 | inside the RAR |
| 20250704 | `Media product tool V2.10.07.rar` (flashing tool) | `faa5309f03defcf155c3c0f8509f17a8e074c7e9cf3058584a83a52803ee4a20` | 35,079,911 | inside the RAR |
| 20250704 | `AGPTEK_M3PL(20250704) Upgrade Instructions.pdf` | `20005121aec187ba8e3cfdeed7c5f421b3930bc8f9cbefbd7adceccd00a25b06` | 704,260 | inside the RAR |

RAR members carry an mtime of 2025-10-16.

## Device report (2026-12-19)

The unit's Settings → About Player → System Info reports `Ver: AGP-M3-V1.0`,
`Date: 2025-07-04` (human-reported): the device runs the 20250704 build in this
manifest.

## Decrypted result (2026-12-18)

| Artifact | SHA-256 | Size (bytes) | Note |
|---|---|---|---|
| M3PL decrypted body (`decrypted_rc4.bin`) | `24685d9e632260f8fc56564e35549b0ae08dec57f8d09ff5378def631189596d` | 51,113,984 | SQLite firmware database; produced by `tools/fwu.py`, all self-checks pass |
| A02 stock `.fw` (control) | `45b198455d310c15030506c1cefb654e65e505298d0cfa167fdfe1d550586484` | 60,745,728 | inside `AGPTEK_A02(20241019).rar` (SHA-256 `56b1feb77c1b81411c767bb57c86f3f82464974dbc8a200426fcf174dadac6d8`), from the a02-os vendor mirror |
| A02 decrypted body (control) | `dd29194287946d6bf8c8e7ea127d990fd8616b0ab1f5c0925898b50facd9cbf1` | 60,743,680 | matches the a02-os `AFI_SHA` pin — verifies the decryptor end-to-end |

## Repack artifacts (Phase 3, 2026-12-18)

Built by `tools/repack.py`; all checks script-verified ([INVESTIGATION.md](INVESTIGATION.md) §8).

| Artifact | SHA-256 | Size (bytes) | Note |
|---|---|---|---|
| M3PL `repacked.fw` (no-op) | `2fb58b38bce3f8c3237c12015e60d023c1afdf4a401244f6e6109490a466bc87` | 51,116,032 | byte-identical to stock |
| M3PL `FWIMAGE.FW` (LFI) | `8b9a6eb73bdb1695bc74ab1cf6e605c4c5f0df0e0513905f23fad6fcaec82029` | 49,255,936 | dir sum `0x6eaec5ff`, 141 files |
| M3PL `UPGRADE.HEX` | `04767f8f83b7d06db4e96fbc21abea736cdfd649f6cd7c6e6cc71dc8573375e0` | 49,299,456 | updater-check replay passes. Do not flash it: it holds older [touch controller firmware](research/firmware-map.md#touch-controller-firmware) |
| A02 `FWIMAGE.FW` (control) | `221e6b23e2fb3c7ab25c855fa321c278703f8dc6b060d9f4aa92d00c17c2c462` | 58,980,352 | dir sum `0x3f85b825` = a02-os `STOCK_LFI_DIR_SUM` read from a real player's NAND |

## Device backup (ADFU dry-run, 2026-12-23)

Read-only NAND firmware backup captured from the unit itself (`tools/adfu_dryrun.py`,
session `work/2026-12-23T20-32-36/`), the hard-rule-2 prerequisite for Phases 4/5.

| Artifact | SHA-256 | Size (bytes) | Note |
|---|---|---|---|
| `lfi_full.bin` (backup) | `7bd8be1980291601756597f5ae3222418ea95f4bf427cda51adeca93837bf908` | 49,261,056 | 96,213 sectors = the device directory extent exactly; all 141 dir entries inside; tail sectors hold real data; two sessions agree byte-for-byte over the 96,203-sector overlap |
| `lfi_full.bin` (first session, superseded) | `0dc2472bc1402d7bba77a99c9e96404900d0e2c946f5aee046da711c342e353e` | 49,255,936 | truncated (96,203 sectors): the read was sized to the rebuild, but the device lays `CONFIG BIN`/`CONFIG TXT` at the image tail; fixed in PR #5 (`00bc8ac`) |

The backup is 10 sectors larger than the stock rebuild because the device lays
`CONFIG BIN`/`CONFIG TXT` at the image tail while the rebuild follows the `.fw`
file order. 129/141 files are byte-identical by name; the 12 that differ are
[factory provisioning](research/firmware-map.md#stock-vs-device-129-identical-12-differ), the same on both units. Layout order does not
affect updater correctness.

Container format, key derivation and verification log: [INVESTIGATION.md](INVESTIGATION.md).
