# Tools

The [`mandal` command](../README.md#install) runs the scripts for the player part. Each script explains its use at the top of the file. The guides that use them: [backup](../docs/backup.md), [recovery and flashing the player](../docs/recovery.md) and [flashing the Bluetooth module](../docs/module-flash.md).

- [`setup.sh`](setup.sh): install what the `mandal` command needs, and build the USB tool `actions_dump`.
- [`80-actions.rules`](80-actions.rules): the udev rule that allows USB access to the player without sudo.
- [`fwu.py`](fwu.py): decrypt and re-encrypt Actions FWU v3 firmware containers.
- [`repack.py`](repack.py): no-op repack round trip and LFI/UPGRADE.HEX build.
- [`nand_gate.py`](nand_gate.py): the read-only NAND safety gate, proves a flash driver cannot erase or program.
- [`gate_check.py`](gate_check.py): grounds the gate's constants in the real stock flash drivers.
- [`adfu_prep.py`](adfu_prep.py): ADFU session-file prep, chip-record search and image helpers.
- [`adfu_check.py`](adfu_check.py): human-run ADFU prep integration check, no device needed.
- [`adfu_dryrun.py`](adfu_dryrun.py): read-only rehearsal of the ADFU flash procedure.
- [`adfu_flash.py`](adfu_flash.py): **writes** a firmware image to the player over USB and verifies it (tested on one unit, with its own firmware and patched images). Read [recovery](../docs/recovery.md#5-stock-reflash-test) first.
- [`player_patch.py`](player_patch.py): build a firmware image that shows song titles from tags, plays albums in track order and sends full song info to Bluetooth receivers, from the stock firmware and a backup of the unit (tested on one unit).
- [`module_patch.py`](module_patch.py): build Bluetooth module update files, including the AVRCP metadata patch (tested on one unit).
- [`module_shell.py`](module_shell.py): read the module's flash or boot ROM through its debug shell, with the case open.
- [`module_adfu.py`](module_adfu.py): read the module's flash over its own USB lines in recovery mode, with the case open.
- [`module_dump.py`](module_dump.py): read the module's flash over Bluetooth once the `dump` image runs on it.
- [`module_trace.py`](module_trace.py): read the AVRCP and volume log of the `avrcp-debug` image over Bluetooth.
- [`receiver_check.py`](receiver_check.py): check with a Linux laptop what the player sends to a Bluetooth receiver, step by step.
- [`fetch_firmware.sh`](fetch_firmware.sh): download the stock files that the patchers and tests need, checked by hash.
- [`run_tests.sh`](run_tests.sh): run every test in parallel, and check that the tests run every instruction of the patches. Each pull request runs it on GitHub, on Debian, Rocky Linux and Fedora.
- [`container.sh`](container.sh): run a command in a container with every tool this repo needs, with Podman or, on a Mac, Apple's `container`.
- [`module_check.py`](module_check.py): check that a module flash dump holds complete firmware and that an update fits it, and rebuild the original as an update file.
- [`bootstrap-dev-env.sh`](bootstrap-dev-env.sh): install the reverse engineering tools (Ghidra and others) on Rocky Linux.
