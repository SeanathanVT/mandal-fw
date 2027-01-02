# Firmware map — what lives inside the M3PL firmware

Status: **draft** (2026-12-24). Maps the decrypted firmware contents to guide patching:
what each component is, what is patchable, what to preserve. Claims tagged
**Confirmed** (evidence) or **Hypothesis** (what would confirm it). Sources: the
decrypted stock `.fw` (SQLite body), two device LFI backups, and the RE notes in this
directory. Nothing here was executed on a device.

## Container and database

The stock `.fw` is an Actions FWU v3 container (ECIES session envelope + RC4 body). The
decrypted body is a **SQLite database**; `tools/fwu.py` decrypts it and nothing is written
back to disk. **Confirmed.**

### Tables

- **`FileTable`** (174 rows): every file, keyed by `Keyword` (the logical "partition")
  and `FileName`, blob in `File`.
- **`INF_*` / config tables** (~40 populated): static factory/build values — device name,
  LCD 128×160, sector size 1024, SDK `1.10`+`1.56`, USB IDs, `INF_USERDEFINED_ID_48`.
- **Spec tables** `FuncSpec` (55), `L130Spec` (92), `ExSymbol` (24): function/symbol
  metadata.
- Most other `INF_*` tables are empty (capabilities this device does not use).

### `FileTable` by `Keyword`

| Keyword | Files | Role |
|---|---|---|
| `FWIM` | 141 | firmware + config — becomes the LFI (`FWIMAGE.FW`) |
| `BREC` | 13 | boot-record drivers (`brecf644..655`, `cardbrec`) |
| `FWSC` | 13 | flash-storage drivers (`fwscf644..655`, `cardfwsc`) |
| `MBREC` | 1 | master boot record (`nandmbrc.bin`) |
| `HWSC` | 1 | NAND hardware storage controller |
| `ADFUS` | 1 | ADFU download loader |
| `NAND_ID` | 1 | NAND ID support table (`flash_id.bin`) |
| `PLOG` / `WELD` | 1 each | boot animation (`welcome.bin` / `welcome.res`) |
| `CFGF` | 1 | config backup (`configbk.bin`) |

### `FWIM` (141) by type

| Ext | Count | Bytes | Role |
|---|---|---|---|
| `.sty` | 21 | 25,951,258 | UI styles/themes |
| `.fon` | 3 | 11,730,944 | fonts |
| `.dic` | 1 | 5,088,608 | dictionary (`vhead.dic`) |
| `.ap` | 22 | 2,578,432 | application modules (ARM Thumb-2 code) |
| `.tbl` | 22 | 958,976 | language/codepage tables |
| `.bin` | 10 | 783,725 | kernel (`KER_*`) + `config.bin`, `ctsxx.bin`, … |
| `.drv` | 17 | 539,136 | drivers (audio, card, LCD, UI, FS, NAND, USB host) |
| `.$$$` | 4 | 524,288 | font tables |
| `.o` | 1 | 482,790 | English vocabulary list (not code) |
| `.al` | 17 | 396,288 | audio codecs (MP3/FLAC/APE/WAV/…) |
| `.mcg` | 14 | 163,978 | per-app config groups |
| `.txt` | 4 | 13,519 | `config.txt`, `legal.txt`, `m_type.txt`, `sn.txt` |
| `.spc` | 1 | 12,883 | `config.spc` (app/display config) |
| `.mp3` | 1 | 7,224 | `alarm1.mp3` |
| `.efx` | 1 | 256 | `record.efx` |
| `.cfg` | 1 | 79 | `fmtool.cfg` (factory REPLACE list) |
| `.ini` | 1 | 29 | `setting.ini` (language) |

## The config files are factory provisioning, not user data

Inspected the actual bytes. **Confirmed:**

- `sn.txt` = `SN487662000` — **already present in the stock `.fw`**, so it is a
  factory/batch value, not a per-unit serial. The device carries the same one.
- The USB serial number is not per-unit either. **Confirmed** (2027-01-02, `/sys/bus/usb/devices/*/serial` in normal mode): two players
  both report `CA4512482ADF0FEEEE`, which ends with the ID in the image header. Players cannot be told apart by it.
