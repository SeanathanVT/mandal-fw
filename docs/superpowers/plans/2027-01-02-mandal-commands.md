# Setup and Player Commands Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One setup script and a `mandal` command that fetches, backs up, builds, flashes and undoes the player part.

**Architecture:** `mandal/` is a thin package over the scripts in `tools/`, which stay unchanged and run as child processes. `device.py` finds the player and switches it to USB recovery, `store.py` keeps the record and the backups, `job.py` runs a script so that closing the terminal cannot interrupt a write, and `cli.py` holds the commands.

**Tech Stack:** Python 3.10 or later, standard library only, `unittest`, Bash. `actions_dump` is built on the user's computer.

**Spec:** `docs/superpowers/specs/2027-01-02-desktop-app-design.md` (slice 1)

## Global Constraints

- The agent never runs `adfu_reboot`, `backup`, `flash` or `undo` against a real player. The maintainer does (Task 5).
- Never commit. Each task ends with `git add` and a printed Conventional Commits message.
- No vendor files and no binaries of other projects in git.
- `actions_flash` is pinned to `aad4d7cccf71affffb7d9b33e5b33bb6901f2167`.
- Linux only in this slice. Other systems stop with `error: only Linux is supported so far`.
- No changes to `tools/adfu_*.py`, `tools/player_patch.py` or `tools/repack.py`.
- Errors are `SystemExit("error: ...")`, as in `player_patch.require`. Messages say what to do next, in plain words.
- PySide6, its lock file and the `app` command belong to slice 2, the `bluetooth` commands to slice 3.
- Full test run: `bash tools/container.sh bash tools/run_tests.sh`. Focused: `python3 -m unittest tests.test_mandal_store -v`.

## Review Focus

1. **The terminal closes during a write.** The write goes on, and the next command knows how it ended. (Task 3)
2. **A new flash after an interrupted one.** Refused, with the `--retry` command to run. A retry writes the interrupted image, also after a new build. (Task 4)
3. **A backup of a patched player.** Never becomes the undo image, and never replaces a stock one. (Task 2)
4. **The player's storage is mounted or busy at the switch.** It is unmounted first. If that fails, no switch. (Task 1)
5. **Flashing straight after a backup, without a restart.** Refused, because recovery only half works then. (Task 4)

---

### Task 1: Find the player and switch it to recovery

**Files:**
- Create: `mandal/__init__.py` (`version()` from the git tag, `ROOT` = the clone as a `Path`), `mandal/device.py`
- Test: `tests/test_mandal_device.py`

**Interfaces:**
- Produces:
  - `mode(sysfs: Path = Path("/sys/bus/usb/devices")) -> str | None`: `"normal"` for `10d6:1101`, `"recovery"` for `10d6:10d6`. Two players connected is an error.
  - `mounted(sysfs: Path = ..., mounts: Path = Path("/proc/mounts")) -> list[str]`: block devices of the `10d6:1101` player that are mounted, such as `/dev/sdb1`.
  - `dump_dir() -> Path`: `$ACTIONS_DUMP_DIR`, else `ROOT/tools/actions_flash`. Error that names `bash tools/setup.sh` if `actions_dump` is not in it.
  - `enter_recovery(timeout: float = 30) -> None`

