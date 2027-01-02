# Investigation — M3PL firmware decryption

Living document, koensayr style: newest findings first inside each section, every claim tagged **Confirmed** (evidence cited) or **Hypothesis** (what would confirm it). Session log: 2026-12-18 (Phase 1 → decryption).

## Summary — read this first

The AGPTEK M3PL firmware image is an **Actions Semiconductor FWU v3 container**: an ECIES-style session-key envelope (binary elliptic curve, 233-bit) plus an **RC4-encrypted body**. The body is a **SQLite firmware database** holding 174 files (141 `FWIM` firmware-image modules, an ADFU download-mode loader, NAND ID tables, drivers, UI styles, fonts, language tables).

Decryption is implemented in [`tools/fwu.py`](../tools/fwu.py) — a stdlib-only port of Rockbox's `utils/atj2137/atjboottool` (GPL-2.0-or-later). It is **verified end-to-end against the AGPTEK A02 stock firmware** (a second AGPTEK device whose decrypted body SHA-256 matches the a02-os project's pin) and passes every self-check on the M3PL image. No vendor binary was executed; nothing was written to any device.

The platform answers Phase 1's open questions: **Actions Semiconductor SoC, platform string `us215a`, ARM Thumb-2 (Cortex-M class) CPU, proprietary USDK130 RTOS-blob environment — not Android, not Linux.** USB VID:PID from the firmware itself: `10D6:1101`.

The repack round trip (`tools/repack.py`) is script-verified: the no-op `.fw` rebuild is byte-identical, and the A02 LFI build reproduces the directory checksum and size a02-os read from a real player's NAND (§8).

---

## 1. Target

| | |
|---|---|
| File | `AGPTEK-M3PL(20250704) ` (trailing space in name) |
| Size | 51,116,032 bytes |
| SHA-256 | `2fb58b38bce3f8c3237c12015e60d023c1afdf4a401244f6e6109490a466bc87` |
| Source | inside `AGPTEK_M3PL(20250704).rar` from agptek.com (see [firmware-manifest.md](firmware-manifest.md)) |

Earlier forensics (previous session): payload is high-entropy from ~0x18 on; 99,836 × 512-byte sectors, all unique → per-sector variation (IV/counter), not fixed-key XOR over padded flash. **Confirmed.**

## 2. Container format — Actions FWU v3

All offsets verified by direct reads of the stock image; every field below passed its self-check in `tools/fwu.py`. **Confirmed.**

| Offset | Field | M3PL value |
|---|---|---|
| 0x00 | FWU signature (16 B) | `112233445566778899aabbccddeeff75` |
| 0x10 | `fw_size` u32 LE | 51,116,032 (= file size) |
| 0x14 | `block_size` u32 LE | 512 |
| 0x18 | version | `0x7E` (FWU v3 marker) |
| 0x19 | unk | `0xE1` |
| 0x1A | sig2 (16 B) | `3fadf8b02eaf6749b9855f634e5e8e2e` (v3) |
| 0x2A | crypto header | `unk` @0x3A = 3; session-key envelope (32 B) @0x3B..0x5B |
| 0x5B | ECDH point `pt_rG` | x: 30 B, y: 30 B |
| 0x1EE | block-A selector | `& 15` = 4 → block A (1024 B) @ **0xC00** |
| 0x1FE | block-B selector | `& 15` = 14 → block B (512 B) @ **0x2E00** |
| — | FwuTail | **absent** (flags @-56 ≠ `0x55aa55aa`); tail is an on-device-updater extra |

Key derivation (all from data inside the file — the "encryption" is obfuscation, not a trust boundary):