- `setting.ini` = `[LANG] CHI=19 / TRI=20 / END=2` — language default.
- `config.txt` — GBK button map ("//按钮参数 5 play 4 prev 6 next 10 vol …").
- `config.spc` — GBK app/display config.
- `ctsxx.bin`: 8051 firmware for the touch controller, as hex text. The player can write it to the chip at startup ([below](#touch-controller-firmware)).
- `*.mcg` — binary per-app config structures; all open with a literal `test` magic.

None of these are user-created data. User media (music/recordings) is **not** in the LFI —
it lives on the separate FAT volume and is not touched by a firmware flash. **Confirmed.**

**User settings are not written to the LFI either — proven by experiment (2026-12-24):**
a unit's date-format setting was changed (YYYY-MM-DD → MM-DD-YYYY), the device power-cycled
(ADFU session), and the LFI re-dumped (`work/2026-12-24T13-48-44/`). The dump is
**byte-identical** to the pre-change backup (sha256 `7bd8be19…908`, all 96,213 sectors).
The LFI is factory software + factory provisioning only; user state lives elsewhere
(outside the dumped LFI extent). **Confirmed.** **Hypothesis:** it is in the 12 MB settings area that a
[USB write clears](adfu-dump-design.md#what-a-write-does), because a flash resets the settings. A dump of that area before and
after a change would confirm it.

## Device comparisons

### Two-device backup: 1:1 content match

Two **separate** M3PL units were dumped (2026-12-23 and 2026-12-24; human-confirmed
distinct devices). Comparing the two LFI backups with names normalized and bodies
padded to 512 B: **141 files each, 141 common, 0 content-differing, 0 set mismatches.**
The raw images are also byte-identical (sha256 `7bd8be19…908`, 96,213 sectors).
**Confirmed.**

### Stock vs device: 129 identical, 12 differ

Stock `.fw` FWIM set vs a device LFI (content, padding normalized): **129 files
content-identical; 12 differ** — all factory provisioning: `bt.mcg`, `config.ap`,
`config.bin`, `config.txt`, `ctsxx.bin`, `ebook.mcg`, `music.mcg`, `picture.mcg`,
`record.mcg`, `setting.mcg`, `study.mcg`, `tools.mcg`. **Confirmed.**
`config.ap` holds the startup code that updates the touch controller.

### Touch controller firmware

**Flash only images built from the unit's own backup (`--from-device`).** The stock package can replace the touch
controller's firmware with an older one.

**Confirmed** (`config.ap`, stock and device builds; `ctsxx.bin`; `config.txt`):

- `manager.ap` starts `config.ap` (`0x1e03752a`). Its startup code (`0x180210da`) calls the touch update at `0x180e1000`.
- The update runs when `SETTING_SARTUP_TP_UPDATE` is 1, which it is in the stock package and on the units.
- It reads the version at offset `0x400` of `ctsxx.bin` ("fw_ver_in_bin") and the version in the chip ("fw_ver_in_tp"). If
  they **differ**, it writes the file to the chip. An older file is not refused.
- The versions differ: `0x0103` in the stock package, `0x0107` on both dumped units. The two builds of `config.ap` also use different
  commands to write the chip. No published package (20240411 to 20250704) contains the units' version.

**Hypothesis:** the older firmware, or the older write commands, would leave the touch controls dead. The player has then no
way to start another upgrade from its menu. Only flashing the stock package would show it, so do not try.

## Patchability map

1. **Patchable, data-only:** `alarm1.mp3`, `setting.ini`, `*.txt`, `*.tbl` (language),
   `*.sty` (theme), `*.mcg` (config structures).
2. **Patchable, needs RE:** the 22 `.ap` code modules (ARM Thumb-2).
3. **Must be preserved:** the 12 factory-provisioning files differ between the device and
   the stock baseline. An image for flashing must keep them (`--from-device`), because they
   include the [touch controller firmware](#touch-controller-firmware). User data is not in the LFI.
4. **Not reachable via the updater path:** boot animation (`PLOG`/`WELD`), device name
   (`INF_DEVICE_NAME_32`, DB-only), BT module (`BTUPG.HEX`, not in the package).

## Open questions

- ~~Does the device write user-modifiable state into the LFI at runtime?~~ **Resolved
  2026-12-24: no.** Setting-change experiment: date format changed, power-cycled,
  re-dumped — byte-identical to the pre-change backup (see above). A flash
  resets the settings all the same ([recovery.md](../recovery.md#6-result-of-the-human-test)).
- **What exactly differs in the 12 files?** They are factory provisioning, but the precise
  deltas (especially `config.ap` at equal size) are unmapped.