- [ ] **Step 1: Write the failing tests.** Build a fake sysfs in a temporary directory: `1-2/idVendor`, `1-2/idProduct`, and `1-2/1-2:1.0/host6/target6:0:0/6:0:0:0/block/sdb/sdb1/`.
  - `test_mode`: `normal`, `recovery`, `None` with no player or another vendor, and `SystemExit` with two players.
  - `test_mounted_finds_only_the_players_storage`: mounts holds `/dev/sda1` and `/dev/sdb1`. Result is `["/dev/sdb1"]`. A player mounted without partitions gives `["/dev/sdb"]`.
  - `test_enter_recovery_unmounts_then_switches`: with `subprocess.run` mocked, the calls are `["udisksctl", "unmount", "-b", "/dev/sdb1"]` and then `["./actions_dump", "--id", "10d6:1101", "adfu_reboot"]` with `cwd=dump_dir()`.
  - `test_failed_unmount_does_not_switch`: `udisksctl` returns 1. `SystemExit` with "close every program that uses the player", and no `actions_dump` call.
  - `test_enter_recovery_needs_normal_mode`: `SystemExit` for `None` ("connect the player") and for `"recovery"` ("switch it off, unplug it, switch it on and connect it again").
  - `test_switch_timeout`: the mode never becomes `recovery`. `SystemExit`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_mandal_device -v`. Expected: import error.
- [ ] **Step 3: Implement `mandal/device.py`.** Poll `mode()` every 0.5 s for the timeout. An access error from `actions_dump` must print its output and name `bash tools/setup.sh` for the USB rule.
- [ ] **Step 4: Run the tests.** Expected: OK.
- [ ] **Step 5: Stage.** `feat(cli): find the player and switch it to USB recovery`

### Task 2: The record and the backups

**Files:**
- Create: `mandal/store.py`
- Test: `tests/test_mandal_store.py`

**Interfaces:**
- Produces:
  - `data_dir() -> Path`: `$XDG_DATA_HOME/mandal` if that variable is an absolute path, else `~/.local/share/mandal`. Created with mode 0700.
  - `load() -> dict` and `save(state: dict) -> None`. File `state.json`, written to a temporary file, synced and renamed. A damaged file is an error that names the path, never an empty record.
  - Keys: `backup` `{"path", "sha256"}`, `built` `{"path", "sha256", "version"}`, `installed` `{"version", "sha256", "date"}` (version `"stock"` after an undo), `pending` `{"action", "image", "version", "log"}`.
  - `add_backup(lfi: Path, fw: Path) -> dict`: checks and copies the file to `backups/<sha256>.bin`, sets and returns `backup`.

- [ ] **Step 1: Write the failing tests.**
  - `test_data_dir`: absolute `XDG_DATA_HOME` is used, a relative or empty one is ignored.
  - `test_save_and_load`, `test_damaged_record_is_an_error`.
  - `test_stock_backup_is_kept`: with `firmware/m3pl-20250704.fw`, build the stock image as `tests/test_player_tags.py` or `tests/test_repack.py` does, add it, and compare the copy's hash.
  - `test_patched_backup_is_refused`: the same image with one byte of `MUSIC.AP` changed through `repack.build_lfi(..., files=...)`. `SystemExit` with "already patched", and the earlier `backup` entry is unchanged.
  - `test_patched_version_text_is_refused`: only the version in `CONFIG.BIN` is `MDL-dev`.
  - `test_truncated_backup_is_refused`: the last sector is missing.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_mandal_store -v`. Expected: import error.
- [ ] **Step 3: Implement.** Put `ROOT/tools` on `sys.path` as the tests do. The check is `len(data) == repack.lfi_device_extent(data)`, then `player_patch.check_device(data, player_patch.stock_apps(fw))` and `player_patch.version_span` compared with `STOCK_VERSION`.
- [ ] **Step 4: Run the tests.** Expected: OK.
- [ ] **Step 5: Stage.** `feat(cli): keep backups and the install record in the user's data folder`

### Task 3: Run a script that outlives the terminal

**Files:**
- Create: `mandal/job.py`
- Test: `tests/test_mandal_job.py`

**Interfaces:**
- Consumes: `store.data_dir()`, `device.dump_dir()`.
- Produces:
  - `log_path(name: str) -> Path`: `logs/<timestamp>-<name>.log` in the data folder.
  - `run(script: str, args: list[str], log: Path) -> int`: runs `[sys.executable, "-u", ROOT/"tools"/script, *args]`, shows the log as it grows, returns the exit code.
  - `locked() -> bool`: whether a script is still running.
  - `outcome(log: Path) -> str`: `"done"`, `"not written"` or `"unfinished"`.

Behavior that the signatures do not show:
- The child gets its own session (`start_new_session=True`) and writes to the log file, not to a pipe. `-u` makes sure that the log holds the last line if the computer stops.
- `run` takes an exclusive `fcntl.flock` on `lock` in the data folder and passes the descriptor to the child, so the lock lasts as long as the child. A second `run` is an error: `a write or backup is still running`.
- Ctrl-C sends SIGINT to the child, and `run` keeps waiting. `adfu_flash.py` ignores it once it writes.
- `outcome`: a line that starts with `DONE.` is `done`. Without a line that starts with `Writing.`, a first attempt is `not written`. Everything else is `unfinished`. A log that contains `THE PLAYER IS NOT FINISHED` is always `unfinished`.

