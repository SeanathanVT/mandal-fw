#!/usr/bin/env bash
# container.sh: run a command in a Linux container that has every tool this repo needs, so that builds do not depend on your system.
#
# The default, Rocky Linux 10, gives the module builds listed in tools/module_patch.py.
# Requirements: podman.
# Usage: bash tools/container.sh COMMAND [ARGUMENT...]
#        MANDAL_SYSTEM=debian bash tools/container.sh ...    another system of tools/containers/
set -euo pipefail

cd "$(dirname "$0")/.."
system=${MANDAL_SYSTEM:-rocky}
echo "preparing the $system container, which takes a few minutes the first time" >&2
podman build --quiet --tag "mandal-$system" - < "tools/containers/$system.Containerfile" >/dev/null
# Without label=disable, SELinux hides the repo from the container.
exec podman run --rm --security-opt label=disable --volume "$PWD":/mandal --workdir /mandal "mandal-$system" "$@"
