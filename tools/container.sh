#!/usr/bin/env bash
# container.sh: run a command in a Linux container that has every tool this repo needs, so that builds do not depend on your system.
#
# The default, Debian 13, gives the module builds listed in tools/module_patch.py. So does rocky, but on a PC it needs a CPU with x86-64-v3.
# Requirements: podman, or Apple's container on a Mac (start it first: container system start).
# Usage: bash tools/container.sh COMMAND [ARGUMENT...]
#        MANDAL_SYSTEM=rocky bash tools/container.sh ...    another system of tools/containers/
set -euo pipefail

cd "$(dirname "$0")/.."
system=${MANDAL_SYSTEM:-debian}
if command -v podman >/dev/null; then
    engine=podman
    progress=(--quiet)
    options=(--rm --security-opt label=disable)  # else SELinux hides the repo from the container
elif command -v container >/dev/null; then
    engine=container
    progress=(--progress plain)  # --quiet hangs in version 1.8.0, https://github.com/apple/container/issues/2387
    options=(--rm --memory 4g)  # the default of 1 GB can be too little for the tests
else
    echo "error: install podman, or Apple's container on a Mac" >&2
    exit 1
fi
echo "preparing the $system container with $engine, which takes a few minutes the first time" >&2
"$engine" build "${progress[@]}" --tag "mandal-$system" --file "tools/containers/$system.Containerfile" tools/containers >&2
exec "$engine" run "${options[@]}" --volume "$PWD":/mandal --workdir /mandal "mandal-$system" "$@"
