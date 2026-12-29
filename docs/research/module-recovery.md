# Module backup and recovery through the board

How to read the ATS2851 module's original firmware through its board, with the case open. Writing it
back is planned but has no tool. **Nothing here has run on hardware.**

Date: 2026-12-26. Addresses are in the A09/A16 image: `zephyr.bin` at `0xbf000000`, `mbrec.bin` at
`0xbfc38000`. **Confirmed** below means confirmed in that image. That the M3PL's own module matches it
is a **Hypothesis** until its flash is read.

---

## Routes

| Route | Read | Write back | Open question |
|---|---|---|---|
| Debug shell on UART0 | [`module_shell.py`](../../tools/module_shell.py) | Possible, but only while the module starts | Can you reach its two pads? |
| ADFU over the module's USB | [`module_adfu.py`](../../tools/module_adfu.py) | Likely, no tool yet | Can you reach its USB lines? Does its ROM accept the commands? |
| Clip on the flash chip | No | No | None: the flash is inside the module chip ([bluetooth.md](bluetooth.md)) |

Try the shell first. It runs no new code on the module, and its read command changes nothing.

## Debug shell

- **It starts at boot.** **Confirmed:** an init-table entry (`0xbf0904d8`) calls `0xbf0703c0`, which
  starts the shell with the prompt `shell> ` on `UART_0`.