- [ ] **Step 1: Write the failing tests** with small scripts in a temporary `tools` directory.
  - `test_output_reaches_log_and_terminal`, `test_exit_code`.
  - `test_child_survives_a_closed_terminal`: start `run` in a helper process, kill the helper with SIGHUP, and check that the log later ends with `DONE.` and that `locked()` is true until then.
  - `test_second_job_is_refused`.
  - `test_ctrl_c_is_passed_on`: the child prints on SIGINT and exits 3. `run` returns 3.
  - `test_outcome`: one log for each rule above, with texts taken from `adfu_flash.NOT_WRITTEN` and `adfu_flash.KEEP_ON`, so that a changed message breaks the test.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_mandal_job -v`. Expected: import error.
- [ ] **Step 3: Implement `mandal/job.py`.** Set `ACTIONS_DUMP_DIR` in the child's environment only for `adfu_*.py` scripts.
- [ ] **Step 4: Run the tests.** Expected: OK.
- [ ] **Step 5: Stage.** `feat(cli): keep a write running when the terminal closes`

### Task 4: The commands and the setup script

**Files:**
- Create: `mandal/cli.py`, `mandal/__main__.py`, `pyproject.toml`, `tools/setup.sh`, `tools/80-actions.rules`
- Modify: `.gitignore` (`.venv/`, `*.egg-info/`, `tools/actions_flash/`)
- Modify docs: `README.md` (Install, Tools), `docs/backup.md`, `docs/recovery.md` section 5, `tools/README.md`
- Test: `tests/test_mandal_cli.py`

**Interfaces:**
- Consumes: everything above.
- Produces: `main(argv: list[str] | None = None) -> int`, and `COMMANDS: dict[str, Callable]`, which the app's parity test reads in slice 2.

| Command | Does |
|---|---|
| `fetch` | `bash tools/fetch_firmware.sh` |
| `backup` | `enter_recovery()`, `adfu_dryrun.py <fw> <data>/sessions`, takes the path from the line `full logical backup: PATH  sha256 HASH`, `store.add_backup` |
| `backup --use PATH` | `store.add_backup` only |
| `build [--version V]` | `player_patch.py <fw> <data>/builds/<timestamp> --from-device <backup> --version V`, default `version()`, records `built` |
| `flash [--yes]` | writes `built` |
| `undo [--yes]` | writes the backup file itself |
| `flash` or `undo` with `--retry session\|restart` | writes the `pending` image |
| `status [--json]` | connection, installed version ("last installed with this tool"), backup, pending write |

Rules for `flash` and `undo`:
- Before anything else, every command settles an old `pending` entry through `job.outcome`: `done` moves it to `installed`, `not written` removes it, `unfinished` keeps it. While `job.locked()`, only `status` works.
- With a `pending` entry, a run without `--retry` is refused and prints the exact retry command. `--retry` without one is refused too, and so is `undo --retry` for an interrupted `flash`, and the reverse.
- Without `--yes`, print what is lost (settings, Bluetooth pairings) and kept (music), "charge the player fully" and "do not unplug it until DONE", and ask for `yes`.
- `pending` is saved before the script starts, and the image's hash is compared with the record first.
- Arguments: `adfu_flash.py <fw> <image> <backup> <data>/sessions --write [--retry ...]`.
- `--retry session` needs recovery mode. `--retry restart` switches from normal mode, or continues in recovery mode.

- [ ] **Step 1: Write the failing tests**, with `device`, `job.run` and `input` mocked.
  - `test_backup_records_the_file_from_the_log`, also with a space in the path.
  - `test_failed_backup_changes_nothing`.
  - `test_build_needs_a_backup`: the message names `mandal backup`.
  - `test_flash_arguments`: the exact argument list above.
  - `test_flash_asks_first`: any answer but `yes` leaves the player in normal mode, with no `pending`.
  - `test_flash_right_after_a_backup_is_refused`: mode `recovery`, no script started.
  - `test_undo_writes_the_backup`: image and backup arguments are the same file, and `installed.version` is `stock` afterwards.
  - `test_changed_image_is_refused`: the built file no longer matches its hash.
  - `test_interrupted_flash`: outcome `unfinished`. `flash` is refused and names `mandal flash --retry session`, and the retry uses the old image even after a new `build`.
  - `test_not_written_clears_pending`.
  - `test_finished_after_the_terminal_closed`: a `pending` entry whose log ends with `DONE.` shows as installed in `status`.
  - `test_every_command_is_documented`: each key of `COMMANDS` is in `README.md` as `mandal <key>`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_mandal_cli -v`. Expected: import error.
