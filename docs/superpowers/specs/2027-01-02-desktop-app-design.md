# Mandal desktop app: design

## Context

Installing Mandal takes several scripts, a self-built USB tool and hand-compared hashes. The goal is a point-and-click option for less technical M3PL owners. The command line stays the main path, and the app is a thin window on top of it.

Everything runs from a clone of this repo. There are no packaged downloads, and Mandal distributes no binaries of other projects.

## Decisions

Decided by the maintainer:

- The command line and the app have the same features for owners.
- Other projects are fetched and built on the user's computer, not shipped.
- Player part first and complete by itself. Bluetooth is an optional second step with its own risk screen.
- First install uses two USB sessions: read-only backup, restart, then write.
- Linux, then macOS, then Windows. Each is listed only after a real hardware test.
- Python and Qt (PySide6).
- `tools/setup.sh` clones and builds `actions_flash` automatically. It has no licence, so Mandal never ships a copy.

Proposed here:

- The clone is pinned to one commit.
- A `pyproject.toml` declares the `mandal` command, and PySide6 as an optional dependency that only the app needs. Both go into a virtual environment inside the clone, from a lock file with hashes.
- Backups and the saved record go in the user's data folder (`$XDG_DATA_HOME/mandal`, by default `~/.local/share/mandal`, and `~/Library/Application Support/Mandal` on macOS). `git clean -dfx` in the clone would delete them from `work/`.
- Only firmware 20250704 is accepted, as in `player_patch.py`.

**Limit:** the user still has to clone the repo, install a few system packages and run one setup command. After that, everything is point and click.

## Setup

```bash
bash tools/setup.sh       # once
.venv/bin/mandal app      # the window
.venv/bin/mandal --help   # the same steps on the command line
```

`setup.sh` checks for git, make, a C compiler, libusb, the arm-none-eabi binutils and bsdtar, and prints the install command for what is missing. It then builds `actions_dump`, creates the virtual environment, and offers to install the udev rule from the backup guide, which needs sudo. It can be run again safely.

## Commands

| Command | App | Runs |
|---|---|---|
| `fetch` | Get ready | `fetch_firmware.sh` |
| `backup [--use PATH]` | Back up, or choose an existing backup | switch to USB recovery, `adfu_dryrun.py` |
| `build` | part of Install | `player_patch.py` |
| `flash [--retry session\|restart]` | Install, Try again | switch to USB recovery, `adfu_flash.py` |
| `undo [--retry session\|restart]` | Undo | the same, with the backup as the image |
| `bluetooth build [--remove] [--version-code N]` | Bluetooth, Remove Bluetooth patch | `module_patch.py avrcp` or `stock`, in the container |
| `bluetooth card PATH` | Copy to card | copy as `BTUPG.HEX` and compare |
| `status` | Home | the saved record |
| `app` | | opens the window |

The commands remember the paths, the backup, what was last installed and the last Bluetooth version code in the user's data folder. The scripts in `tools/` keep working as they do today. Debug images, module read-outs, the receiver check, open-case tools and overrides stay there only.

A test fails if an owner command has no button in the app.

Safety rules in the commands, so that both paths have them:

- `backup` and `flash` start only from normal mode, because recovery half works after a backup. Only `--retry` starts from recovery.
- The player's storage is unmounted before the switch.
- A backup of a patched player is refused as the undo image.
- `--retry` always writes the image of the interrupted write.

## App

```
AGPTEK M3PL                          ● Connected
Player      Stock 20250704                 [Install]
Bluetooth   Not installed (optional)       Install the player part first
Backup      None yet
```

- **Install** is a sequence of screens: what is lost and kept, back up, restart the player, write, restart and check System Info.
- **Progress** is shown by step ("5 of 7, writing"), because `actions_dump` gives no percentage.
- **If writing fails**, one message fills the window: "Leave it plugged in and switched on", with **Try again**.
- **Bluetooth** has a risk screen with a tick box, then one screen per step of the [module guide](../../module-flash.md).
- The app starts each command as its own process with the output in a log file, so that closing or crashing the window cannot interrupt a write.

## Slices

1. **Setup and commands** for the player part. *Exit:* backup, install and undo on the spare through the commands.
2. **App** for the player part, starting with mockups. *Exit:* the same through the window.
3. **Bluetooth**, commands and screens together.
4. **macOS**, read-only backup first. Windows needs a test machine.

## CI

The existing workflow already runs the command tests on every pull request, because `run_tests.sh` picks up every `tests/test_*.py`. To add after the hardware test of slice 1:

- `setup.sh` from nothing on Debian and Fedora: it installs the packages, builds `actions_dump`, and a second run changes nothing.
- The commands without a player: `fetch`, `backup --use` with the stock image, `build` and `status`, and `flash` must refuse.
- `shellcheck` for the scripts in `tools/`.

Slice 2 adds the app's screens without a display, and slice 4 a macOS runner. No CI job can test USB, so each release still needs a hardware test.

## Blockers before recommending it to users

1. Writing stock back over a patched image is untested. Slice 1 tests it.
2. Flashing `avrcp` directly onto an original module is untested, and so is the `stock` module image. The first needs another stock unit and cannot be undone.
3. Only one unit has been flashed. The app says so.

## Left out

Packaged downloads, our own USB code, prebuilt patches, app updates, translations, choosing single patches.
