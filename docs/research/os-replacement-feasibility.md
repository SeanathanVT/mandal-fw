# OS / firmware replacement feasibility — AGPTEK M3PL

Status: **draft** (2026-12-24). Answers the question: *can we replace the M3PL's stock OS with
something new — Android, Rockbox, an existing alternative, or a custom firmware — that is
performant and ideally serves AVRCP track metadata?* Every claim is tagged **Confirmed**
(evidence: offset, hash, command output, or a cited external source) or **Hypothesis** (what
would confirm it). Built on the reverse-engineering already in this directory plus external
community work. Nothing here was executed on a device.

Predecessors: [platform.md](platform.md), [bluetooth.md](bluetooth.md),
[bt-upgrade-format.md](bt-upgrade-format.md), [strategy.md](strategy.md),
[INVESTIGATION.md](../INVESTIGATION.md).

---

## Verdict — read this first

**Replacing the OS is not a realistic path to the goal.** The goal is a performant OS that
ideally serves AVRCP track metadata. A new host OS achieves neither:

1. **The M3PL is a microcontroller, not an application processor.** Actions ATJ2157-class,
   ARM Cortex-M class (exact core **Hypothesis (strong): M4F**), no MMU, ~224 KB SRAM per the
   ATJ2157 family. Android, Linux and Rockbox are ruled out by the silicon, not by lack of
   effort (see [Option analysis](#option-analysis)); the verdict holds for any Cortex-M core.
2. **Bluetooth/AVRCP is not on the main SoC at all.** The A2DP/AVRCP/HFP stack runs on a
   separate Actions **ATS2851** companion chip. The stock host already sends track metadata to
   it, and the missing AVRCP response is in the module firmware. Replacing the host OS does not
   change that ([bluetooth.md](bluetooth.md#avrcp-analysis)).

**What is realistic is what this repo already does: patch the stock firmware** (data-only
patches, strings, themes, module behaviour). A custom bare-metal/RTOS replacement OS in the
a02-os mould is *theoretically* possible on this SoC family — there is a working precedent on
sibling hardware — but it is a large reverse-engineering effort and **still would not deliver
AVRCP metadata.**

| Option | Feasible? | Decisive reason |
|---|---|---|
| Android | **No** | Cortex-M class, no MMU, ~224 KB RAM |
| Linux (mainstream) | **No** | No MMU |
| Linux (uClinux / no-MMU) | **No** | ~224 KB RAM (family value); no BSP, drivers, or community for this SoC |
| Rockbox | **No** | Not a target; community confirms Actions SoCs lack RAM; a port would be enormous |
| Custom bare-metal / RTOS (a02-os style) | **Theoretically yes** | Working precedent on the same SoC family; large effort; **no AVRCP benefit** |
| **AVRCP track metadata (the goal)** | **Not by a host OS** | The gap is in the ATS2851 module firmware ([avrcp-module-patch.md](avrcp-module-patch.md)) |

---

## The device — confirmed platform facts

**SoC: Actions Semiconductor, `us215a` platform, ATJ2157-class.** **Confirmed** as a string and
family (**Hypothesis**, strong, on the exact commercial part): `FW_TYPE` = `US215A`, SDK
`USDK130`, SDK build `20121228_SVN9494` ([platform.md](platform.md),
[INVESTIGATION.md](../INVESTIGATION.md) §4–5). Board inspection was declined (2026-12-19), so
the exact part number is not directly confirmed. The external evidence converges on **ATJ2157**:

- The `zanzipanzi/atj2157-player-toolkit` and `TheWirelessPhoenix/a02-os` projects both
  identify the ATJ2157 as **ARM Cortex-M4F** with **224 KB SRAM at `0x100000–0x137FFF`** and a
  64 KiB mask ROM with USB recovery. Sources: a02-os `docs/HARDWARE.md`, toolkit
  `docs/technical-notes.md` §1–3 (fetched 2026-12-24).
- The M3PL and the AGPTEK A02 share the identifying scalars: USB `10d6:1101` (normal) /
  `10d6:10d6` (ADFU), the same `fwupdate.AP` + `FWDec.al` updater pair, the same FWU v3 / LFI /
  UPGRADE.HEX formats, and the same NAND ID: the M3PL dry-run hardware scan reported
  `8984643ca5000000` (Intel, manufacturer byte `0x89`, [STATUS.md](STATUS.md) Open;
  [nand-boot-analysis.md](nand-boot-analysis.md)), and a02-os lists `89 84 64 3c a5` (a02-os
  `docs/FLASH-INSTALL.md`). The matching IDs are **Confirmed**. **Hypothesis (strong):** the two
  devices share a hardware platform; a matching NAND ID alone does not prove it. An `adfu_info`
  chip query would confirm the SoC.

**CPU: ARM Thumb-2 (Cortex-M class).** **Confirmed** by a full Ghidra decode of `ADFUS.BIN`,
`fwupdate.AP` and the BT modules — valid Thumb-2 end-to-end
([module-re.md](module-re.md)). The exact core (M3 vs M4) is **Hypothesis**; the ATJ2157 family
is Cortex-M4F, so **Hypothesis (strong): Cortex-M4F** for the M3PL. Would confirm: a board photo
or an `adfu_info` chip query (`0x3051` = ATJ2157, per the toolkit).

**Stock OS: proprietary Actions USDK blob — not Android, not Linux.** **Confirmed** (no kernel
banner, no init, no filesystem in any of the 174 extracted files; `.ap`/`.sty`/`.drv` module
architecture). a02-os `docs/HARDWARE.md` pins the stock environment more precisely: **Actions
"US215A" SDK, uC/OS-II based** — a real-time operating system, i.e. a bare-metal/RTOS blob, not
a general-purpose OS. **Confirmed** (external source, same SDK family).

**Storage: NAND flash + microSD.** **Confirmed** (NAND ID support table `flash_id.bin`, BREC/FWSC
NAND drivers; user media on a separate FAT volume,
[firmware-map.md](firmware-map.md)). The fitted NAND has an Intel ID (`0x89`), matching the A02.

**Bluetooth: two-chip design, stack on a companion SoC.** **Confirmed**
([bluetooth.md](bluetooth.md)): the main SoC runs the BT **UI** (`bt.ap`) and a thin **UART host
engine** (`btengine.ap`); the actual A2DP/AVRCP/HFP stack lives in a separate **Actions ATS2851**
Bluetooth audio SoC over UART @ 115200. The module firmware (`BTUPG.HEX`) is **not in the
package**. The sibling A09/A16 image is an encrypted AOTA container that decrypts offline
([bt-upgrade-format.md](bt-upgrade-format.md#partition-cipher)).

---

## The decisive constraints

Three hardware facts decide the whole question. Each is independently sufficient to rule out the
corresponding option.

1. **No MMU.** No Cortex-M core has a Memory Management Unit. Android and mainstream Linux
   require an MMU for virtual memory. This alone eliminates both. *(Confirmed: Cortex-M class has
   no MMU; a02-os HARDWARE.md memory map shows only SRAM at `0x100000` and peripherals at
   `0xC0000000`, no MMU registers.)*
2. **~224 KB SRAM (family value).** Two orders of magnitude below what Rockbox, uClinux, or any
   hosted OS needs.
   The Rockbox community is explicit that Actions SoCs are short on RAM: *"Actions ATJ2167 does
   not have enough ram for rockbox to run. If it were an ingenic x1000 (32-64 mb of ram) then it
   would be possible."* (r/rockbox, `1c3eet9`; ATJ2167 is the adjacent Actions part.)
   *(a02-os HARDWARE.md confirms 224 KB for the ATJ2157 family; applying it to the M3PL inherits
   the Hypothesis (strong) platform ID above — the exact value is unverified on this unit.)*
3. **Bluetooth is on a separate chip.** The main SoC has no BT radio. The ATS2851 owns the
   radio and the AVRCP stack, so the host OS cannot add an AVRCP response. *(Confirmed:
   [bluetooth.md](bluetooth.md); no metadata in the field test,
   [avrcp-metadata-test.md](avrcp-metadata-test.md).)*

---

## Option analysis

### Android — not feasible

Requires an application-class ARM CPU (Cortex-A), an MMU, and hundreds of MB of RAM/flash. The
M3PL is a Cortex-M-class microcontroller with ~224 KB SRAM (family value). **Confirmed**
infeasible by constraints 1 and 2 under any Cortex-M core. There is no Android, no `build.prop`, no APK, no `init.rc` anywhere in the firmware
([INVESTIGATION.md](../INVESTIGATION.md) §4–5). The Koensayr/MediaTek branch of the strategy
does not apply ([strategy.md](strategy.md)).

### Linux (mainstream) — not feasible

Mainstream Linux requires an MMU. Eliminated by constraint 1. **Confirmed** infeasible.

### Linux (uClinux / no-MMU) — not feasible in practice

uClinux runs without an MMU, so constraint 1 does not apply — but constraint 2 does: ~224 KB SRAM
(family value) is far below what a useful uClinux system plus a music player needs, and there is **no BSP, no
driver set, and no community** for this SoC under any Linux. The vendor environment is a
proprietary uC/OS-II blob, not Linux. **Confirmed** infeasible in practice (would require
reverse-engineering every peripheral driver from scratch into a RAM budget that cannot host a
Linux kernel and a player simultaneously).

### Rockbox — not feasible

- The M3PL is **not** a Rockbox target. Rockbox's "M3" is the iAudio M3/M3L, a different device
  ([bluetooth.md](bluetooth.md) Public references).
- Rockbox's Actions support is the **ATJ213x** family, which is a **MIPS 4kEc + ADSP-218x DSP**
  SoC — a different architecture from this ARM device
  (rockbox.org/wiki/ActionsATJ.html, fetched 2026-12-24). The ATJ2157/Cortex-M4F is not that
  family.
- The community verdict on Actions RAM is negative (constraint 2).
- A port would be an enormous effort (silicon bring-up, every driver) with no AVRCP benefit.

**Confirmed** not feasible as a realistic path.

### Custom bare-metal / RTOS replacement (a02-os style) — theoretically possible, large effort

This is the one option that is not eliminated by the silicon, and there is a **direct working
precedent on the same hardware platform**:

- **`TheWirelessPhoenix/a02-os`** is an open-source replacement OS for the **AGPTEK A02**
  (Actions ATJ2157, ARM Cortex-M4F) — the same SoC family, the same NAND, the same USB IDs, the
  same firmware format. It is bare-metal C built with `arm-none-eabi-gcc`, boots from flash at
  power-on, keeps the stock firmware underneath as a fallback (hold **M**), and can be rewritten
  at any time. It plays MP3 (minimp3) + WAV (FatFs) from microSD with a UI, themes, visualizer,
  ID3 title/artist, recorder, and speaker/jack routing. (a02-os README + `docs/FLASH-INSTALL.md`,
  fetched 2026-12-24.)
- It proves the boot chain is reachable and replaceable: Boot ROM → MBREC → BREC → `KER_INIT`;
  a02-os's boot stub *is* that `KER_INIT`, loads its own image, verifies checksums, and falls back
  to stock on any failure. The same ADFU / UPGRADE.HEX / NAND-gate tooling this repo is porting
  (`tools/adfu_prep.py`, `tools/repack.py`, `tools/nand_gate.py`) mirrors a02-os's.

**But** three caveats keep this from being the answer to the user's goal:

1. **It is a large effort, not a config change.** The M3PL carries peripherals the A02 work did
   not need to drive: the ATS2851 BT module (UART host engine), FM radio (`drv_fm.drv`), and a
   different button/menu layout. Every one must be reverse-engineered and reimplemented. The
   a02-os project is a mature, multi-session effort by an experienced reverser; reproducing it
   for the M3PL is a comparable undertaking.
2. **It still delivers no AVRCP metadata.** a02-os does not implement or drive Bluetooth at all
   (its README "What works" / "Not yet" lists contain no BT). The radio is on the ATS2851; a
   replacement OS for the main SoC cannot reprogram it. So even a flawless M3PL replacement OS
   inherits the AVRCP limitation.
3. **Performance is capped by the silicon.** A bare-metal OS is about the most performant thing
   this hardware can run, but the stock firmware is *already* bare-metal/RTOS (uC/OS-II). A
   replacement changes the software, not the Cortex-M-class @ ~96 MHz / ~224 KB ceiling. "Performant"
   here means "responsive within the hardware's limits," not "more powerful."

**Verdict: theoretically feasible, practically a large reverse-engineering project, and it does
not achieve the AVRCP-metadata goal.**

### Zephyr / FreeRTOS on the main SoC — same as custom bare-metal, no AVRCP benefit

The Cortex-M-class core is a supported target for Zephyr and FreeRTOS, so an RTOS-based replacement is
architecturally plausible. It faces the same two walls as the a02-os option: writing every
peripheral driver with no BSP or community for this SoC, and **no AVRCP metadata** (the radio is
on the ATS2851). No advantage over the a02-os approach that does not also require the same
driver work.

---

## The AVRCP metadata question (the stated goal)

**Verdict: not achievable by any OS-replacement route.** This is independent of what OS runs on
the main SoC.

The stock host already sends title, artist, album, genre and time to the ATS2851. In the A09/A16
module image, the module discards them and does not answer GetElementAttributes. The evidence is in
[bluetooth.md](bluetooth.md#avrcp-analysis), and the field test showed no metadata on a Sonos
([avrcp-metadata-test.md](avrcp-metadata-test.md)).

The route to metadata is therefore a module firmware patch, scoped in
[avrcp-module-patch.md](avrcp-module-patch.md). It can be developed offline. Flashing is blocked
until the M3PL's own module image can be identified, backed up and restored.

AVRCP **absolute volume** is built in but does not link to a Sonos
([avrcp-module-patch.md](avrcp-module-patch.md#changes-in-meta)).

---

## The a02-os precedent, in detail

Because it is the closest thing to "someone already did this," it deserves its own section.

**What a02-os is.** An open-source (MIT) replacement OS for the AGPTEK A02 MP3 player on the
Actions ATJ2157 / Cortex-M4F. Bare-metal C, `arm-none-eabi-gcc`. Boots from flash, stock kept as
a fallback. Plays MP3/WAV from microSD, UI + themes + visualizer + ID3 + recorder + speaker
routing. (a02-os README, `docs/HARDWARE.md`, `docs/FLASH-INSTALL.md`, fetched 2026-12-24.)

**What it proves for the M3PL.**

- The SoC family's boot chain and flash path are reachable and reversible: ADFU recovery
  (`10d6:10d6`), UPGRADE.HEX self-update, NAND-gated read-only dry run, stock rewrite with
  read-back verification.
- A replacement OS can coexist with stock (fallback on held button) and be reflashed at will.
- The tooling this repo is building (`fwu.py`, `repack.py`, `adfu_prep.py`, `adfu_dryrun.py`,
  `nand_gate.py`) is the same toolchain a02-os uses; the mandal-fw project is explicitly modelled
  on it ([strategy.md](strategy.md), [koensayr-notes.md](../koensayr-notes.md)).

**What it does not prove / not provide.**

- It is **not** Android, Linux, or Rockbox — it is bare-metal/RTOS, the same class as stock.
- It does **not** implement Bluetooth, so it demonstrates nothing about AVRCP.
- It is for the **A02**, not the M3PL. The M3PL adds the ATS2851 BT module, FM radio, and a
  different layout, all of which a M3PL replacement would have to drive.
- It is a mature, multi-session effort by an experienced reverser, not a weekend port.

**Net:** a02-os makes a M3PL replacement OS *theoretically* credible and *practically* a large
project — and it leaves the AVRCP-metadata goal untouched.

---

## What is achievable (and what this repo already does)

1. **Patch the stock firmware** — the realistic, valuable path. Data-only patches (alarm sound,
   language tables, themes), string/UI changes, and (with RE effort) behaviour patches in the 22
   `.ap` modules. The repack round trip is already script-verified
   ([INVESTIGATION.md](../INVESTIGATION.md) §8, [first-patch.md](first-patch.md)). This improves
   the device within its hardware limits and is fully reversible by reflash.
2. **AVRCP absolute volume**: enabled in the firmware (`BTSTACK_AVRCP_VOLUME_SYNC = 1`), but it does not link to a Sonos.
3. **A custom bare-metal/RTOS replacement OS** — theoretically possible (a02-os precedent), large
   effort, **no AVRCP metadata**, performance capped by the silicon. Only worth it if the goal is
   "a different OS experience," not "AVRCP metadata."

---

## Recommendation

**Do not pursue an OS replacement as a route to AVRCP metadata.** The missing code is in the
module firmware, not the host. If AVRCP track metadata is a hard requirement, the options are:

1. **Accept the limitation** and use the patchable surface (what this repo does): improve the
   stock player within its hardware limits.
2. **Patch the module firmware** ([avrcp-module-patch.md](avrcp-module-patch.md)), once its
   gates are met.
3. **Choose different hardware** for AVRCP metadata — e.g. a device whose BT stack is host-side
   and patchable (Koensayr's Y1 / MediaTek model), or a device that already serves AVRCP
   metadata.

If the goal is instead "a faster / cleaner / different OS," then a **custom bare-metal/RTOS
replacement (a02-os style)** is the only theoretically viable route, and it should be scoped as
a substantial reverse-engineering project, not a patch. That is a different project from mandal-fw
and would need its own go/no-go decision from the human (hard rule 6).

---

## Evidence index

Internal (this directory):

- [platform.md](platform.md) — SoC vendor, `us215a`/`USDK130`, Thumb-2, USB IDs, container.
- [INVESTIGATION.md](../INVESTIGATION.md) §4–5 — firmware contents, platform identification.
- [module-re.md](module-re.md) — Ghidra Thumb-2 decode; `.ap`/`.drv`/`.al` containers.
- [bluetooth.md](bluetooth.md) — two-chip BT design; AVRCP absolute-volume-only; feasibility
  verdict; public references.
- [bt-upgrade-format.md](bt-upgrade-format.md) — AOTA container; ATS2851 runs Zephyr; module-side
  decrypt; partition cipher.
- [avrcp-metadata-test.md](avrcp-metadata-test.md) — field-test procedure + result (no metadata).
- [nand-boot-analysis.md](nand-boot-analysis.md) — NAND ID table; Intel `0x89`.
- [STATUS.md](STATUS.md) — M3PL NAND ID `8984643ca5000000`; AVRCP-metadata-absent confirmation.
- [firmware-map.md](firmware-map.md) — FWIM contents; user media on a separate FAT volume.
- [koensayr-notes.md](../koensayr-notes.md) — what transfers from Koensayr and what does not.

External (fetched 2026-12-24):

- `TheWirelessPhoenix/a02-os` — README, `docs/HARDWARE.md` (ATJ2157, Cortex-M4F, 224 KB SRAM,
  uC/OS-II stock, memory map, boot chain), `docs/FLASH-INSTALL.md` (A02 NAND ID `89 84 64 3c a5`,
  install/verify flow).
- `zanzipanzi/atj2157-player-toolkit` — `docs/technical-notes.md` (ATJ2157 = Cortex-M4F; boot ROM
  SHA-256 `e0bbf3b2…`; ADFU `adfu_info` `0x3051` = ATJ2157; SPI/NAND variants).
- rockbox.org/wiki/ActionsATJ.html — ATJ213x is MIPS 4kEc + ADSP-218x (a different family).
- r/rockbox `1c3eet9` — "Actions ATJ2167 does not have enough ram for rockbox to run."
- antoniovazquezblanco `Bluetooth-Controllers-Reversing/Chip/Actions_ATS2851.md` — ATS2851 RISC-32 @ 234 MHz.
- oemdrivers.com ATS2851 — A2DP V1.3.2 SRC/SNK, AVRCP V1.6.2 TG/CT, HFP V1.8.

**Open items that would change the verdict:** a board photo or `adfu_info` query confirming the
exact ATJ part/core (would firm up the Cortex-M4F hypothesis); acquisition of the M3PL's own
`BTUPG.HEX` (would show whether its module matches the A09/A16 image). Neither is
currently available.