- [ ] **Step 3: Implement `mandal/cli.py` and `mandal/__main__.py`.**
- [ ] **Step 4: Run the tests.** Expected: OK.
- [ ] **Step 5: Add `pyproject.toml`.** Build backend `setuptools==84.2.1`, name `mandal`, version `0`, because the real one is the git tag, `requires-python = ">=3.10"`, license `GPL-3.0-only`, packages `["mandal"]`, script `mandal = "mandal.cli:main"`.
- [ ] **Step 6: Write `tools/setup.sh`** in the style of `tools/fetch_firmware.sh`.
  1. Check `git make cc curl bsdtar sha256sum udisksctl arm-none-eabi-as arm-none-eabi-objdump`, the header `libusb-1.0/libusb.h` with `cc -E`, and `python3 -m venv`. List everything missing at once, and print one install command:
     - `dnf`: `git make gcc curl bsdtar udisks2 libusb1-devel arm-none-eabi-binutils-cs python3`
     - `apt-get`: `git make gcc curl libarchive-tools udisks2 libusb-1.0-0-dev binutils-arm-none-eabi python3-venv`
  2. Fetch the pinned commit into `tools/actions_flash`, check it out detached, compare `git rev-parse HEAD`, and run `make`. Skip this if `ACTIONS_DUMP_DIR` is set.
  3. Create `.venv` and run `.venv/bin/pip install --editable .`.
  4. If `/etc/udev/rules.d/80-actions.rules` differs from `tools/80-actions.rules` (the two lines of `docs/backup.md`), show the file and ask before `sudo install -m 644` and the two `udevadm` commands. A "no" prints the commands.
- [ ] **Step 7: Check the script** in the Debian container: without the packages it lists them and exits 1. With them, two runs in a row both succeed, and `.venv/bin/mandal status` prints that no player is connected.
- [ ] **Step 8: Update the docs.** README Install uses `setup.sh` and the commands. `docs/backup.md` and `docs/recovery.md` section 5 show the commands first and keep the direct scripts below. The README still says that there is no release.
- [ ] **Step 9: Run the full tests** in the container. Expected: no `FAIL`, and the `coverage:` line with the same number twice.
- [ ] **Step 10: Stage.** `feat(cli): add the mandal command and a setup script`

### Task 5: Hardware test (maintainer, spare unit)

Each write needs its own approval. The spare has the player patch on it, so this also tests stock over a patched image. Before `backup`, `flash` and `undo`: power switch off, unplug, switch on, connect.

- [ ] `bash tools/setup.sh`, then `.venv/bin/mandal fetch`
- [ ] `mandal backup --use <the spare's stock lfi_full.bin>`. Expected SHA-256: `7bd8be19...`.
- [ ] `mandal backup`. Expected: the read works, and the result is refused as "already patched".
- [ ] `mandal undo`. Expected: `DONE`, and System Info shows `AGP-M3-V1.0`.
- [ ] `mandal backup`. Expected: the same hash as the stock backup.
- [ ] `mandal build`, then `mandal flash`. Expected: `DONE`, and System Info shows `MDL-` and the version that `mandal build` printed.
- [ ] Record the results in `docs/recovery.md` section 6 and `docs/research/STATUS.md`, including that stock over a patched image works.

If a write stops, leave the player connected and switched on, and run the `--retry` command that is shown.
