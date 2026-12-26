# Module backup and recovery through the board

How to read the ATS2851 module's original firmware, and write it back, without going through the
player. This needs the case open. **Nothing here has run on hardware.**

Date: 2026-12-26. Addresses are in the A09/A16 image: `zephyr.bin` at `0xbf000000`, `mbrec.bin` at
`0xbfc38000`. **Confirmed** below means confirmed in that image. That the M3PL's own module matches it
is a **Hypothesis** until its flash is read.

---

## Result

| Route | Read | Write back | What is missing |
|---|---|---|---|
| Debug shell on UART0 | Yes, built-in command | Yes, but not for recovery: it needs a module that starts | Two reachable pads |
| ADFU over the module's USB | Likely, with a small RAM program | Likely, the same way | Reachable USB lines, and a tested RAM program |
| Clip on the flash chip | No | No | The flash is inside the module chip ([bluetooth.md](bluetooth.md)) |

Try the shell first. It needs no new code on the module, and its read command changes nothing.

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
  output should be the raw encrypted flash. The SDK's scripts put the module name `kernel` in front of
  such commands (`kernel reboot adfu`).
- **It can read memory.** **Confirmed** (`mdw`, `mdb`). **Hypothesis:** this can also copy the chip's
  boot ROM at `0xbfc00000`, which would show what the chip does when the first boot block is damaged.
- **It can also do damage.** `flash ... erase`, `flash ... write` and `mww` are in the same shell. Use a
  script that can only send the read command, not a keyboard.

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
| Boot block missing or damaged | Nothing | **Hypothesis.** The vendor's ATS2833 flasher erases the boot block first and writes it last, which only makes sense if that ROM falls back to ADFU |

GPIO5 matters most: it works for any system image that hangs or crashes, as long as the boot block is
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

## Public tools checked

| Project | Useful here | Usable as is |
|---|---|---|
| [ats2833-and-family-firmware-tools](https://github.com/scottmconway/ats2833-and-family-firmware-tools) | USB client, double-read backup, checked writes, the cipher matrix already used here | **No.** Its helper is C-SKY code, the module is MIPS, and it refuses MIPS helper addresses |
| [uboom-flasher](https://github.com/jcll/uboom-flasher) | Vendor write order, protocol notes | No, same C-SKY helper |
| [actions-adfu](https://github.com/sonigeez/actions-adfu) | ROM command layout; USB switch to ADFU | **No.** Its loader comes from ATS30xx packages (ARM) and it has no flash read |
| [actions-adfu-tool](https://github.com/BlackLikeaCat/actions-adfu-tool) | Read-only MIPS RAM program, boot ROM dump | Not as is: tested on one other MIPS chip, with different ROM commands |
| [zephyr-ats2853p2](https://github.com/Betonchero/zephyr-ats2853p2) | SDK source for the shell, USB and boot flow | No, C-SKY build |

`ats2833-and-family-firmware-tools` reports that Anker's V053 package carries a MIPS helper for an
apparent ATS2825. It is untested on an ATS2851, and a vendor helper can also write, so a read-only
program of our own is the safer first choice.

## Order on the spare unit

Each step needs the human. **Stop** at the first one that fails.

1. Photograph both sides of the board. Look for the module, test pads, and any pads marked TX, RX, DP,
   DM or USB.
2. With the player running, measure the pads' voltage before connecting anything. Use an adapter of the
   same level that supports 3,000,000 baud.
3. Connect ground and the adapter's **receive** line only. Restart the player and look for boot text.
4. Connect the transmit line and read the whole flash twice. Both reads must match.
5. Decrypt the copy. Check its boot code, version blocks and updater against the addresses above.
6. Enter ADFU, send only `CC`, and restart the player. Bluetooth must still work.
7. Read the flash again through ADFU. It must match step 4, except for the settings area.
8. Write the unchanged original back through ADFU. This is the first flash write and needs its own
   approval. It proves the recovery path before any modified image is installed.

If neither UART0 nor USB is reachable, there is no backup before a first flash, and
[gates](avrcp-module-patch.md#gates-before-any-flash) 2 and 3 stay unmet.
