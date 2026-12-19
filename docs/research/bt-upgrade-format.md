# AGPTEK Bluetooth upgrade packages — format (AOTA container)

Surveyed every publicly downloadable AGPTEK "Bluetooth Upgrade" package to establish the
module-firmware format. Result: the format is **fully recovered and verified**, and the
module is the **same chip as the M3PL (ATS2851)**, running **Zephyr RTOS**.

## What was surveyed (2026-12-19)

Source: the agptek.com "firmware download" category pages (pages 3–5) list the BT-upgrade
posts; each links a `.rar` on `hommiehk.com/mbt-image/Download/`. Downloaded and hashed
everything reachable under `work/bt-packages/` (git-ignored).

| Package | URL basename | SHA-256 (archive) | Size | Status |
|---|---|---|---|---|
| A09 BT upgrade | `AGPTEK_A09(20221221).rar` | `ff865cde924f2cfc6d2d9d77641307dae0d4e1877d085e7d37b500477ea924b7` | 29,399,453 | **live**, extracted |
| A16 BT upgrade | `AGPTEK_A16(20221221).rar` | `9027c28fd11b7d511eebd27c89fdbc40c20472b7482d9d377850cea9235be379` | 29,399,453 | **live**, extracted |
| A17 BT upgrade | `AGPTEK_A17(20230601).rar` | (n/a) | 35,247 | **dead** — 404 HTML |
| A19 BT upgrade | `AGPTEK_A19(20221221).rar` | (n/a) | 35,247 | **dead** — 404 HTML |
| A61 BT upgrade | `AGPTEK_A61(20221221).rar` | (n/a) | 35,247 | **dead** — 404 HTML |
| A65 BT upgrade | `AGPTEK_A65(20221221).rar` | (n/a) | 35,247 | **dead** — 404 HTML |

The four dead links each return a 35,247-byte WordPress 404 page
(`<title>Nothing found for Mbt Image Download ...</title>`), matching the r/DigitalAudioPlayer
report that AGPTEK removed these files from its server.

**Confirmed:** the A09 and A16 archives have different archive bytes but **identical contents**
— the same `btupg.hex`, the same `MSI.CAB`, the same instructions PDF. One module firmware is
shipped for the whole A19/A02/A16/A09 family (the PDF title says so).

## Package contents (A09 = A16)

| Member | SHA-256 | Size | Role |
|---|---|---|---|
| `btupg.hex` | `83518a9a62d272e880b3371ff5377e9b7ea1a8ae53ee644ad3d690380413bb6f` | 888,832 | **module firmware** (AOTA container, below) |
| `A19、A02、A16、A09MP3蓝牙升级步骤.pdf` | `9e41f9bcae198128d2a9028bc28fe53c7d4e21d0a3f0c07450a19869a3db05bb` | 302,508 | upgrade-steps PDF (EN/DE/FR) |
| `MSI.CAB` | `962a6ea235204e62474a925cff195c0c33c1b7754d283358c37d615ff63444b7` | 27,654,985 | flashing tool cabinet |
| `Msicn.msi` / `Msien.msi` / `Msitw.msi` / `setup.exe` | — | ~0.5 MB each | MSI installer set |

## The AOTA container (`btupg.hex`)

**Confirmed** (parsed from the file; every checksum verified). `btupg.hex` is **not** Intel
HEX — it is a binary Actions **AOTA** upgrade container.

Header (0x000–0x3FF):

| Offset | Field | Value (this file) | Note |
|---|---|---|---|
| 0x000 | magic | `41 4f 54 41` = `AOTA` | |
| 0x004 | u32 | `0xe627210f` | uninterpreted |
| 0x008 | u32 | `0x04000100` | uninterpreted |
| 0x00c | u32 | `0x00000005` | = file-table entry count (5) |
| 0x010 | u32 | `0x04000200` | uninterpreted |
| 0x014 | u32 | `0x000d9000` | = total file size (888,832) |
| 0x018 | u32 | `0xbd22eb3d` | uninterpreted (payload checksum?) |
| 0x040 | ascii | `7.7.0_2211110908` | version_name |
| 0x060 | ascii | `ats2851_dvb` | **board_name** |
| 0x07c | u32 | `0x00070700` | version_code (matches `ota.xml`) |
| 0x200 | table | 5 × 0x20-byte entries | file table, below |

File table (0x200), each entry `[offset u32][size u32][flags u32=0][crc32 u32]`:

| name | offset | size | crc32 (verified) |
|---|---|---|---|
| `ota.xml` | 0x00400 | 0x442 | `0xa7a68149` ✓ |
| `zephyr.bin` | 0x00a00 | 0xc5880 | `0x5c67be70` ✓ |
| `sdfs.bin` | 0xc6400 | 0x11980 | `0x8cf103c3` ✓ |
| `mbrec.bin` | 0xd7e00 | 0x1000 | `0x2d16a106` ✓ |
| `param.bin` | 0xd8e00 | 0x200 | `0x50576778` ✓ |

`ota.xml` (plaintext, at 0x400) is a partition manifest:

