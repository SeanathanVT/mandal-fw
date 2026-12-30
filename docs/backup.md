# Back up the player (read-only)

This dry-run of a flash reads the whole firmware image off the player over ADFU, its USB recovery mode, and never writes to NAND. It is the verified backup the project requires before any patch work. You need the stock `.fw` (see [firmware-manifest.md](firmware-manifest.md)), a Linux machine, and the player. The commands are for Fedora; the package names are RHEL-family.

## 1. Install the dependencies

```bash
sudo dnf install git make gcc libusb1-devel arm-none-eabi-binutils-cs bsdtar
```

## 2. Build `actions_dump`

The repo is `actions_flash`; `make` builds the `actions_dump` binary.

```bash
git clone https://github.com/ilyakurdyukov/actions_flash.git ~/actions_flash
cd ~/actions_flash
make
```

## 3. Allow USB access without sudo (one-time)

```bash
sudo tee /etc/udev/rules.d/80-actions.rules >/dev/null <<'EOF'
SUBSYSTEMS=="usb", ATTRS{idVendor}=="10d6", ATTRS{idProduct}=="10d6", MODE="0666", TAG+="uaccess"
SUBSYSTEMS=="usb", ATTRS{idVendor}=="10d6", ATTRS{idProduct}=="1101", MODE="0666", TAG+="uaccess"
EOF
sudo udevadm control --reload-rules && sudo udevadm trigger
```

## 4. Cold-boot the player and switch it into ADFU

Power switch off, wait a few seconds, on. Let it reach normal mode, then connect USB.

```bash
lsusb | grep 10d6                      # expect 10d6:1101 (normal)
cd ~/actions_flash
./actions_dump --id 10d6:1101 adfu_reboot
lsusb | grep 10d6                      # now 10d6:10d6 (ADFU)
```

## 5. Run the dry-run

From the repo root, set `ACTIONS_DUMP_DIR` to your build directory and run it. Quote the firmware path if the extracted filename contains spaces.

```bash
export ACTIONS_DUMP_DIR=~/actions_flash
python3 tools/adfu_dryrun.py <stock.fw> work/
```

When it finishes, power switch off, unplug, replug, on. The read session leaves recovery half-working until you do.
