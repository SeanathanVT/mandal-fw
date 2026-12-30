# Bluetooth stack

Exhaustive map of the AGPTEK M3PL Bluetooth stack, with an AVRCP analysis and a
feasibility verdict on enabling richer AVRCP metadata (Koensayr-style). Every claim
is tagged **Confirmed** (with evidence) or **Hypothesis** (with what would confirm it).

Date: 2026-12-19. Firmware analyzed: `AGPTEK-M3PL(20250704)` (hashes in
[firmware-manifest.md](../firmware-manifest.md)). Tooling: Ghidra via REA
([rea.md](rea.md)); decompilation output under `work/probe/rea-out-bt*` (git-ignored).

---

## TL;DR

The M3PL is a **two-chip** Bluetooth design:

- **Main SoC** (`us215a` / ATJ2157-class, ARM Thumb-2): runs the application, the music
  player, the BT **UI**, and a thin BT **host engine**. It does **not** run any BT radio
  profile stack.
- **BT module** (Actions **ATS2851**, a separate Bluetooth audio SoC): runs the actual BT
  stack (A2DP / AVRCP / HFP). It is attached over **UART @ 115200** and is controlled by a
  small packet protocol. Its firmware (`BTUPG.HEX`) is **not** in the package. The sibling
  A09/A16 image for the same chip decrypts offline
  ([bt-upgrade-format.md](bt-upgrade-format.md#partition-cipher)).

**AVRCP:** the stock host **does** send track title, artist, album, genre, total time and
elapsed time to the module (commands `0x31` and `0x32`, see
[Track metadata path](#track-metadata-path)). In the A09/A16 module image, the handlers for
both commands write a log line and discard the data, and the AVRCP Target never answers
`GetElementAttributes` (PDU `0x20`). The M3PL's own module image has not been seen; the field
test (no metadata on a Bluetooth speaker) is consistent with the same behaviour.

**Feasibility of enabling AVRCP metadata:** not possible with a host-only patch. The missing
piece is in the module firmware. A module patch for the A09/A16 image runs on a spare
unit, and a Bluetooth speaker shows its title and artist (2026-12-29). The M3PL's own module image has no backup; it can
only be read through the board ([module-recovery.md](module-recovery.md)). Design and gates:
[avrcp-module-patch.md](avrcp-module-patch.md).

---

## Architecture: two chips, one UART

**Confirmed.** The Bluetooth function is split across two processors:

1. The main application SoC (`us215a`, see [platform.md](platform.md)) contains the BT UI
   (`bt.ap`) and the BT host engine (`btengine.ap`). Both are `.ap` modules decoded as ARM
   Thumb-2 (see [module-re.md](module-re.md)).
2. A separate **Actions ATS2851** Bluetooth audio SoC contains the radio stack. The engine
   detects it by matching a received name against the literal string `"ATS2851"`
   (`FUN_0010ed84`, 8-byte compare at `work/probe/rea-out-btengine/functions/0x10ed84.c:171`;
   a match sets a module-type flag to 1).

Evidence that the profile stack is **not** host-side:

- A vocabulary sweep for `avrcp`/`a2dp`/`hfp`/`sdp`/`l2cap`/`rfcomm`/`get_element`/
  `get_track`/`now_playing`/`metadata` across all 174 extracted
  files finds `avrcp` **only** in `config.txt` (a feature flag), `a2dp` only in `config.txt`
  and one `bt.ap` log string (`a2dp in inquiry!`), and the `hfp`/`sdp` hits are binary false
  positives (zero-filled boot-record data and font glyphs). No host code implements a
  profile.
- `btengine.ap` sends connection, volume, inquiry, config and track-info commands (see
  [Host engine](#host-engine-btengineap)). It builds no A2DP or AVRCP packets.
- The config enables a **BT module upgrade** from a file (`CFG_POWERON_BT_UPGRADE_SUPPORT
  = 1`), and the firmware references the module firmware filename `BTUPG.HEX` — but that
  file is **not** in the package (see [Module side](#module-side-ats2851)).

**Hypothesis:** the ATS2851 is a drop-in "BT audio transmitter" companion to the main SoC.
What would confirm it: a board photo (declined) or Actions' ATS2851 datasheet showing the
host↔module UART/I2S pinout.

---

## BT file inventory

**Confirmed.** All Bluetooth-related files in the firmware package (under `FWIM/`):

| File | Size | Role |
|------|------|------|
| `bt.ap` | 81,920 B | BT **UI app** — message-passing state machine for pairing/connect/device-list/upgrade |
| `btengine.ap` | 37,888 B | BT **host engine** — UART controller to the ATS2851 module |
| `bt.mcg` | 2,089 B | BT UI control/layout resource |
| `bt_BQB.mcg` | 2,271 B | BT UI resource (BQB variant) |
| `bt.sty` | 1,269,468 B | BT UI **style/screen** definitions |

`BTUPG.HEX` (the ATS2851 module firmware) is **referenced but absent** — see
[Module side](#module-side-ats2851).

Decompilation: `bt.ap` → 110 functions (106 internal + 4 external), Ghidra base `0x10D800`,
entry `0x110000`, sha256 `13f14658…`. `btengine.ap` → 32 functions, base `0x10C000`, entry
`0x10e800`, sha256 `cc5e970c…`. Output under `work/probe/rea-out-bt/` and
`work/probe/rea-out-btengine/` (git-ignored).

---

## Host engine (`btengine.ap`)

**Confirmed.** `btengine.ap` is a **UART host controller** for the ATS2851 module. It is not
a BT stack. Its responsibilities, from the decompilation:

- **256-byte ring buffer** for TX/RX (`FUN_0010f4a8`; wrap at `0x100`).
- **10-slot device table** (stride `0x28` = 40 bytes): state + type + 30-byte name + 6-byte
  BT address (`FUN_0010f520` adds a slot, `FUN_0010f5a4`/`FUN_0010f7bc` manage it).
- **Module-type detection:** matches a received 8-byte name against `"ATS2851"`
  (`FUN_0010ed84:171`).
- **AVRCP absolute-volume mapping:** `FUN_001121b4` converts the device's 32-step volume
  (0–31) to the AVRCP absolute-volume range (0–127):
  `param_1 < 31 ? ((param_1 << 7) / 31) & 0xff : 0x7f`.
- **BT-address formatting:** hex-nibble formatting with `:` separators for display.
- **Event pump / OS dispatch:** `FUN_0010f6f4` / `FUN_0010f70a` issue `software_interrupt`
  (SVC) traps — the same OS syscall blob seen in the cross-device diff
  ([module-re.md](module-re.md)). These carry messages to the module driver, not raw UART.

**Host↔module packet protocol** (**Confirmed**, from `FUN_00113280`, the RX validator and raw
disassembly of the TX builders):

- Packet: `AA | len_hi | len_lo | cmd | payload | checksum`. The length counts `cmd` plus the
  payload, and `checksum = -(sum of every byte after AA)`. Command `0x32` (u16 payload) is
  7 bytes in total; other commands vary in length.
- RX validates packet length `< 0x2e` and the checksum.
- **RX commands** (dispatch in `FUN_0010ed84`): `0x05` (inquiry result: name + address), `0x06`
  (module name/version, sets `bt_module_type`), `0x20`-`0x22`, `0x23`/`0x24` (connect states),
  `0x25`/`0x26` (volume/status byte), `0x29` (disconnect), `0x2a` (device discovery),
  `0x2b`/`0x2c`/`0x30`/`0x31`/`0x32` (states), `0x27`/`0x28`/`0x2d`/`0x2e`/`0x2f`
  (reserved/empty).
- **TX commands:** `0x00`-`0x06`, commands in the range `0x20`-`0x32` including `0x25`/`0x26`
  (get/set absolute volume), `0x31` (track info), `0x32` (elapsed time), and `0x7f` (baud rate).

The Ghidra decompilation under `rea-out-btengine/` covers 2,674 of the module's 37,888 bytes.
The banked code, which holds the track-info sender, is absent from it.

### Track metadata path

How the player gets the tags from the file: [player-metadata.md](player-metadata.md).

**Confirmed** (raw Thumb-2 disassembly, firmware 20250704):

1. `mengine.ap` (base `0x10e000`) copies four tag strings into a shared buffer at `0x304e00`
   (`0x115888`), then posts message `0x332b` to the BT engine with the total time in seconds
   (`0x115968`).
2. `btengine.ap` routes `0x332b` (dispatcher at file offset `0x682a`) to the handler at file
   offset `0x782c`, which calls the sender at file offset `0x719c`.
3. The sender issues command `0x31` once per field and tries each up to three times:

| Sub-ID | Payload | Size |
|---|---|---|
| `0` | start | - |
| `1` | total time, seconds | u16 |
| `2` | title | 72 B |
| `3` | album | 52 B |
| `4` | genre | 20 B |
| `5` | artist | 52 B |
| `0xff` | end | - |

All four published M3PL versions (20240411, 20240621, 20240812, 20250704) contain the seven
`0x31` builders and the shared-buffer reference in `mengine.ap`.

Engine strings (verbatim, `strings` over `btengine.ap`): `bt_module_type`, `ATS2851`,
`nand.drv`, `[exit_succ]`, `rmt vol:`, `get_config`, `set_config`, `send_finish`. The
`rmt vol:` / `get_config` / `set_config` / `send_finish` strings are referenced via
PC-relative `ADR`+`BL` that Ghidra folded, so they are live (log/config/protocol calls),
but none names a track field.

**Confirmed:** the host engine speaks a control protocol (connect/disconnect/inquiry/
volume/config/track info). It contains **no** A2DP/AVRCP/HFP profile logic.

---

## Host UI app (`bt.ap`)

**Confirmed.** `bt.ap` is the Bluetooth **settings/pairing UI**, a message-passing state
machine (module tags `0x12` / `0x1d`, message codes `0x15` / `0x201` / `0x208` / `0x209` /
`0x3313`). It handles BT event codes `0x8001`, `0x8006`, `0x8010`–`0x8018`, `0x8023`,
`0x802b`, `0x802c`, `0x8201`, `0x8203`–`0x8205`, `0x861f` and drives the screens defined in
`bt.sty`. Import thunks: `thunk_FUN_00110124/0011013a/001100d4/00110094`.

Its only A2DP-related artifact is the log string `a2dp in inquiry!` (bt.ap offset `0x5270`),
emitted during an inquiry scan. There is **no** metadata handling.

---

## BT UI resources (`bt.sty`, `bt.mcg`)

**Confirmed.** `bt.sty` defines the BT screens. Its string set covers **connection
management only**:

- `s_bt_on` / `s_bt_off`, `s_bt_connect` / `s_bt_connecting` / `s_bt_connected` /
  `s_bt_connected_fail` / `s_bt_disconnected` / `s_bt_unconnected` / `s_bt_in_connecting` /
  `s_bt_waiting`
- `s_bt_pair` / `s_bt_dispaired`, `s_bt_name`, `s_bt_nodevice`, `s_bt_devicelist` /
  `s_bt_devlist_full`, `s_bt_search` / `s_bt_searched` / `s_bt_searching`
- `s_bt_upgrade` / `s_bt_upgrade_ok` / `s_bt_upgrade_fail`, `s_select_file_upgrade`
- `s_bt_eut_test` / `s_bt_rf_test` / `s_bt_test` (manufacturing tests), `s_bt_control`

**There is no track/metadata/now-playing display** in the BT UI. The shared `common.sty`
defines `s_now_playing` and `s_btplay_file_no_support`, but these belong to the **local**
music player (ID3 display), not to a BT source. The music player reads **local** ID3 tags
(`TIT2`/`TPE1`/`TALB`/`TRCK`) in `music.ap`; there is no BT-audio-input path.

`config.spc` lists BT as desktop app #11 in `DISP_EN=desktop ap array`. The `BTSTACK_*`
config keys are **not** compiled into `config.bin`/`config.spc` — they configure the BT
module (verified: no `BTSTACK` text in either compiled config).

---

## Configuration (`config.txt`)

**Confirmed** (verbatim, GBK comments decoded; `work/probe/extracted/FWIM/config.txt`
lines 176–196):

```
BTSTACK_DEVICE_NAME             = "us215a蓝牙发射机";   // 经典蓝牙设备名称，最大30字节
BTSTACK_DEVICE_ADDR_BYTE05      = 0;      // 设备地址高3字节，低3字节一般在量产时决定 0X00e04c
BTSTACK_DEVICE_ADDR_BYTE04      = 224;
BTSTACK_DEVICE_ADDR_BYTE03      = 76;
BTSTACK_LINKKEY_MISS_REJECT     = 0;      // 回连时，倘若手机取消配对了，则停止连接
BTSTACK_AVRCP_VOLUME_SYNC       = 1;      // 是否支持AVRCP音量同步功能
BTSTACK_SUPPORT_A2DP            = 1;      // 支持a2dp: 0-不支持, 1-支持
BTSTACK_FIX_PIN_CODE            = "0000"; // 最大15字符
BTSTACK_OUTPUT_POWER_VALUE      = 7;      // 蓝牙控制器发射功率
BTSTACK_ENABLE_AUTO_CONNECT     = 1;      // 支持自动回连
BTSTACK_AUTO_CONNECT_COUNT_TIMEOUT = 8;
BTSTACK_AUTO_CONNECT_COUNT_STARTUP = 5;
BTSTACK_AUTO_CONNECT_COUNT_MODE    = 5;
BTSTACK_AUTO_CONNECT_INTERVAL   = 46;     // 单位0.5秒
BTMODULE_DEFAULT_BAUDRATE       = 6;      // 默认波特率; 6 为115200
CFG_POWERON_BT_UPGRADE_SUPPORT  = 1;      // 支持开机自动升级蓝牙模组
CFG_POWERON_BT_UPGRADE_MODE     = 0;      // 0-非产线模式，升级后删除升级文件
```

Readings:

- **`BTSTACK_DEVICE_NAME = "us215a蓝牙发射机"`** = "us215a **Bluetooth Transmitter**". The
  device names itself a transmitter → it operates as an **A2DP source** (sends its audio to
  BT headphones/speakers). **Confirmed** (name is in the config); the source-role reading is
  a direct consequence of the name. The ATS2851 hardware is SRC/SNK-capable, but this
  firmware names/configures it as a transmitter.
- **`BTSTACK_AVRCP_VOLUME_SYNC = 1`**: AVRCP absolute-volume ("volume sync") is the **only**
  AVRCP feature enabled. This is the engine's `rmt vol:` + `FUN_001121b4` mapping.
- **`BTMODULE_DEFAULT_BAUDRATE = 6`** = 115200 UART — the host↔module link speed.
- **`CFG_POWERON_BT_UPGRADE_SUPPORT = 1`**: the device can upgrade the BT module from a file
  at power-on (mode 0: delete the upgrade file afterwards).
- **Where the player looks for the file.** **Confirmed** (`bt.ap` file offset `0x6606`, build 20250704):
  the menu upgrade opens `BTUPG.HEX` in the root of the internal storage first, then on the microSD
  card, unless a storage is already selected.
- **The file is removed only after success.** **Confirmed** (`fwupdate.AP` `0x4212`-`0x4290`): only the
  success branch reaches the file call that takes the upgrade file's name, and power-on production mode
  skips it. **Hypothesis:** that call (number 8) is delete, as the config comment says; a flash would show it.
- **Power-on upgrade.** **Confirmed** (`fwupdate.AP` `0x3800`): the upgrade app has a separate mode
  (`0xe`) that matches it. **Hypothesis:** a `BTUPG.HEX` on the player starts by itself at power-on. The code
  that starts this mode was not found.
- `BTSTACK_SUPPORT_A2DP = 1`, auto-reconnect enabled, fixed PIN `"0000"`, partial BT MAC
  (`0x00e04c` high bytes; low bytes set at manufacture).

---

## Module side (ATS2851)

**Confirmed (in firmware):** the module is an **Actions ATS2851** (engine name match,
above). The module firmware filename is **`BTUPG.HEX`** (referenced in the firmware's
strings; `s_bt_upgrade` / `s_select_file_upgrade` UI strings exist for flashing it).

**Confirmed (in firmware):** `BTUPG.HEX` is **not** present in the firmware package. A
`find` for `*.hex` / `*btupg*` / `*bt*.bin` across the extracted tree returns nothing. The
module firmware is shipped separately (or provisioned at manufacture), not in the user-facing
update package.

**Confirmed (vendor spec — external sources, not verified in this firmware):** the ATS2851
is a Bluetooth audio SoC with:

- **A2DP V1.3.2** SRC/SNK
- **AVRCP V1.6.2** TG/CT
- **HFP V1.8** HF
- Dual headset connections
- RISC 32-bit core @ ~234 MHz, Bluetooth LMP version 0x0c (5.3), company ID `0x03e0`
  (Actions Technology Co., Ltd.)

Sources: oemdrivers.com ATS2851 page; antoniovazquezblanco
`Bluetooth-Controllers-Reversing/Chip/Actions_ATS2851.md`; actions-semi.com. These describe
the **chip's capability**, not necessarily what this firmware build enables. Treat the
version numbers as **vendor-spec Confirmed** but **device-unverified** (the device firmware
that would prove them, `BTUPG.HEX`, is absent). The A09/A16 image advertises A2DP 1.3, AVRCP 1.6
and HFP 1.7 in its SDP records. It also [connects as a phone](avrcp-gaps.md#phone-headset-and-bluetooth-speaker-roles), which the patch stops.

**Confirmed (vendor spec):** the Actions
[Wireless Transmitter table](https://www.actionstech.com/index.php?id=3575&siteId=4) (fetched
2026-12-26) lists the ATS2851 with a 32-bit RISC core at 234 MHz, 203 KB RAM, 16 Mbit (2 MiB) SPI
NOR flash, Bluetooth 5.4, 1T2R, USB 2.0 full speed, two UARTs and a QFN32 (4×4 mm) package. The
flash size matches the two-slot layout in the A09/A16 `param.bin`
([avrcp-module-patch.md](avrcp-module-patch.md#backup-and-recovery-2026-12-25)).

**Hypothesis:** the ATS2851 in this unit runs a stock Actions reference firmware that
enables A2DP source + AVRCP TG + absolute volume, matching `config.txt`. What would confirm
it: obtaining and inspecting `BTUPG.HEX`, or a runtime query of the connected module.

---

## AVRCP analysis

- **Where AVRCP runs:** in the ATS2851 module. The host has no AVRCP code. **Confirmed**
  (vocabulary sweep, engine command surface).
- **Roles:** as an A2DP source, the M3PL is the AVRCP **Target** (TG) and the headphone or
  speaker is the **Controller** (CT). **Confirmed** (captures and the `avrcp-debug` log, 2026-12-29): a Bluetooth speaker sends the player its requests.
- **Host side:** track info and elapsed time are sent to the module, and absolute volume is
  synchronised (`BTSTACK_AVRCP_VOLUME_SYNC = 1`; 0-31 mapped to 0-127). **Confirmed.**
- **Module side, A09/A16 image (7.7.0_2211110908):** **Confirmed** by disassembly of the
  decrypted `zephyr.bin`:
  - The handlers for `0x31` (`0xbf012b34`) and `0x32` (`0xbf012b58`) log `cmd: music id3 share!`
    and `cmd: music time share!`, then return. Nothing is stored.
  - The AVRCP vendor-dependent handler (`0xbf04c2b4`) answers only GetCapabilities (`0x10`),
    GetPlayStatus (`0x30`), RegisterNotification (`0x31`) and SetAbsoluteVolume (`0x50`) as a
    Target. GetElementAttributes (`0x20`) returns without sending a response.
  - The AVRCP Target SDP record (`0xbf0b0040`) sets SupportedFeatures to `0x0002` (category 2,
    monitor/amplifier). The category 1 (player/recorder) bit is clear, so a Controller may not
    ask for track data at all.
- **Module side, M3PL:**
  - **Confirmed** (`btmon` capture, 2026-12-25): the module names itself `ZS285AH_TARNS`. As a
    Target it reports two supported events, `PlaybackStatusChanged` (`0x01`) and `VolumeChanged`
    (`0x0d`). `TrackChanged` (`0x02`) is absent.
  - **Hypothesis:** it does not answer GetElementAttributes (`0x20`), like the A09/A16 image. The
    Linux host never sent `0x20`, so the capture does not show the reply. Sending `0x20` directly
    to the module would confirm it.
  - **Hypothesis (strong):** its firmware is from the same Actions project as the A09/A16 image.
    That image's `zephyr.bin` contains build paths under `project/zs285ah/`, but not the full name
    `ZS285AH_TARNS`. Reading the module's version code (`0x06` sub-type `3`) would test it.
  - **Confirmed** (SDP query of the spare unit, 2026-12-29): the module's eight service records match the
    A09/A16 image's apart from the record handles, which were not compared. Six are stored there as they
    are. The other two contain four values that the image writes at startup (`0xbf05b67c`, `0xbf05b6f8`):
    HID subclass `0xc0` and Device ID `10D6:B009`, source 2. The AVRCP Target record has SupportedFeatures
    `0x0002`. This does not show that the two builds are the same.

---

## Feasibility of enabling AVRCP metadata

**Verdict:** not possible with a host-only patch. A module patch works on a spare unit
([avrcp-module-patch.md](avrcp-module-patch.md)).

Koensayr patches the Innioasis Y1's MediaTek stack, which runs on the host
([koensayr-notes.md](../koensayr-notes.md)). On the M3PL the host already does its part, and the
gap is in the module:

1. **Patch the module.** The A09/A16 image decrypts, disassembles as MIPS32/MIPS16e and
   re-encrypts with public data, and the patch is built and checked offline. It runs on the
   spare unit. The original module firmware has no backup
   ([module-recovery.md](module-recovery.md)). Design and gates:
   [avrcp-module-patch.md](avrcp-module-patch.md).
2. **Install a newer stock module image that answers `0x20`.** None has been found.
3. **Make the device a Controller that shows a phone's metadata.** Out of scope: the device is
   a transmitter and the UI has no screen for it.

**Field test (human, 2026-12-19).** The stock M3PL was paired to a Bluetooth speaker, an independently
verified AVRCP 1.6 controller that displays metadata from phones and a
Koensayr-patched Y1. Properly tagged tracks played with audio working, and the Bluetooth speaker displayed
**no** track metadata ([avrcp-metadata-test.md](avrcp-metadata-test.md)).

**PDU capture (human, 2026-12-25).** With audio streaming to a Fedora 45 host, the module did not
offer `TrackChanged`, and the host never sent `0x20`
([avrcp-metadata-test.md](avrcp-metadata-test.md)).

---

## Public references for the module firmware (web survey, 2026-12-19)

Searched the public web for `BTUPG.HEX` / Actions module-firmware references.

- **Confirmed (public):** the `BTUPG.HEX` filename and the SD-card upgrade mechanism are
  documented for a sibling Actions device: kilicdev/actions_flash `RE_NOTES.md`
  (US212D / ATJ2127 host + **Beken** BK3266 module) — `BT.AP` contains the upgrade routine
  `s_bt_upgrade`, which searches for `BTUPG.HEX` on the SD card via `card.drv`. Same
  host-side upgrade family as this firmware's `fwupdate.AP` entries and `s_bt_upgrade`
  strings. Different module vendor, so that file's contents do not transfer to the M3PL.
- **Confirmed (public):** AGPTEK ships standalone module-firmware packages for some models —
  "A61 Bluetooth Upgrade" and "A17 Bluetooth Upgrade" (verified on the agptek.com blog
  pages; .rar downloads on hommiehk.com), plus an A09X one per search results. Module
  firmware for Actions-based AGPTEK players exists in the wild — for those models.
- **Confirmed (public):** no module package has ever been published for the M3PL. The M3PL
  blog page lists only main firmware upgrades (latest 2025-07-04). For the M3PL the module
  firmware is not a public download.
- **Confirmed (public):** community members actively work on AGPTEK module firmware:
  r/DigitalAudioPlayer thread `1qi3nba` (Feb 2026) — u/Urch1n36, "working on the AGPTEK
  devices and firmware", shared a Bluetooth firmware .rar for an A19/A16-class player
  ("same chip", cross-flashable per comments); the file had been removed from AGPTEK's
  servers. Module files circulate in the community, but for other models.
- **Confirmed (public):** the ATS2851 is documented in the Linux world, but only via the
  USB-HCI dongle path: mainline `BTUSB_ACTIONS_SEMI` driver (VID `10d7`, PID `b012`,
  commit `5d44f76fab08`), the Bluetooth-Controllers-Reversing chip page (RISC-32 @ 234 MHz,
  vendor cmds `0xfc04/0c/0d/0f` all "unknown"), and active ATS2851 bonding work on the BT
  mailing list (2026). None of this is the M3PL's UART host protocol.
- **Confirmed (public):** Rockbox runs on some AGPTEK players (rockbox.org lists the
  AGPTEK H3 among supported devices; r/rockbox thread `1sjszwp`, Apr 2026, installs via
  RB Utility + `update.upt` on the SD card, model unnamed in-thread). The M3PL is not a
  Rockbox target — consistent with its Cortex-M-class main SoC (platform.md); the "M3" in
  Rockbox's device list is the iAudio M3/M3L, a different device.

**Net:** the filename, the upgrade mechanism, and sibling-device module files are public;
the M3PL's own `BTUPG.HEX` is not. Acquisition remains limited to AGPTEK or community
contact (requires the human's approval per the hard rules).

**Follow-up (2026-12-19):** the surviving sibling packages (A09/A16) were downloaded and
parsed. The module firmware is an **AOTA container** for the **same ATS2851 chip**, running
**Zephyr RTOS** — the container format and a real sample are now in hand even though the
M3PL's own file is not. Full analysis: [bt-upgrade-format.md](bt-upgrade-format.md).

---

## The ATS2851 in the wild (2026-12-25 survey)

Web survey of public uses of the ATS2851, looking for a documented interface or an AVRCP
implementation that applies to the M3PL. **Verdict:** AVRCP implementations for the chip and its
close relatives are public, but none found answers GetElementAttributes as a Target.

### Context 1 — USB Bluetooth dongles (host runs the stack)

**Confirmed (public):** the ATS2851 ships as a plain USB Bluetooth adapter in retail dongles:
UGREEN CM591 (`10d7:b012`, rev `88.91`, the most-documented unit), UniStar ATS2851, Baseus BA07.
Linux binds these through the in-tree `btusb` driver under the `BTUSB_ACTIONS_SEMI` quirk
(`USB_DEVICE(0x10d7, 0xb012)` in `drivers/bluetooth/btusb.c`); the **host** (BlueZ) then runs the
entire profile stack, AVRCP included. Support is quirk-heavy and still being fixed on the
linux-bluetooth mailing list into 2026 (broken erroneous-data-reporting, read-key-length,
LL-privacy, extended-create-connection, write-auth-payload-timeout, SSP dedicated-bonding stall).
Sources: torvalds/linux `btusb.c`, spinics.net linux-bluetooth patches,
daoge88/ats2851-linux-pairing-fix, antoniovazquezblanco `Bluetooth-Controllers-Reversing` dongle page.

**Why it does not transfer:** here the chip is a *radio + HCI transport*; the OS on the other end
of the USB cable owns A2DP/AVRCP and serves metadata from *its* media. The M3PL has no USB
Bluetooth adapter — its BT is the UART companion module below — so there is no host stack to
borrow. Different product, different division of labour.

### Context 2 — companion BT modules in audio players/transmitters (chip runs the stack)

**Confirmed (public):** the same chip is the BT companion in the AGPTEK A02/A09/A16/A19 family and
the M3PL, running its own stack (**Zephyr**) behind the UART host protocol mapped above. This is
the M3PL's context. The sibling-device module files that circulate (A09/A16 `btupg.hex`) are
this same chip, and their AVRCP Target is described in [AVRCP analysis](#avrcp-analysis).

### Public SDK and Zephyr code

**Confirmed (public):**

- `Betonchero/zephyr-ats2853p2` (commit `3816894bbdae`) publishes an Actions SDK for the related
  ATS2853P2, including a MIPS `libbt_stack.a`. Its `avrcp.o` handles the same Target PDUs as the
  A09/A16 image, without `0x20`.
- `scottmconway/ats2833-and-family-firmware-tools` (commit `b070989c1fd1`) publishes the image
  cipher for this chip family ([bt-upgrade-format.md](bt-upgrade-format.md#partition-cipher)).
- Upstream Zephyr's Classic AVRCP API has a Target `get_element_attrs` callback
  (`include/zephyr/bluetooth/classic/avrcp.h`). It is a reference for the response format, not a
  drop-in: the module runs an Actions fork with its own stack.

### The chip's core is MIPS

**Confirmed:** the A09/A16 `mbrec.bin` and `zephyr.bin` decode as **MIPS32** startup code (CP0
setup at `0xbf000030`) with a **MIPS16e** body, little-endian, loaded at `0xbf000000`. The vendor
table lists only "32bits RISC @ 234 MHz" (actionstech.com "Wireless Transmitter" spec table). GNU
binutils for MIPS disassembles it (`objdump -m mips:16 -EL`). An ARM toolchain does not apply.

### The one documented interface: a paywalled UART protocol guide

**Confirmed (public, paywalled):** a vendor document
`actions_uart_programming_guide_ATS_2851_C11_for_BTMP3_77743f_REL_V1.0.01.pdf` (45 pp.) documents
the serial protocol between an Actions BT module's upper-layer application and the module, i.e.
exactly the host↔module link. It is behind a CSDN download paywall and scoped to a "BTMP3"
product. Its contents have not been read, so whether it documents `0x31` and `0x32` is
**unverified**.

**Net:** no public ATS2851 firmware that serves track metadata as an AVRCP Target was found. The
pieces needed to build one (cipher, disassembler, related SDK, reference handler) are public.

---

## Open questions

- ~~Module firmware version on the actual unit~~ **Resolved 2026-12-29:** `0x10101` on the spare unit
  ([avrcp-module-patch.md](avrcp-module-patch.md#gates-before-any-flash), gate 1). The module's name is `ZS285AH_TARNS`.
- ~~AVRCP version on the actual unit~~ **Resolved 2026-12-29:** its SDP records advertise 1.6, like the A09/A16
  image. The vendor spec says 1.6.2.
- **Does the module answer `0x20`?** Unknown. No Controller has been seen sending it.
- **Whether `BTUPG.HEX` is obtainable** — open; web survey 2026-12-19 found no public M3PL
  copy (see Public references above). Would need AGPTEK/community contact (requires the
  human's approval per the hard rules).
- **Exact ATS2851 core + host↔module physical layer (UART pinout / I2S audio path)** — board
  inspection declined; remains Hypothesis.

---

## Evidence index

- `work/probe/extracted/FWIM/config.txt` lines 176–196 — BT feature flags (verbatim above).
- `work/probe/rea-out-btengine/functions/0x10ed84.c` — ATS2851 name match (:171), command
  dispatch (0x05, 0x23–0x32).
- `work/probe/rea-out-btengine/functions/0x1121b4.c` — volume 0–31 → 0–127 mapping.
- `work/probe/rea-out-btengine/functions/0x113280.c` — command `0x32` packet + checksum.
- `btengine.ap` file offsets `0x682a`, `0x782c`, `0x719c`; `mengine.ap` (sha256 `bcd1295b2563…`)
  `0x115888`, `0x115968`: track metadata path.
- Decrypted A09/A16 `zephyr.bin` (sha256 `905ba025…`): command switch table `0xbf011500`, handlers
  `0xbf012b34`/`0xbf012b58`, AVRCP handler `0xbf04c2b4`, SDP Target record `0xbf0b0040`.
- `work/probe/rea-out-btengine/functions/0x10f520.c` — 10-slot device table.
- `work/probe/rea-out-bt/functions/*.c` — `bt.ap` UI state machine (110 functions).
- `strings` over `btengine.ap` — `ATS2851`, `rmt vol:`, `get_config`, `set_config`,
  `send_finish`, `bt_module_type`.
- `strings` over `bt.sty` / `common.sty` / `music.ap` — UI vocabulary (no metadata display;
  local ID3 only).
- Vocabulary sweep across all 174 extracted files — `avrcp` only in `config.txt`; no profile
  stack host-side.
- Vendor spec: oemdrivers.com, antoniovazquezblanco `Bluetooth-Controllers-Reversing`
  (`Actions_ATS2851.md`), actions-semi.com — ATS2851 A2DP/AVRCP/HFP versions.