1. **Block A** @0xC00: XOR-table decode (1024-byte table selected by `bb[1002] & 31`), 20-byte inverted-XOR checksum over bytes [3,1004) — **passes**. Contains: EC params (`ec_sz`=2 → 233-bit curve, field_sz byte 4), curve `a`=0, vendor public key, 16-byte `key_B`, build timestamp `e9 07 07 04 03 2b 18` = **2025-07-04 03:43:24**, and the string "Actions Semiconductor C…".
2. **Block B** @0x2E00: XOR-table + RC4 decode (20-byte key from block A's `key_B`), checksum over [0,492) — **passes**. Contains the ECDH **private key** at offset 461 (`15 + guid_filler_size(445) + 1`).
3. **Session key** = envelope @0x3B XOR `private_key × pt_rG` on the 233-bit binary curve (SECG sect233k1 family per Rockbox naming). Public-key self-check `priv × G == vendor_pub` — **passes**.
4. M3PL session key: `63870019331def4cb43d1069cb24e9bf8dfaadd607399647ab99257db4738c37` (per-file, reproducible — not a secret).

Body: first sector probed with the ATJ2127 sector cipher (rounds = `16 - (file_size >> 25)` = 15) looking for the `AFI\0` magic — **not found** → body is one **RC4 stream** keyed with the 32-byte session key (the "ATJ213x" path). Plaintext size = `fw_size − 2048` = 51,113,984 bytes.

## 3. Decryption and verification

- Tool: [`tools/fwu.py`](../tools/fwu.py) — port of Rockbox `utils/atj2137/atjboottool` (`fwu.c`, `atj_tables.c`, `afi.c`; GPL-2.0-or-later, Amaury Pouly), fetched from the official Rockbox repo. Sources kept under `work/ref/atjboottool/` (git-ignored). No C toolchain exists in this environment, hence the Python port; the port was checked line-by-line against the C.
- **Control (known-good):** AGPTEK A02 stock `.fw` — `AGPTEK_A02(20241019).rar` (SHA-256 `56b1feb7…ac6d8`, from the a02-os vendor mirror), inner `.fw` SHA-256 `45b19845…484` matches a02-os's pin. `tools/fwu.py` passes **all** self-checks on it and its decrypted body SHA-256 `dd291942…cbf1` matches a02-os's `AFI_SHA` pin exactly. **Confirmed** — the port is correct against a reference the original authors run in production.
- **M3PL:** all self-checks pass (block A/B checksums, ECIES public key, sector-0 tail filler/magics/checksum, key_B compare). Body starts `53 51 4c 69 74 65 20 66 6f 72 6d 61 74 20 33 00` = `SQLite format 3\0`. 51,113,984 bytes, SHA-256 `24685d9e632260f8fc56564e35549b0ae08dec57f8d09ff5378def631189596d`. Output: `work/probe/out/decrypted_rc4.bin` (git-ignored). **Confirmed.**
- Reproduce: `python3 tools/fwu.py 'AGPTEK-M3PL(20250704) ' work/probe/out`

Audit trail — two port bugs found and fixed by the differential test (both would have passed naive self-tests):

1. `ec_mult`'s first loop must test bits of the **top dword** (`n[pos/32] & (1<<bit)`); the initial port tested dword 0. Masked by small-scalar tests where `pos/32 == 0`; failed `pubkey_check` on **both** files → located, fixed.
2. The sector-0 tail checksum covers `buf[42:492)` — `sizeof(struct fwu_hdr_t)` is 42, not 16. Fixed; `tail_checksum` passes on both files.

## 4. What is inside the firmware

SQLite database, 97 tables, `FileTable` = 174 rows (`Keyword`, `FileName`, `FileLength`, `File`): `FWIM` 141 files / 49,232,413 B, `BREC` 13, `FWSC` 13, plus `ADFUS` (ADFUS.BIN, 4,980 B), `CFGF`, `HWSC` (nandhwsc.bin), `MBREC`, `NAND_ID` (flash_id.bin, 37,248 B), `PLOG` (welcome.bin), `WELD`. Extracted to `work/probe/extracted/`. **Confirmed.**

Identity scalars (single-row tables): **Confirmed.**

| Table | Value |
|---|---|
| `SDK_TYPE` | `USDK130` |
| `SDK_VER` / `VER` | `1.10` / `1.56` (combined LFI version style: 1.101.56) |
| `FW_TYPE` | `US215A` |
| `SPEC_VER` | `001.002.001` |
| `SDK_DESCRIPTION` | `20121228_SVN9494_Formal_AddUHost` |
| `INF_DEVICE_NAME_32` | `Mutimedia Player` (vendor typo, verbatim) |
| `INF_DEVICE_PRODUCER_32` | `Actions Semiconductor` |
| `INF_USERDEFINED_ID_48` | `4512482ADF0FEEEE` |
| `MAKEFWU` | `MakeFwImage` |
| `LFIFLAG` | `0x0FF0AA55` — the LFI magic (a02-os `LFI_MAGIC`) |
| `KEY_ISKR` | 1 |

`FWIM/config.bin` strings: **Confirmed** — `0x10D6`, `0x1101`, `AGP-M3`, `ACTIONS`, `USB DISK USB FlashDisk`, `ACTIONS USB DISK FOB 2.00`, `ACTIONS USB DISK CDROM 1.00`, `us215a`, `AGP-M3-V1.0`, `2025/07/04` (×2). `FWIM/legal.txt`: "Copyright (c) 2013 Actions Semiconductor Co., Ltd."

FWIM file types: `.tbl` ×22 (language tables), `.ap` ×22 (applications), `.sty` ×21 (UI styles), `.al` ×17, `.drv` ×17 (drivers), `.mcg` ×14, `.bin` ×10, fonts/dict/etc. `.ap`/`.drv` are module containers: type byte (`P`/`D`) + id + `04 00` + magic `79 71 68 78`. `code.o` is **not code** — an English vocabulary list for the study app (482,790 B). `config.txt` holds GBK-encoded Chinese config comments; main-menu apps: music, video, picture, ebook, file, record, game, study, … **Confirmed.**

## 5. Platform identification

- **SoC vendor: Actions Semiconductor.** **Confirmed** — `INF_DEVICE_PRODUCER_32`, block-A "Actions Semiconductor C…" string, legal.txt, USB VID `0x10D6`.
- **Platform string: `us215a`** (`FW_TYPE` = `US215A`; `config.bin` contains `us215a`). **Confirmed** as a string. The vendor names the main SoC as an Actions 2157; see [platform.md](research/platform.md).
- **CPU: ARM Thumb-2 (Cortex-M class).** **Confirmed** by instruction patterns in three firmware blobs: `ADFUS/ADFUS.BIN` (`24 48` = `LDR r4,[pc,#imm]`, `05 68` = `LDR r5,[r0]`, `00 f0 9f f8` = `BL`), `PLOG/welcome.bin` (`2d e9` = `PUSH.W`), `HWSC/nandhwsc.bin` (`30 b5` = `PUSH {r4,lr}`, `00 f0 a5 f9` = `BL`). Exact core (M3 vs M4) is **Hypothesis**; would confirm: Ghidra/REA disassembly of ADFUS.BIN or board photo.
- **OS: proprietary Actions USDK130 blob environment — not Android, not Linux.** **Confirmed** (no kernel banner, no init, no filesystem anywhere in 174 files; `.ap`/`.sty`/`.drv` module architecture + ADFUS download loader + SDK strings). The earlier "RTOS blob" hypothesis is now the confirmed branch of Phase 2.
- **Storage: NAND flash + microSD.** NAND ID support table present (`NAND_ID/flash_id.bin`, 37,248 B); `INF_SECTOR_SIZE` row exists. The hardware scan reports the NAND ID `8984643ca5000000` (**Confirmed**, 2026-12-23, [research/adfu-dump-design.md](research/adfu-dump-design.md)).
- **USB: VID `10D6`, PID `1101`** in normal mode (from `config.bin`, not from the device). **Confirmed by human `lsusb`** (2026-12-18). ADFU-mode PID **resolved 2026-12-20:** `10d6:10d6` via the community software switch; the tool installer's `pid_fe02`/`pid_ff76` are not what the device presents (see [platform.md](research/platform.md), [recovery.md](recovery.md) §6).

## 6. Flashing-tool recon (for the record)

Done before the format was identified; kept because Phase 3+ may still need it. **Confirmed** (all from static inspection under `work/fw-20250704/`, nothing executed):

- MSI "Media product tool V2.10.07" → `Msien.msi` → ~100 components: a Python 2.7 `.pyo` zip (1,101 files: stdlib + pybluez + the tool's UI code), `python27.dll`, an 18.9 MB "Actions Device Driver Installer", and native PE DLLs.
- `_06B87D23…` (1 MB PE32 DLL): C++ `CFirmwareEngine::OpenFirmware`, `FirmwareEncrypt`, `ReEncryptLFI fault`, `__DecryptPdcert`, `__EncryptActdrm`, ELFI* reader classes — the vendor's native crypto stack.
- `_142394F1…`: `SdkCrypt.pdb` path strings (`D:\Code\Production Tool - MSRD\bin\pdb\SdkCrypt.pdb`), `SDK_CRYPT_CS_*`; crypt API strings (`CryptAcquireContextA`, `CryptGenRandom`, MD5) in `_86BACD95…`; "Encrypt UID" UI option in `_4903AE4D…`.
- **Not needed for decryption** — the container scheme is fully documented by the GPL Rockbox tooling. The native DLLs remain the escalation path (option C) if a device-side updater ever rejects our repack.

## 7. Approach log

1. Header forensics: magic, `fw_size`, 512-byte block size, per-sector uniqueness → per-sector IV cipher.
2. Community precedent search: `sonigeez/actions-adfu` (ATS30xx `.fw` over ADFU), `BlackLikeaCat/actions-adfu-tool` (XOR-table codec, read-only dump), `nfd/atj2127decrypt` (ATJ2127 key schedule — cited in Rockbox comments), `zanzipanzi/atj2157-player-toolkit`.
3. `TheWirelessPhoenix/a02-os` `a02fw.py`: its `FWU_SIG` is byte-identical to our first 16 bytes → format identified as **Actions FWU v3**; header fields (version `0x7E`/`0xE1`, sig2, crypto unk = 3, A/B selectors) all matched on direct reads.
4. `fwkey.c` traced to Rockbox `utils/atj2137/atjboottool` → fetched `fwu.c`/`atj_tables.c`/`afi.c` from the official repo → ported to stdlib Python (no C toolchain here).
5. Differential test against the AGPTEK A02 stock firmware (a02-os hash pins) exposed the two port bugs (§3); after fixes, A02 reproduces the a02-os pin exactly.
6. M3PL decrypted with all self-checks passing → SQLite DB → fingerprinted (§4, §5).

Rejected alternatives: decompiling the `.pyo` bundle (unnecessary — scheme found in GPL sources); Ghidra/REA on the native DLLs (same); waiting for a human ADFU dump (still useful as backup + satisfies the backup rule, but no longer blocking).

## 8. Phase 3 — repack round trip (2026-12-18)

[`tools/repack.py`](../tools/repack.py) (new): no-op round trip + LFI/UPGRADE.HEX build.
LFI/AFI/updater-check logic ported from a02-os `a02fw.py` + `mkupgrade.py` (MIT,
(c) 2026 A02-OS contributors); container crypto from [`tools/fwu.py`](../tools/fwu.py)
(ATJ2127 encryptor added there). Stdlib only, static analysis only, talks to no device.

All results script-verified (the tool exits nonzero on any failed check):

| Check | M3PL 20250704 | A02 (control) |
|---|---|---|
| `.fw` no-op re-encrypt | byte-identical, sha256 `2fb58b38…` = manifest pin | byte-identical, sha256 `45b19845…` = a02-os pin |
| LFI build (FWIMAGE.FW) | 141 files, dir sum `0x6eaec5ff`, size `0x2ef9600`, sha256 `8b9a6eb7…` | 147 files, dir sum `0x3f85b825`, size `0x383f800`, sha256 `221e6b23…` |
| LFI vs real-device control | with `--from-device`, byte-identical to the unit's own backup (2026-12-24) | **dir sum + size equal a02-os's `STOCK_LFI_DIR_SUM`/`STOCK_LFI_SIZE`, read from a real A02 player's NAND** |
| UPGRADE.HEX + updater-check replay | pass, sha256 `04767f8f…`, 49,299,456 B | pass, sha256 `93bb9023…` |
| ATJ2127 encrypt∘decrypt identity | probe sector pass | same |

~~NAND-ID membership check (unit's NAND unknown — board photos pending)~~ **Done 2026-12-23:**
the dry-run hardware scan reported the unit's NAND ID `8984643ca5000000`, which matches a
`flash_id.bin` record (slot 0x8080). Still not verified: device-side acceptance of the M3PL
UPGRADE.HEX. The player's menus do not offer that upgrade ([recovery.md](recovery.md#2-on-device-self-update-upgradehex)).

## 9. Open questions and next steps

1. ~~Phase 3 — repack round trip~~ **Done 2026-12-18, §8.** ~~Phase 4 recovery doc~~ **Drafted**
   ([recovery.md](recovery.md)); the ADFU entry switch is **confirmed on hardware** (2026-12-20:
   `10d6:1101` → `10d6:10d6` → back). ~~Next: the read-only ADFU dry-run backup~~ **Done
   2026-12-23:** the complete backup is verified (96,213 sectors, sha256 `7bd8be19…908`;
   [firmware-manifest.md](firmware-manifest.md)), hard rule 2 satisfied. The stock
   reflash passed on the spare unit (2026-12-29, [recovery.md](recovery.md#6-result-of-the-human-test)).
2. **Read-only ADFU dry-run** ([research/adfu-dump-design.md](research/adfu-dump-design.md)): the
   NAND gate is re-derived — the two content-changing issuers match A02 in all 12 flash drivers —
   and the 9 drivers' extra NAND-command writers are **classified safe** (controller-
   reconfiguration, not content-changing). ~~Open: pick the gate route~~ Done:
   **extend** (2026-12-21); the gate implementation plan is committed
   ([superpowers/plans/2026-12-21-nand-gate.md](superpowers/plans/2026-12-21-nand-gate.md)).
   The dry-run's hardware scan reported the fitted NAND ID `8984643ca5000000`, which matches
   exactly one `flash_id.bin` record (slot 0x8080).
3. **Phase 5 first patch** ([research/first-patch.md](research/first-patch.md)): `alarm1.mp3`
   vetted and build-verified, then dropped (2026-12-29). The first patch is the
   [player patch](research/player-metadata.md#the-patch), which runs on the spare unit.
4. ~~Human items~~ all resolved or declined: `lsusb` `10d6:1101` (2026-12-18); ADFU PID `10d6:10d6`
   (2026-12-20); board photos declined (2026-12-19); firmware version `20250704` confirmed; REA
   installed (2026-12-19). ~~A second M3PL firmware version for key-derivation cross-validation~~
   done: 4 versions cross-validated ([research/nand-boot-analysis.md](research/nand-boot-analysis.md)).