- **UART0 runs at 3,000,000 baud.** **Confirmed** (`0xbf0a0888`; the boot code also passes 3,000,000 to
  the ROM's UART setup, `0xbfc389dc`). UART1 is set to 115,200, the speed of the player link.
- **UART0 is on GPIO5 and GPIO6.** **Hypothesis:** the pin table (`0xbf0a4e3c`) gives these two pins
  the same function, and the boot code passes 6 to the ROM's UART setup, so GPIO6 would be transmit
  and GPIO5 receive. Boot text on a pad at 3,000,000 baud would confirm it.
- **It can read the flash.** **Confirmed** (`0xbf07110c`): `flash xspi_nor read <address> <length>`,
  both in hex, prints the bytes. It calls the ROM's flash read, not the decrypting memory window, so the
  output should be the raw encrypted flash.
- **Commands need the prefix `kernel`.** **Confirmed:** no shell module is selected at boot (`-1` at
  `0xbfc24b3c`), so the full command is `kernel flash xspi_nor read 0 400`.
- **It can read memory.** **Confirmed** (`mdw`, `mdb`). **Hypothesis:** `mdb` can also copy the chip's
  boot ROM at `0xbfc00000`, which would show what the chip does when the first boot block is damaged.
  The ROM's size is unknown; `module_shell.py` reads 64 KiB.
- **It can also do damage.** `flash ... erase`, `flash ... write` and `mww` are in the same shell. Do not
  type into it by hand. `module_shell.py` sends the flash read and `mdb` commands only.

## Recovery mode (ADFU)

ADFU is in the chip's ROM: every path below ends in a call through the ROM function table
(`0xc00a0120`), so a bad flash image cannot remove it.

| Way in | Needs | Evidence |
|---|---|---|
| GPIO5 low at power-on | Intact boot block | `0xbfc387a2` |
| Key voltage near 0 V at power-on (ADC reading below 11) | Firmware that starts | `0xbf02529c`; the vendor's board for the related ATS2819 has an ADFU key at 0 V |
| Shell command `reboot adfu` | Firmware that starts, UART0 | `0xbf0714b4` |
| USB mass-storage command `0xcb` | Firmware that starts, module USB | `0xbf05f4d8` |
| Both version blocks invalid | Intact boot block | `0xbfc3882e` |
| Boot block missing or damaged | Nothing | **Hypothesis.** The vendor's ATS2833 flasher erases the boot block first and writes it last, so that chip's ROM probably falls back to ADFU. A copy of this chip's ROM would confirm it |

Plan on GPIO5: it works even when the system image hangs or crashes, as long as the boot block is
intact. **All of them still need the module's USB lines** to do anything once in ADFU. The ROM may also
have a UART download mode, as the ATS2853P2 SDK's ROM table does; that is unproven for this chip.

### Reading and writing flash from ADFU

- **The ROM's USB commands reach RAM only** on related chips: write RAM (`CD 13`), read RAM (`CD 93`), run
  (`CD 20`). Flash access needs a small program in RAM.
- **The ROM already has the flash functions.** **Confirmed:** the image's flash driver takes a table from
  the ROM (`0xbf0191f8`) and calls it to read (`+20`), write (`+24`), erase (`+28`) and write encrypted
  (`+32`). A read-only RAM program can therefore be very small.
- **Hypothesis:** the ATS2851 accepts those `CD` commands. An older Actions MIPS chip uses other codes
  (`05` upload, `10` run). The identify command `CC` changes nothing and is the first thing to send.
- **The RAM program can only read.** [`read.c`](../../patches/module_adfu/read.c) is 272 bytes. It calls the
  ROM's read function with the firmware's own flash settings and has no write or erase call.
- **Hypothesis:** the ROM leaves the RAM at `0xbfc38000`-`0xbfc3a00b` free, and has set up its function table
  and the flash pins by the time it accepts USB commands. The boot block normally loads at `0xbfc38000`. A
  copy of the boot ROM would show all three.

## Public tools checked

| Project | Useful here | Usable as is |
|---|---|---|
| [ats2833-and-family-firmware-tools](https://github.com/scottmconway/ats2833-and-family-firmware-tools) | USB client, double-read backup, checked writes, the cipher matrix already used here | **No.** Its helper is C-SKY code, the module is MIPS, and it refuses MIPS helper addresses |
| [uboom-flasher](https://github.com/jcll/uboom-flasher) | Vendor write order, protocol notes | No, same C-SKY helper |
| [actions-adfu](https://github.com/sonigeez/actions-adfu) | ROM command layout; USB switch to ADFU | **No.** Its loader comes from ATS30xx packages (ARM) and it has no flash read |
| [actions-adfu-tool](https://github.com/BlackLikeaCat/actions-adfu-tool) | Read-only MIPS RAM program, boot ROM dump | Not as is: tested on one other MIPS chip, with different ROM commands |
| [zephyr-ats2853p2](https://github.com/Betonchero/zephyr-ats2853p2) | SDK source for the shell, USB and boot flow | No, C-SKY build |

`ats2833-and-family-firmware-tools` reports that Anker's V053 package carries a MIPS helper for an
apparent ATS2825. It is untested on an ATS2851, and a vendor helper can also write, so Mandal uses its
own read-only program.

## Offline checks

[`tests/test_module_recovery.py`](../../tests/test_module_recovery.py) runs both readers against code in a
MIPS emulator:

- `module_shell.py` talks to the A09/A16 image's own shell code. It reads the flash and memory correctly,
  repeats a read when lines are lost or mixed with log text, and stops when nothing answers.
- `module_adfu.py` uploads and runs the compiled RAM program, and refuses to run a damaged upload. The
  program hands the ROM the same flash settings as the firmware, apart from one-wire mode and a flag that
  related chips use only for writes.

Python stands in for the boot ROM, so its USB commands and its flash functions are untested. So are the
pads and the 3,000,000 baud link.

## Order on the spare unit

Run each step yourself. Steps 1 to 7 write nothing to the flash. **Stop** if a step fails, with two
exceptions:

- **No usable UART0 pads, or no reply in steps 3 to 4:** skip to step 7 and use `identify` only. Without
  the boot ROM copy from step 6, the RAM program is unchecked, so get it reviewed before you run `read`.
- **Step 6 fails:** restart the player. The flash copy from step 4 is already safe. In step 7, use
  `identify` only.

You need a USB serial adapter that supports 3,000,000 baud at the pads' voltage. The examples use
`/dev/ttyUSB0`. Allow access to it until you unplug it:

```bash
sudo setfacl -m u:$USER:rw /dev/ttyUSB0
mkdir -p work/module
```

1. **Photograph** both sides of the board. Look for the module, test pads, and any pads marked TX, RX,
   DP, DM or USB.
2. **Measure** the pads' voltage with the player running, before you connect anything.
3. **Listen.** Connect ground and the adapter's **receive** line only, start this, then restart the player:

   ```bash
   python3 tools/module_shell.py listen /dev/ttyUSB0
   ```

   Readable boot text confirms the pad and the speed. Press Ctrl+C to stop.
4. **Read the flash.** Stop playback. With the player already running, connect the adapter's transmit
   line. Connected earlier, it could hold GPIO5 low and start recovery mode. Then run:

   ```bash
   python3 tools/module_shell.py read /dev/ttyUSB0 work/module/original.bin
   ```

   It reads all 2 MiB twice and writes the file only if both passes match.
5. **Check the copy** ([inputs](../module-flash.md#2-build-the-images) for the checker):

   ```bash
   python3 tools/module_check.py work/module/original.bin
   ```

   `PASS` means at least one slot holds complete firmware. Store a second copy on another disk and record
   its SHA-256. The file contains Bluetooth pairing keys, so do not publish it. Then compare its boot
   code, version blocks and updater with the addresses above, and
   [check that `dump` fits this module](../module-flash.md#2-build-the-images).
6. **Copy the boot ROM** and check the RAM program and the USB commands against it before step 7:

   ```bash
   python3 tools/module_shell.py read /dev/ttyUSB0 work/module/rom.bin --region rom
   ```

7. **Test recovery mode.** Unplug the player's own USB cable first: its main chip uses the same USB ID,
   `10d6:10d6`. Install the two packages below and the [udev rule](../../README.md#quick-start-the-read-only-adfu-dry-run)
   (step 3 there). Connect a cable to the module's USB lines, hold GPIO5 low while the player starts, and
   identify the chip:

   ```bash
   sudo dnf install python3-pyusb gcc-mips64-linux-gnu
   python3 tools/module_adfu.py identify
   ```

   Restart the player. Bluetooth must still work. Then enter recovery mode again and read the flash:

   ```bash
   python3 tools/module_adfu.py read work/module/adfu.bin
   cmp -n $((0x1f8000)) work/module/original.bin work/module/adfu.bin
   ```

   `cmp` must print nothing. It skips the settings area at the end, which changes in normal use.
8. **Write the unchanged original back** through ADFU. This is the first flash write. It has no tool yet
   and needs its own approval. It proves the recovery path before you install a modified image.

If you can reach neither UART0 nor USB, there is no backup before a first flash, and
[gates](avrcp-module-patch.md#gates-before-any-flash) 2 and 3 stay unmet.
