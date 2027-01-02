#!/usr/bin/env bash
# setup.sh: install what the mandal command needs, and build the USB tool actions_dump from its own repository.
#
# It asks before every step that needs sudo, and can be run again at any time. Linux only.
# Usage: bash tools/setup.sh
#        ACTIONS_DUMP_DIR=DIR bash tools/setup.sh    use an actions_dump you have built in DIR, also set for mandal
set -euo pipefail

cd "$(dirname "$0")/.."
REPO=https://github.com/ilyakurdyukov/actions_flash.git
COMMIT=aad4d7cccf71affffb7d9b33e5b33bb6901f2167
RULES=/etc/udev/rules.d/80-actions.rules

if [ "$(uname -s)" != Linux ]; then echo "error: only Linux is supported so far" >&2; exit 1; fi

as_root() { if [ "$(id -u)" = 0 ]; then "$@"; else sudo "$@"; fi; }

# ask QUESTION: no if nobody can answer
ask() {
    local answer
    read -r -p "$1 [y/N] " answer || { echo; return 1; }
    [[ $answer == [yY]* ]]
}

missing() {
    local tool
    for tool in git make cc curl bsdtar sha256sum udisksctl arm-none-eabi-as arm-none-eabi-objdump python3; do
        command -v "$tool" >/dev/null || echo "$tool"
    done
    if command -v cc >/dev/null && ! echo '#include <libusb-1.0/libusb.h>' | cc -E - >/dev/null 2>&1; then echo "libusb headers"; fi
    if command -v python3 >/dev/null && ! python3 -c 'import ensurepip, sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
        echo "python3 3.10 or later with venv"
    fi
}

lacking=$(missing)
if [ -n "$lacking" ]; then
    printf 'Missing:\n%s\n' "$lacking"
    if command -v dnf >/dev/null; then
        install=(dnf install git make gcc curl bsdtar udisks2 libusb1-devel arm-none-eabi-binutils-cs python3)
    elif command -v apt-get >/dev/null; then
        install=(apt-get install git make gcc curl libarchive-tools udisks2 libusb-1.0-0-dev binutils-arm-none-eabi python3-venv)
    else
        echo "error: install these with your package manager, then run this script again" >&2
        exit 1
    fi
    if ! ask "Run this with sudo? ${install[*]}"; then echo "error: install the missing packages, then run this script again" >&2; exit 1; fi
    as_root "${install[@]}"
    lacking=$(missing)
    if [ -n "$lacking" ]; then printf 'error: still missing:\n%s\n' "$lacking" >&2; exit 1; fi
fi

if [ -n "${ACTIONS_DUMP_DIR:-}" ]; then
    if [ ! -x "$ACTIONS_DUMP_DIR/actions_dump" ]; then echo "error: no actions_dump in $ACTIONS_DUMP_DIR" >&2; exit 1; fi
else
    dir=tools/actions_flash
    if [ ! -d "$dir/.git" ]; then git init --quiet "$dir"; fi
    if [ "$(git -C "$dir" rev-parse --verify --quiet HEAD || true)" != "$COMMIT" ]; then
        git -C "$dir" fetch --quiet --depth 1 "$REPO" "$COMMIT"
        git -C "$dir" checkout --quiet --detach "$COMMIT"
    fi
    make -C "$dir"
fi

python3 -m venv .venv
.venv/bin/pip install --quiet --disable-pip-version-check --editable .

if ! cmp --silent tools/80-actions.rules "$RULES"; then
    printf '\nThis rule allows USB access to the player without sudo:\n'
    cat tools/80-actions.rules
    if ask "Install it with sudo as $RULES?"; then
        as_root install -m 644 tools/80-actions.rules "$RULES"
        as_root udevadm control --reload-rules
        as_root udevadm trigger
    else
        echo "Without it, backup and flash are refused. Run this script again to install it."
    fi
fi

printf '\nReady. Now run:\n  source .venv/bin/activate\n  mandal --help\n'
