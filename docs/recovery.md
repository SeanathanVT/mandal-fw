# Recovery — getting a bricked M3PL back to stock

Status: **draft for human testing** (Phase 4, 2026-12-18). Exit criterion: a human confirms a
stock reflash worked; result recorded below. Every claim tagged **Confirmed** / **Hypothesis**.
Sources: the vendor upgrade PDF (text + screenshots), the decrypted firmware, and a02-os
(the same updater family on the sibling AGPTEK A02). Hard rule 1 applies: nothing here is run
against the device by the agent; the human executes and reports.

> **Do not flash the stock package as it is, by any route below.** It can overwrite the touch controller's firmware with an
> older one at the next start ([evidence](research/firmware-map.md#touch-controller-firmware)). Use an image built from the
> unit's own backup: [section 5](#5-stock-reflash-test). The vendor tool (section 1) flashes the stock package, so it is a last resort.

## TL;DR

- **Vendor path (Windows only):** long-press **Play ~10 s while connected** → Windows finds new
  hardware → install the tool's driver → in the tool keep **烧写固件 (uploading the firmware)**
  checked and **FLASH擦除 (FLASH erase) UNCHECKED** → click 下载 (download) when it turns green.
- **On-device self-update (no USB tool):** stock firmware's Tools → Firmware upgrade reads
  `UPGRADE.HEX` from the root of its internal disk. We can build it (`tools/repack.py`) and it
  passes every check the updater performs. Untested on M3PL (Phase 5).
- **Linux/macOS rewrite (proven on sibling A02):** ADFU protocol via `actions_flash` + Rockbox
  `atjboottool`; a02-os rewrote A02 stock with all 115,196 sectors read back identical. Needs a
  M3PL port (flash driver `fwscf644.bin`, NAND-ID record) before use on this device.
- **The image we would write is provably stock:** `tools/repack.py` rebuilds the stock `.fw`
  byte-identically (sha256 `2fb58b38…` = manifest pin), so a verified reflash can't drift from stock.

## 1. Vendor forced-flash (documented by AGPTEK)

From `AGPTEK_M3PL(20250704) Upgrade Instructions.pdf` (5 pages; screenshots read directly):

1. Install the tool: `Media product tool V2.10.07.rar` → MSI → setup → Next → close.
2. Start menu → All programs → **Actions Audio Product Tool** → "Audio Products Volume-Production tools".
3. First launch: an Open dialog appears — select the firmware file (`*.fw;*.bin;*.fwu`) from the
   update folder, open; answer **N (否)** to the prompt that follows; close any popup → the
   upgrade dialog appears. **Confirmed** (PDF steps 3–4 + screenshot img-005).
4. Click **替换 (replace)**: the 替换固件 dialog shows current vs new firmware info and a path
   field; pick the stock `.fw`, click **替换**. **Confirmed** (PDF step 5 + img-007). The dialog
   shows **Vendor ID 10D6 / Product ID 1101** for the stock firmware — matching the firmware's
   own `config.bin` strings. **Confirmed.**
5. Basic settings (基本设置): keep **烧写固件 (uploading the firmware)** checked; the PDF and the
   red annotation on the screenshot both say **do not** check **FLASH擦除 (FLASH erase)**.
   **Confirmed** (PDF step 6 + img-008).
6. Connect the player. If not recognized: **long-press Play ~10 s while connected**; Windows
   finds new hardware; install the driver it offers; then re-do the update. When the device is
   detected, **下载 (download)** turns green — click it and wait. **Confirmed** (PDF note 1 + step 6).
7. Verify: player functions; settings show the firmware version.

Caveats:

- The PDF screenshots show tool **V1.03 / Build 1.03.02** (2014 logs) while the bundled MSI is
  **V2.10.07** — menu path is the same, exact widget layout may differ. **Hypothesis**; would
  confirm: human runs the bundled tool and screenshots the dialog.
- The PDF says the tool "may have compatibility problem with Linux System and Mac OS X".
  **Confirmed** (PDF note 2) — hence section 3.
- Driver INFs in the tool reference `vid_10d6&pid_fe02` / `pid_ff76` (platform.md), while the
  firmware INF says `10D6:1101`, and the human's `lsusb` confirmed it in normal mode
  (2026-12-18). The software switch
  gives `10d6:10d6` (§6); the hold-Play forced-update mode is untested.

## 2. On-device self-update (UPGRADE.HEX) — Phase 5 path

The stock firmware reflashes itself: Tools → Firmware upgrade looks for `UPGRADE.HEX` in the
root of the internal disk, decrypts it (`FWDec.al`), checks the NAND ID, writes the LFI
(`FWIMAGE.FW`), then reads everything back and verifies header + every per-file checksum before
reporting success. **Confirmed for the A02** (a02-os reversal of `fwupdate.AP` + `FWDec.al`);
the M3PL carries the same module pair (`FWIM/fwupdate.AP`, `FWIM/FWDec.al`) — **Hypothesis**
that the flow is identical; would confirm: disassembly (REA) or a device test.

We build the file with [`tools/repack.py`](../tools/repack.py) and `--from-device`; it passes the replayed updater
checks. **Untested on M3PL.** The first use is the [stock reflash test](#5-stock-reflash-test).

## 3. Linux/macOS ADFU rewrite (proven on sibling A02)

a02-os documents a verified stock rewrite on the AGPTEK A02 (2026-09-28): recovery mode (hold
**Play ~6 s at power-on until the screen goes dark**) → `actions_dump`/`actions_flash`
(ilyakurdyukov) + Rockbox `atjboottool` → ADFU sequence: ADFUS loader → 0x118000;
`nandhwsc.bin` → 0x11E000; the 128-byte flash-ID record from `FLASH_ID.BIN`; flash driver
selected by flash ID; storage writes (`0xC0…` image, `0xFF…` finalize). Result: "stock rewrite
with all 115,196 sectors read back identical." **Confirmed for A02.**

For M3PL the protocol knowledge transfers but the artifacts don't: flash driver family is
`fwscf644.bin` (A02: `fwscf651.bin`), NAND part unknown, and a02-os's scripts pin A02 hashes.
**The ADFU entry itself does not transfer:** the M3PL has no button recovery mode — ADFU is
software-triggered via the vendor tool's `CCommUSB::SwitchToAdfu` (corrected 2026-12-20, see
[adfu-dump-design.md](research/adfu-dump-design.md)). **The switch protocol is now known from
community tools:** `atj2127decrypt` and `actions_flash` both send a USBC-wrapped CDB `0xcc` then
`0xcb` pair to `10d6:1101` to reboot into ADFU. **Confirmed 2026-12-20: the M3PL accepts it** (`10d6:1101` → `10d6:10d6` → `10d6:1101`, §6).
A M3PL port is **Hypothesis**-grade until run; would confirm: human executes a
ported dry-run (read-only) then a write on a healthy unit. Note the a02-os warning: skipping the
flash-ID record makes the flash driver hang — the same trap applies here.

Read-only backup option (hard rule 2): a02-os's `adfu_dryrun.py` runs the whole vendor sequence
with erase/program disabled (proven read-only by their `nand_gate.py`) and reads the firmware
back. Porting that dry-run to M3PL is designed in
[adfu-dump-design.md](research/adfu-dump-design.md); the NAND gate is re-derived (the two
content-changing issuers match A02 in all 12 drivers). The 9 drivers' extra NAND-command
writers are **classified safe** (controller-reconfiguration, not content-changing); the
gate route is decided (**extend**, 2026-12-21) and the implementation plan is
committed ([superpowers/plans/2026-12-21-nand-gate.md](superpowers/plans/2026-12-21-nand-gate.md)).

**Executed 2026-12-23 and verified.** The dry-run ran end-to-end on the unit
(chip 2157, read-only gate PASS) and captured the complete firmware image:
`lfi_full.bin`, 96,213 sectors (49,261,056 B, sha256 `7bd8be19…908`), matching
the device directory extent. The first session's read was truncated; the sizing
fix merged in PR #5 (`00bc8ac`). Recorded in
[firmware-manifest.md](firmware-manifest.md). Hard rule 2 is satisfied;
Phases 4/5 may proceed.

## 4. Boot chain and bricking analysis (A02, transferable)

Boot ROM → MBREC (0x101000) → BREC (0x10E900) checks **both** firmware copies, loads
`KER_TEXT`/`KER_DATA`/`KER_INIT` and calls `KER_INIT` at 0x108001; a bad image falls back to
the stock copy. BREC rejects an LFI whose total size differs from its header value
("lfi_size not match!"). **Confirmed for A02**; M3PL has the same record families
(`MBREC/nandmbrc.bin`, `BREC/brecf644..649.bin`) — dual-copy fallback on M3PL is
**Hypothesis**; would confirm: read-only dump / board inspection.

Practical bricking risks, all recoverable by section 1 or 3: wrong-size LFI (rejected at boot,
falls back), wrong NAND ID record (driver hang, no write), FLASH擦除 misuse (erases flash —
hence the PDF's warning).

## 5. Stock reflash test

The test writes a unit's own firmware back to it through the player's upgrade menu. The content does not change, so a
pass shows that the upgrade route works. It is the Phase 4 exit. Use a spare unit.

**Risk:** an interrupted or bad write could leave the player unable to start. No tool in this repo can write it back over
USB, and the vendor tool on Windows is untested on this player and flashes the stock package.

### Step 1: back up the unit (read-only)

Follow the [quick start](../README.md#quick-start-the-read-only-adfu-dry-run) on the unit you will flash. Do not reuse
another unit's backup.

**Stop** unless it ends with a `full logical backup` line. Note its folder and SHA-256.

### Step 2: build the image from that backup

```bash
python3 tools/repack.py '<stock.fw>' work/reflash --from-device work/<session>/lfi_full.bin
sha256sum work/<session>/lfi_full.bin work/reflash/FWIMAGE.FW
```

**Stop** unless the output ends with `OK`, without a warning, and the two hashes are the same.

### Step 3: record how the player works now

Check the touch controls and buttons, playback, Bluetooth, the SD card, and the version and date under
Settings → About Player → System Info.

### Step 4: flash (each flash needs its own approval)

1. Charge the player fully. Copy your music off it if you have no other copy.
2. Connect it by USB. Copy `work/reflash/UPGRADE.HEX` to the root of its **internal** storage, not to the SD card.
3. Check that the hash of the copy matches the original, then eject the player and unplug it.
4. Take the SD card out. Turn Bluetooth off.
5. Open Tools → Firmware upgrade and confirm. Do not press anything or turn the player off until it reports a result.

**If the upgrade is refused or fails:** leave the player on, write down the message, and stop.

**If it seems stuck:** leave it on and report what the screen shows before you turn anything off.

### Step 5: check

1. Restart the player and repeat step 3. All results must be the same.
2. If `UPGRADE.HEX` is still on the player, delete it.
3. Back up again as in step 1, and compare the two `lfi_full.bin` hashes. Equal hashes prove the write.
4. Record the result in section 6.

## 6. Result of the human test

**ADFU entry switch — Confirmed (2026-12-20, human).** The unit was healthy and in normal
mode. Method: built `actions_flash` (ilyakurdyukov) on Fedora, then ran
`./actions_dump --id 10d6:1101 adfu_reboot` (no sudo). Observed `lsusb`:

- Before: `10d6:1101` (normal MSC).
- During: `10d6:10d6` (ADFU) — the switch rebooted the unit into ADFU mode.
- After power cycle: `10d6:1101` (normal MSC) — the unit returned cleanly; no bricking.

This confirms the community MSC→ADFU switch (USBC CDB `0xcc` then `0xcb`) works on the M3PL
and answers the open ADFU VID:PID question (`10d6:10d6`, same as the A02). The Linux ADFU
path is unblocked without Windows. The read-only backup (hard rule 2) is
**done 2026-12-23** for two units, verified in [firmware-manifest.md](firmware-manifest.md). Still
open: the [stock reflash test](#5-stock-reflash-test) (Phase 4 exit).