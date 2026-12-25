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
  small packet protocol. Its firmware (`BTUPG.HEX`) is **not** in the package and is
  closed.

**AVRCP:** the ATS2851 hardware is **AVRCP V1.6.2 TG/CT** capable (vendor spec), which
includes the metadata/browsing commands. But this firmware uses AVRCP for **absolute volume
only** (`BTSTACK_AVRCP_VOLUME_SYNC = 1`). There is **no track-metadata code, command, or
display anywhere in the patchable host firmware.**

**Feasibility of enabling AVRCP metadata (Koensayr-style): not viable on the patchable
surface.** Unlike Koensayr's Y1 (MediaTek BT stack lives host-side in the APK and is
patchable), here the AVRCP stack lives in the closed, non-bundled ATS2851 module. The host
has no AVRCP code to patch, and the host↔module protocol has no metadata channel. Details
and options in [Feasibility](#feasibility-of-enabling-avrcp-metadata).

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
  `get_track`/`now_playing`/`metadata`/`title`/`artist`/`album` across all 174 extracted
  files finds `avrcp` **only** in `config.txt` (a feature flag), `a2dp` only in `config.txt`
  and one `bt.ap` log string (`a2dp in inquiry!`), and the `hfp`/`sdp` hits are binary false
  positives (zero-filled boot-record data and font glyphs). No host code implements a
  profile.
- `btengine.ap`'s entire command surface is connection/volume/inquiry/config (see
  [Host engine](#host-engine-btengineap)); it carries no profile payloads.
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

**Host↔module packet protocol** (Confirmed, from `FUN_00113280` and the RX validator):

- A command packet is **7 bytes**: `[ b0, 0, type=3, cmd, payload_hi, payload_lo, checksum ]`
  where `checksum = -(sum of bytes 1..5)` (two's complement). `FUN_00113280` builds cmd
  `0x32` with a u16 payload this way.
- RX validates packet length `< 0x2e` and the checksum.
- **Command set** (from the dispatch in `FUN_0010ed84`): `0x05` (inquiry result: name +
  address), `0x23`/`0x24` (connect states), `0x25`/`0x26` (volume/status byte), `0x29`
  (disconnect), `0x2a` (device discovery), `0x2b`/`0x2c`/`0x30`/`0x31`/`0x32` (states),
  `0x27`/`0x28`/`0x2d`/`0x2e`/`0x2f` (reserved/empty).
- **There is no track/metadata command.** The only string payloads are peer device names
  (for the device list) and config keys.

Engine strings (verbatim, `strings` over `btengine.ap`): `bt_module_type`, `ATS2851`,
`nand.drv`, `[exit_succ]`, `rmt vol:`, `get_config`, `set_config`, `send_finish`. The
`rmt vol:` / `get_config` / `set_config` / `send_finish` strings are referenced via
PC-relative `ADR`+`BL` that Ghidra folded, so they are live (log/config/protocol calls),
but none carries track metadata.

**Confirmed:** the host engine speaks a control protocol (connect/disconnect/inquiry/
volume/config). It contains **no** A2DP/AVRCP/HFP profile logic and **no** metadata path.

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

Sources: oemdrivers.com ATS2851 page; ValdikSS
`Bluetooth-Controllers-Reversing/Chip/Actions_ATS2851.md`; actions-semi.com. These describe
the **chip's capability**, not necessarily what this firmware build enables. Treat the
version numbers as **vendor-spec Confirmed** but **device-unverified** (the device firmware
that would prove them, `BTUPG.HEX`, is absent).

**Hypothesis:** the ATS2851 in this unit runs a stock Actions reference firmware that
enables A2DP source + AVRCP TG + absolute volume, matching `config.txt`. What would confirm
it: obtaining and inspecting `BTUPG.HEX`, or a runtime query of the connected module.

---

## AVRCP analysis

Putting the pieces together:

- **Where AVRCP runs:** in the **ATS2851 module**, not the host. The host has zero AVRCP
  code (Confirmed — vocabulary sweep + engine command surface).
- **AVRCP version:** the chip supports **V1.6.2 TG/CT** (vendor spec). AVRCP 1.6 includes the
  metadata/browsing command set (GetCapabilities, GetElementAttributes, GetFolderItems,
  etc.). **Device-unverified** (module firmware absent).
- **Roles:** as an A2DP **source/transmitter** (device name), the M3PL is the AVRCP
  **TG/Target** (it holds the media and would expose metadata); a connected BT headphone is
  the AVRCP **CT/Controller**. **Hypothesis** (follows from the transmitter name; a runtime
  role negotiation would confirm it).
- **What this firmware actually uses AVRCP for:** **absolute volume only**
  (`BTSTACK_AVRCP_VOLUME_SYNC = 1`; engine maps 0–31 → 0–127). **Confirmed.**
- **Track metadata support:** **none in the patchable firmware.** No metadata command in the
  host↔module protocol, no metadata strings in `bt.ap`/`btengine.ap`, no metadata display in
  `bt.sty`. The local player reads ID3 tags for its **own** screen, and never forwards them
  to the module. **Confirmed.**

**The core mismatch:** the track metadata (ID3 tags) lives in the **main SoC** (music
player), but the AVRCP stack lives in the **ATS2851 module**. There is **no host→module
channel** to hand metadata to the module, so the AVRCP TG (module) has nothing to expose.
Even if it did, most BT headphones (the CT) do not display track metadata.

---

## Feasibility of enabling AVRCP metadata

**Verdict: not viable on the patchable (host) firmware.** This is the key difference from
Koensayr.

**Why Koensayr's approach does not transfer.** Koensayr patches the Innioasis Y1's
**MediaTek** BT stack, which lives **host-side** (`mtkbt`, `libextavrcp*.so` inside the
Android APK) — so the AVRCP code is on the patchable surface and can be edited with Thumb-2
trampolines ([koensayr-notes.md](../koensayr-notes.md)). On the M3PL the AVRCP stack is in
a **separate, closed Bluetooth SoC** (ATS2851). The patchable host firmware contains no AVRCP
code at all — there is nothing to patch.

**What would be required, and why each path is blocked:**

1. **Patch the AVRCP stack where it runs.** Blocked: the stack is in `BTUPG.HEX`
   (ATS2851 module firmware), which is **not in the package** and is closed. Patching it
   would require obtaining that file **and** Actions Semiconductor's proprietary toolchain
   for the ATS2851's RISC core. No known public toolchain exists.
2. **Add a host→module metadata channel.** Blocked: the module firmware would have to accept
   a new command and expose the metadata over AVRCP. The module firmware is closed; its
   command set is unknown beyond what the host already sends (no metadata command exists).
3. **Re-role the device as an AVRCP CT to display a phone's metadata.** Blocked: the device
   is configured/named as a **transmitter** (A2DP source), the UI has no metadata display,
   and the host has no AVRCP CT code.

**What is actually achievable (and already present):** AVRCP **absolute volume** is enabled
and working (`BTSTACK_AVRCP_VOLUME_SYNC = 1`). That is the only AVRCP feature this firmware
uses.

**Honest bottom line:** the ATS2851 **hardware** is AVRCP 1.6.2 TG/CT capable, but this
device's **firmware** does not implement or wire up AVRCP track metadata, and the patchable
host surface has no AVRCP code. A Koensayr-style "most complete AVRCP metadata" patch is
**not feasible** without the closed module firmware. If the goal is richer AVRCP metadata,
this device's architecture (BT stack on a closed companion SoC) is fundamentally the wrong
target for that approach.

**Empirically confirmed (human field test, 2026-12-19).** The stock M3PL was paired to a
Sonos — an independently verified AVRCP 1.6 controller that displays metadata from iPhone,
Android, and a Koensayr-patched Y1 — and played properly tagged tracks with audio working.
The Sonos displayed **no** track metadata. This matches the verdict: the capability is not
live in the stock firmware. (The PDU-level `btmon` capture was not completed — the M3PL would
not link to the Linux box — so the exact AVRCP PDU behavior is not directly observed; the
behavioral result plus a proven-valid CT is the evidence.)

**Hypothesis (the one open door):** if `BTUPG.HEX` could be obtained (from AGPTEK, a
salvaged unit, or the community) **and** it is a stock Actions build with a known metadata
API, a module-side patch might be conceivable. What would confirm it: acquiring `BTUPG.HEX`
and identifying its build/toolchain. No such file is currently available to this project.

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
  commit `7722d6fb54e4`), the Bluetooth-Controllers-Reversing chip page (RISC-32 @ 234 MHz,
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

Exhaustive web survey of every public use of the ATS2851, to test whether the chip's life outside
the M3PL offers a documented interface, or an AVRCP implementation, that could be leveraged.
**Verdict: it does not.** The chip appears in two product contexts, and neither is a route to AVRCP
metadata on this device.

### Context 1 — USB Bluetooth dongles (host runs the stack)

**Confirmed (public):** the ATS2851 ships as a plain USB Bluetooth adapter in retail dongles:
UGREEN CM591 (`10d7:b012`, rev `88.91`, the most-documented unit), UniStar ATS2851, Baseus BA07.
Linux binds these through the in-tree `btusb` driver under the `BTUSB_ACTIONS_SEMI` quirk
(`USB_DEVICE(0x10d7, 0xb012)` in `drivers/bluetooth/btusb.c`); the **host** (BlueZ) then runs the
entire profile stack, AVRCP included. Support is quirk-heavy and still being fixed on the
linux-bluetooth mailing list into 2026 (broken erroneous-data-reporting, read-key-length,
LL-privacy, extended-create-connection, write-auth-payload-timeout, SSP dedicated-bonding stall).
Sources: torvalds/linux `btusb.c`, spinics.net linux-bluetooth patches,
daoge88/ats2851-linux-pairing-fix, ValdikSS `Bluetooth-Controllers-Reversing` dongle page.

**Why it does not transfer:** here the chip is a *radio + HCI transport*; the OS on the other end
of the USB cable owns A2DP/AVRCP and serves metadata from *its* media. The M3PL has no USB
Bluetooth adapter — its BT is the UART companion module below — so there is no host stack to
borrow. Different product, different division of labour.

### Context 2 — companion BT modules in audio players/transmitters (chip runs the stack)

**Confirmed (public):** the same chip is the BT companion in the AGPTEK A02/A09/A16/A19 family and
the M3PL, running its own stack (**Zephyr**) behind the UART host protocol mapped above. This is
the M3PL's context; its AVRCP is in the closed module firmware (absolute volume only). The
sibling-device module files that circulate (A09/A16 `btupg.hex`) are this same chip and format;
see [bt-upgrade-format.md](bt-upgrade-format.md).

### The chip's core is not ARM

**Confirmed (vendor spec):** Actions' own comparison table lists the ATS2851 CPU as a **32-bit RISC
@ 234 MHz**. The ATS3031 sibling is ARM M4F @ 96 MHz and the ATS3231 is ARM STAR-MC1, but the
ATS2851/ATS2831P are the proprietary-RISC ones. This closes the door on repurposing an ARM
toolchain (the one a02-os uses for the *main* SoC) for the BT module. Sources: actionstech.com /
actions-semi.com "Wireless Transmitter" spec table, oemdrivers.com ATS2851 page.

### The one documented interface: a paywalled UART protocol guide

**Confirmed (public, paywalled):** a vendor document
`actions_uart_programming_guide_ATS_2851_C11_for_BTMP3_77743f_REL_V1.0.01.pdf` (45 pp.) documents
the serial protocol between an Actions BT module's upper-layer application and the module, i.e.
exactly the host↔module link. It is behind a CSDN download paywall and scoped to a "BTMP3"
product. It adds **no new command surface**: the M3PL's host↔module protocol was already fully
reversed in [Host engine](#host-engine-btengineap) and carries no metadata command, and the module
firmware that would honour one is closed. A CSDN dev blog also describes an **ATS2851 + Zephyr
development kit**, confirming Actions has a Zephyr-based toolchain for the chip, but it is not
public and the module image remains ROM-key encrypted.

**Net:** the chip is genuinely multi-device, but every documented interface either belongs to a
different product context (USB dongles, host-driven) or leads back to the closed module firmware
(UART companion, paywalled guide, no metadata command). There is **no public AVRCP-metadata
implementation** for the ATS2851 in the M3PL's companion-module role. The verdict in
[os-replacement-feasibility.md](os-replacement-feasibility.md) stands.

---

## Open questions

- **AVRCP version on the actual unit** — vendor-spec Confirmed (1.6.2) but device-unverified;
  confirming needs `BTUPG.HEX` or a runtime query.
- **AVRCP role negotiation (TG vs CT)** — Hypothesis (TG, from the transmitter name); a
  runtime connection log would confirm it.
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
- `work/probe/rea-out-btengine/functions/0x113280.c` — 7-byte command packet + checksum.
- `work/probe/rea-out-btengine/functions/0x10f520.c` — 10-slot device table.
- `work/probe/rea-out-bt/functions/*.c` — `bt.ap` UI state machine (110 functions).
- `strings` over `btengine.ap` — `ATS2851`, `rmt vol:`, `get_config`, `set_config`,
  `send_finish`, `bt_module_type`.
- `strings` over `bt.sty` / `common.sty` / `music.ap` — UI vocabulary (no metadata display;
  local ID3 only).
- Vocabulary sweep across all 174 extracted files — `avrcp` only in `config.txt`; no profile
  stack host-side.
- Vendor spec: oemdrivers.com, ValdikSS `Bluetooth-Controllers-Reversing`
  (`Actions_ATS2851.md`), actions-semi.com — ATS2851 A2DP/AVRCP/HFP versions.