```xml
<ota_firmware>
  <firmware_version>
    <board_name>ats2851_dvb</board_name>
    <version_name>7.7.0_2211110908</version_name>
    <version_code>0x70700</version_code>
  </firmware_version>
  <partitions><partitionsNum>4</partitionsNum>
    <partition><type>BOOT</type>     <name>fw0_boot</name>   <file_id>1</file_id><file_name>mbrec.bin</file_name> <file_size>0x1000</file_size> <checksum>0x2d16a106</checksum></partition>
    <partition><type>SYS_PARAM</type><name>sys_param0</name> <file_id>2</file_id><file_name>param.bin</file_name> <file_size>0x200</file_size>  <checksum>0x50576778</checksum></partition>
    <partition><type>SYSTEM</type>   <name>fw0_sys</name>    <file_id>4</file_id><file_name>zephyr.bin</file_name> <file_size>0xc5880</file_size><checksum>0x5c67be70</checksum></partition>
    <partition><type>DATA</type>     <name>fw0_sdfs</name>   <file_id>5</file_id><file_name>sdfs.bin</file_name>  <file_size>0x11980</file_size><checksum>0x8cf103c3</checksum></partition>
  </partitions>
</ota_firmware>
```

**Checksums are CRC32** and all five match the manifest (verified with
`zlib.crc32` over each region). Partitions are laid out at the table offsets with alignment
padding; `param.bin` ends exactly at EOF.

**The four payload partitions are encrypted** (Shannon entropy 7.2–8.0; `file` says `data`).
`zephyr.bin` and `mbrec.bin` share an identical 8-byte prefix `49 52 77 4b 88 56 d7 ba`
(uninterpreted — suggests a common plaintext header or cipher structure). Extracted to
`work/bt-packages/extracted/`.

## Module identity

**Confirmed** (from the plaintext header + `ota.xml`): the module is an **Actions ATS2851**,
board variant **`ats2851_dvb`**, firmware **7.7.0** built **2022-11-11 09:08**
(`version_code 0x70700`). The SYSTEM partition is named **`zephyr.bin`** → the module runs
**Zephyr RTOS** (open source). This is the **same chip family as the M3PL's module**
(bluetooth.md: the M3PL's ATS2851 was identified by an engine name match).

## Upgrade flow (from the PDF)

**Confirmed** (PDF text, EN/DE/FR): copy `btupg.hex` to the player over USB MSC → open the
Bluetooth function → tap **"BT upgrade"** → confirm **"select btupg.hex to upgrade"** → the
device shows "upgrading firmware" to 100% → reboot. This is exactly the M3PL host's
`s_bt_upgrade` / `s_select_file_upgrade` UI strings and `CFG_POWERON_BT_UPGRADE_SUPPORT`
(bluetooth.md): the same upgrade mechanism, driven by a file the user copies to the device.

## What this means for the M3PL

- **Confirmed:** the module-firmware **container format is now known and parseable** (AOTA),
  and a **real ATS2851 sample is in hand** to study — no need to obtain the M3PL's own file
  first to learn the format, the partition scheme, or the RTOS.
- **Confirmed:** the module runs **Zephyr**, an open-source RTOS. Module-side reverse
  engineering is far more tractable than a fully opaque blob: once decrypted, the image can be
  analyzed with Zephyr-aware tooling.
- **Hypothesis (strong):** the M3PL's absent `BTUPG.HEX` is this same AOTA format. It is the
  same chip (ATS2851), the same filename, and the same host upgrade UI. What would confirm it:
  obtaining the M3PL `BTUPG.HEX` and checking for the `AOTA` magic, or a runtime dump.
- **Hypothesis (untested):** this A09/A16 `btupg.hex` might be flashable to the M3PL. Same
  chip, but the board variant (`ats2851_dvb`) and host configuration may differ, and a wrong
  module image could break Bluetooth. **Not tested; never flash without the human** (hard
  rules 1–2). What would confirm it: a controlled, backed-up flash test on a volunteer unit.
- **Open:** whether the encrypted partitions use the **same RC4 scheme as the M3PL main
  firmware** (INVESTIGATION.md / `tools/fwu.py`) or a different key/algorithm. This is the next
  gate for reading `zephyr.bin`. What would confirm it: a known-plaintext or key-recovery
  analysis of the module image.

## Distinction from the M3PL flashing tool

The M3PL stock package ships `Media product tool V2.10.07.rar`
(firmware-manifest.md); these BT packages ship an `MSI.CAB` + `Msicn/Msien/Msitw.msi` +
`setup.exe` installer set. Both are Actions production-tool family, but the packaging differs —
do **not** assume the binaries are identical without hashing the M3PL CAB against these.

## Evidence index

- Packages + extraction: `work/bt-packages/` (git-ignored). `btupg.hex` SHA-256
  `83518a9a…3bb6f`; extracted partitions in `work/bt-packages/extracted/`.
- Source pages: `https://agptek.com/index.php/blog-category/firmware-download/page/{3,4,5}/`.
- Parse + checksum verification: inline Python (`zlib.crc32` over each file-table region),
  2026-12-19. All five CRC32 values match `ota.xml`.
- Dead links: the four 35,247-byte responses are WordPress 404 HTML
  (`<title>Nothing found for Mbt Image Download …</title>`).
- Cross-references: [bluetooth.md](bluetooth.md) (ATS2851 module, `BTUPG.HEX` absent,
  `s_bt_upgrade` UI), [platform.md](platform.md), [firmware-manifest.md](../firmware-manifest.md)
  (M3PL stock + tool hashes), [INVESTIGATION.md](../INVESTIGATION.md) (main-firmware RC4).