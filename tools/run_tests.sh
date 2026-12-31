#!/usr/bin/env bash
# run_tests.sh: run every test in parallel, one job per class. A skipped test is a failure, because it means a missing input.
# So is an instruction of a patch that no test runs, see tests/patch_coverage.py.
#
# Requirements: the files from tools/fetch_firmware.sh and the packages of a file in tools/containers/. tools/container.sh has them.
# Usage: bash tools/run_tests.sh [JOBS]
set -euo pipefail

cd "$(dirname "$0")/.."
notes=$(mktemp -d)
trap 'rm -rf "$notes"' EXIT
export notes
run_one() {
    local out
    if out=$(python3 tests/patch_coverage.py run "$notes" "$1" 2>&1) && ! grep -q 'skipped=' <<<"$out"; then
        echo "ok    $1  $(grep -E '^Ran ' <<<"$out")"
    else
        printf 'FAIL  %s\n%s\n' "$1" "$out"
        return 1
    fi
}
export -f run_one

# TestUpdate has the longest tests, so it is split and goes first.
python3 - <<'PY' | xargs -P "${1:-$(nproc)}" -I{} bash -c 'run_one {}'
import sys
import unittest
from pathlib import Path

sys.path.insert(0, "")


def tests(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from tests(item)
        else:
            yield item.id()


suite = unittest.defaultTestLoader.loadTestsFromNames("tests." + p.stem for p in Path("tests").glob("test_*.py"))
jobs = {i if ".TestUpdate." in i else i.rpartition(".")[0] for i in tests(suite)}
print(*sorted(jobs, key=lambda j: ("test_power_loss" not in j, ".TestUpdate" not in j, j)), sep="\n")
PY
python3 tests/patch_coverage.py report "$notes"
