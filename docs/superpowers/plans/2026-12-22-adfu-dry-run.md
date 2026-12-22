# M3PL Read-Only ADFU Dry-Run Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the read-only ADFU session tooling (`tools/adfu_prep.py` + `tools/adfu_dryrun.py`) that prepares and rehearses a verified read-only NAND (LFI) backup of the AGPTEK M3PL, reusing the merged `repack.py` / `fwu.py` / `nand_gate.py`.

**Architecture:** Two stdlib-only Python tools plus a human-run integration check. `adfu_prep.py` holds the portable session-file logic (chip-record search, MFP/pin config, BREC and FWSC image builders, session-file extraction); `adfu_dryrun.py` orchestrates the device session through a built `actions_dump`, scan-first because the fitted NAND ID is only known after the hardware scan. The fail-closed `nand_gate` (merged) proves the selected driver read-only before it is ever loaded. The real device session is run by the human (hard rule 1); everything else is testable here.

**Tech Stack:** Python 3 (stdlib only: `sqlite3`, `struct`, `subprocess`, `re`, `argparse`, `pathlib`, `datetime`, `unittest`). External: a built `actions_dump` checkout (ilyakurdyukov), `arm-none-eabi-objdump` (gate), libusb. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-22-adfu-dry-run-design.md` (the plan argues from the spec; the executor reads both). RE/safety background: `docs/research/adfu-dump-design.md`. Port source (reference only, git-ignored): `work/ref/a02/{adfu_prep,adfu_dryrun,paths}.py`.

## Global Constraints

- Hard rule 1: the human executes the device session; the agent only prepares and reviews. No code path in these tools writes to NAND.
- Hard rule 4: never commit vendor binaries. The 12 drivers, `flash_id.bin`, `nandhwsc.bin`, `ADFUS.BIN`, and the stock `.fw` live under `work/` (git-ignored). Committed code reads them by path; committed tests use synthetic fixtures only.
- Hard rule 7 / AGENTS.md: never commit on the user's behalf. Every task ends by staging with `git add` and printing a Conventional Commits message; the human runs `git commit`.
- Firmware is untrusted: analyze under `work/` only; never run an extracted binary on the host.
- Fail closed: any unexpected answer, gate failure, or unresolved value stops the session; nothing passes silently.
- Match the house style of `tools/fwu.py` / `tools/repack.py` / `tools/nand_gate.py`: stdlib only, `%`-formatting or f-strings as the neighboring file uses, `argparse` positional args, `unittest` (not pytest).
- Test command (project): `python3 -m unittest discover -s tests`. Focused: `python3 -m unittest discover -s tests -k <Name>`.
- Gate integration (human-run, real drivers): `python3 tools/gate_check.py` must stay 12/12 PASS after any change to `nand_gate.py` (this plan does not modify `nand_gate.py`).

## Review Focus

Failure modes the spec implies that no single task's happy-path test exercises; each is pinned by a test in the owning task below.

1. **Unknown NAND ID.** The hardware scan reports a NAND ID absent from `flash_id.bin`. Expected: `search_id` raises (fail closed), it never defaults to a driver. (Task 1)
2. **Gate failure on the selected driver.** Expected: the session stops before the driver is loaded; an unproven driver is never sent to the player. (Task 3)
3. **Malformed `actions_dump` output.** Output is not a hexdump, or contains `failed`/`unexpected`. Expected: `run` stops the session. (Task 3)
4. **HW-scan answer wrong.** The scan reply lacks the `HW` magic or its param address differs from the expected chip-record slot. Expected: stop. (Task 3)
5. **Legitimate head difference.** The read-back LFI head differs from the rebuild only in per-unit fields (serial `0x4F`, UID `0x50`, capacity). Expected: NOT a stop; the backup is still produced and the diff is reported. (Task 3)

---

### Task 1: Chip-record search (`search_id`) + helpers

The driver-selection logic, ported from `work/ref/a02/adfu_prep.py:33-53`. Pure: takes the `flash_id.bin` bytes and an 8-byte ID, returns the matching 128-byte record and the flash type. This is the highest-risk logic (a wrong table picks the wrong driver), so it gets its own tests and its own reviewer gate.

**Files:**
- Create: `tools/adfu_prep.py`
- Test: `tests/test_adfu_prep.py`

**Interfaces:**
- Consumes: nothing (first task).
- Produces:
  - `search_id(flash_id_bin: bytes, id8: bytes) -> tuple[bytes, int]` — returns `(record, flash_type)`; raises `ValueError` if no record matches.
  - `align(b: bytes, n: int) -> bytes` — right-pad `b` with `\0` to a multiple of `n`.
  - `file_by_key(db, table: str, name: str) -> bytes` — `dict(db.files(table))[name]`.
  - Module constants: `FLASH_TYPE_DEFAULT = 0xF644`, `FWSC_ADDR = 0x11E000`, `HWSC_ADDR = 0x11E000`, `NAF_PARAM_ADDR = 0x125400` (all ATJ2157-family; `NAF_PARAM_ADDR` and the ID-field length are confirmed from the hardware scan, see Review Focus and Task 3).

- [ ] **Step 1: Write the failing tests**

```python
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import adfu_prep


def _record(manuf, d5, id8=b"\x00" * 8, gated=True):
    """One 128-byte flash_id record: id8 at [0:8], manuf at [0], d5 at [5],
    gate bit rec[22]&8, zero-filled."""
    rec = bytearray(128)
    rec[0:8] = id8
    rec[0] = manuf
    rec[5] = d5
    rec[22] = 8 if gated else 0
    return bytes(rec)


class TestSearchId(unittest.TestCase):
    def test_exact_match_returns_record_and_type(self):
        # manuf 0x89 -> 0xF651 (gated); first record sits at offset 512
        fid = b"\x00" * 512 + _record(0x89, 0x00)
        rec, ftype = adfu_prep.search_id(fid, b"\x00" * 8)
        self.assertEqual(ftype, 0xF651)
        self.assertEqual(len(rec), 128)

    def test_wildcard_record_matches(self):
        # rec id bytes 0xFF match any id8
        fid = b"\x00" * 512 + _record(0x2C, 0x00, id8=b"\xff" * 8)
        _, ftype = adfu_prep.search_id(fid, b"\x11\x22\x33\x44\x55\x66\x77\x88")
        self.assertEqual(ftype, 0xF649)  # manuf 0x2C

    def test_ungated_record_defaults(self):
        # rec[22]&8 clear -> FLASH_TYPE_DEFAULT regardless of manuf
        fid = b"\x00" * 512 + _record(0x89, 0x00, gated=False)
        _, ftype = adfu_prep.search_id(fid, b"\x00" * 8)
        self.assertEqual(ftype, adfu_prep.FLASH_TYPE_DEFAULT)

    def test_unknown_id_raises(self):
        # no record has a matching id8 -> fail closed
        fid = b"\x00" * 512 + _record(0x89, 0x00, id8=b"\x01\x02\x03\x04\x05\x06\x07\x08")
        with self.assertRaises(ValueError):
            adfu_prep.search_id(fid, b"\x00" * 8)

    def test_align_pads(self):
        self.assertEqual(adfu_prep.align(b"ab", 4), b"ab\0\0")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest discover -s tests -k TestSearchId`
Expected: FAIL / error, `adfu_prep` not defined (or `search_id` missing).

- [ ] **Step 3: Implement `search_id`, `align`, `file_by_key` and the constants**

Port the a02 logic verbatim (`work/ref/a02/adfu_prep.py:33-53,72-77`): iterate 128-byte records from offset 512, an id byte matches when `rec[i] == 0xFF or rec[i] == id8[i]`; if the first match has `rec[22] & 8` clear return `(rec, FLASH_TYPE_DEFAULT)`, else walk the manufacturer table (`(m == 0xAD and d5 & 7 == 3, 0xF645)`, `(m == 0x98, 0xF646)`, `(m == 0xAD and d5 & 7 == 4, 0xF647)`, `(m == 0xAD and d5 & 15 == 10, 0xF655)`, `(m == 0xEC and d5 & 7 == 4, 0xF648)`, `(m == 0x2C, 0xF649)`, `(m == 0x89, 0xF651)`, `(m == 0x45 and d5 == 0x57, 0xF650)`, `(m == 0x45 and d5 == 0x50, 0xF652)`, `(m == 0x45 and d5 == 0x56, 0xF653)`, `(m == 0x45 and d5 & 15 == 1, 0xF654)`) returning the first hit, else `FLASH_TYPE_DEFAULT`; no match raises `ValueError("NAND ID %s not in FLASH_ID.BIN" % id8.hex())`. `align` and `file_by_key` copy `work/ref/a02/adfu_prep.py:72-77`. Add a one-line comment that the manufacturer table is the a02 table, validated offline against the M3PL `flash_id.bin` in Task 4.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest discover -s tests -k TestSearchId`
Expected: PASS (5 tests).

- [ ] **Step 5: Stage and hand over the commit**

```bash
git add tools/adfu_prep.py tests/test_adfu_prep.py
```

Print for the human: `feat(tools): add M3PL chip-record search and prep helpers` with bullets (port of a02 search_id/align/file_by_key; fail-closed on unknown ID; a02 manufacturer table, offline-validated in Task 4). The human runs `git commit`.

---

### Task 2: Image builders (`mfp_data`, `fwsc_image`, `brec_image`)

The DB-driven session-file builders, ported from `work/ref/a02/adfu_prep.py:56-109`. They read M3PL values through the merged `repack.FirmwareDB` (`.value` / `.files`), so they are tested against a synthetic in-memory fixture DB, never the git-ignored stock firmware.

**Files:**
- Modify: `tools/adfu_prep.py`
- Test: `tests/test_adfu_prep.py`

**Interfaces:**
- Consumes: `repack.FirmwareDB` (merged; `.value(table) -> value|None`, `.files(keyword) -> list[(name, bytes)]`), `search_id`, `align`, `file_by_key` (Task 1).
- Produces:
  - `mfp_data(db) -> bytes` — 64 bytes of pin-config values (all `\xff` when `INF_PARSE_CONFIG_INDEX`/`CFGF` absent).
  - `fwsc_image(db, driver: bytes, brec_cap: int, lfi_sectors: int) -> bytes` — stock `driver` bytes with the vendor header patches applied.
  - `brec_image(db, lfi_sectors: int, flash_type: int) -> tuple[bytes, bytes]` — returns `(brec, res)`.
  - Re-exported from `repack`: nothing new; `adfu_prep` imports `repack` for `FirmwareDB` typing only if needed.

- [ ] **Step 1: Write the failing tests**

Build a fixture DB in the test by writing a tiny SQLite schema (tables `FileTable(Keyword,FileName,File)`, plus the `INF_*` scalar tables `mfp_data`/`fwsc_image`/`brec_image` read), serializing it to bytes, and wrapping with `repack.FirmwareDB(body)`. Assert:
- `mfp_data` returns 64 bytes; all `\xff` when `INF_PARSE_CONFIG_INDEX`/`CFGF` are absent.
- `fwsc_image` sets `f[2] = 0` (erase flag), `f[6:8] = brec_cap`, `f[8:12] = lfi_sectors`, `f[128:192] = mfp_data`, and `f[253/254/255]` from `INF_PROG_SPEEDUP`/`INF_FWSC_IC_CHECK`/`INF_AUTOREBOOT` when present.
- `brec_image` returns a 1024-aligned `brec` whose `+0x40..+0x80` equals `mfp_data`, and a `res` from the `WELD` file.

Use exact expected values in the assertions (pin the byte offsets above). Do not read any file under `work/`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest discover -s tests -k TestImageBuilders`
Expected: FAIL / error (functions missing).

- [ ] **Step 3: Implement the three builders**

Port `work/ref/a02/adfu_prep.py:56-109` verbatim, changing only the module import (`a02fw` -> nothing; the builders take a `db` object with `.value`/`.files`, which `repack.FirmwareDB` already provides). Keep the exact offsets: `mfp_data` reads `INF_PARSE_CONFIG_INDEX` (zfill(5), `cnt=int(idx[0:2])`, `start=int(idx[2:5])`) and the `CFGF` file; `fwsc_image` applies the header patches listed in the test; `brec_image` selects the `BREC` row whose `NumberD == flash_type`, aligns to 1024, places the `PLOG` welcome at `0x1000`, packs the size fields, sets `brec[24]` from `INF_REC_RDN_SUPPORT`, `brec[64:128]` from `mfp_data`, `brec[8:12]` from `lfi_sectors`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest discover -s tests -k TestImageBuilders`
Expected: PASS.

- [ ] **Step 5: Stage and hand over the commit**

```bash
git add tools/adfu_prep.py tests/test_adfu_prep.py
```

Print for the human: `feat(tools): add M3PL BREC/FWSC/MFP image builders` (port of a02 prep builders over the merged FirmwareDB; fixture-DB tests, no vendor files). The human runs `git commit`.

---

### Task 3: Dry-run orchestration (`adfu_dryrun.py`)

The scan-first session, ported from `work/ref/a02/adfu_dryrun.py`, with the three M3PL changes the spec pins: scan-first driver selection, the M3PL DB's own `ADFUS.BIN` as loader, and an unconditional ISO-8601-tagged backup. The session sequence is a function that takes a `runner` callable so the ordering and validation are testable without a device or subprocess mocking; `main()` injects the real `actions_dump` subprocess runner.

**Files:**
- Create: `tools/adfu_dryrun.py`
- Test: `tests/test_adfu_dryrun.py`

**Interfaces:**
- Consumes: `adfu_prep` (`search_id`, `fwsc_image`, `brec_image`, `mfp_data`, constants), `repack` (`FirmwareDB`, `build_lfi`, `sha256`), `nand_gate` (`patch_driver`, `scan_nand_gate`, `GateFailedError`), `fwu` (`get_key`, `decrypt_body`, `FWU_SIG`, `SIG2_V3`).
- Produces:
  - `hexdump_bytes(out: str) -> bytes` — parse `actions_dump` hexdump lines (`^((?:[0-9a-f]{2} ){1,16})\s*\|`).
  - `run(args: list[str], what: str) -> str` — subprocess runner: `["./actions_dump", "--wait", "20", "chip", <chip_id>, "timeout", "60000"] + args` in the actions_dump dir; stops (`SystemExit`) on nonzero rc or `failed`/`unexpected` in output.
  - `dryrun(runner, db, files: dict[str, bytes], workdir: Path, chip_id: str) -> dict` — the session sequence; returns `{"backup": Path, "sectors_differ": int, "lfi_sha256": str}`. `runner(args, what) -> str` is injected.
  - `main()` — argparse (`fw`, `workdir`, `--chip-id` default `"2157"`, `--adfus` default the DB's `ADFUS.BIN`); builds the real runner and calls `dryrun`.
  - `ADFU_LOAD_ADDR = 0x118000`, `ADFUS_DB_KEYWORD = "ADFUS"`.

- [ ] **Step 1: Write the failing tests**

`tests/test_adfu_dryrun.py` drives `dryrun` with a fake `runner` that returns canned hexdumps keyed by the subcommand in `args`. Pin these cases (each maps to a Review Focus line):
- Happy path: loader -> HW scan (`b"HW" + ... + NAND id + param`) -> driver+chip record -> LFI head -> full LFI; assert the backup file is written, `sectors_differ` and `lfi_sha256` are returned, and the runner saw the commands in order.
- **Review Focus 1/4:** HW-scan reply without the `HW` magic, or with a param address != `adfu_prep.NAF_PARAM_ADDR` -> `dryrun` raises/stops before loading the driver.
- **Review Focus 2:** selected driver fails `nand_gate` (fake a `GateFailedError` from a patched-in gate, or point at a driver the gate rejects) -> stop before the load step; assert the load command was never issued.
- **Review Focus 3:** `runner` output containing `failed` -> `run`/`dryrun` stops.
- **Review Focus 5:** full LFI whose head differs from the expected image only in `0x4F..0x80` -> backup still written, no stop, diff reported.
- Backup path is `workdir`-rooted and timestamped (ISO 8601); two calls do not collide (assert distinct names or an explicit error on same-instant collision).

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest discover -s tests -k TestDryrun`
Expected: FAIL / error (`adfu_dryrun` missing).

- [ ] **Step 3: Implement `hexdump_bytes`, `run`, `dryrun`, `main`**

Port `work/ref/a02/adfu_dryrun.py` with the spec's changes. `hexdump_bytes` copies lines 39-45. `run` copies lines 27-36 but takes `chip_id` as a parameter (not the hard-coded `"2157"`) and takes the actions_dump dir from `os.environ.get("ACTIONS_DUMP_DIR")` (no separate paths module; `main` resolves it, `dryrun` receives the runner). `dryrun` implements the scan-first sequence:
1. `runner(["simple_switch", hex(ADFU_LOAD_ADDR), str(files["ADFUS.BIN"])], "1/5 loader (adfus)")` — the M3PL DB's `ADFUS.BIN`, not the checkout's `payload_arm/adfus.bin`.
2. HW scan: `runner(["write_mem", hex(FWSC_ADDR), "0", "0", str(files["nandhwsc.bin"]), "exec_ret", hex(FWSC_ADDR), "-1"], "2/5 hardware scan")`; parse with `hexdump_bytes`; assert `hw[0:2] == b"HW"` and `param == NAF_PARAM_ADDR` (stop otherwise); read the NAND ID field (a02 uses `hw[16:21]`; pad to 8 bytes with `0xFF` for `search_id` — flag this length as scan-confirmed).
3. `rec, ftype = search_id(files["flash_id.bin"], id8)`; write `nandinfo.bin`.
4. `drv = fwsc_image(db, files["fwscfXXX.bin"], brec_cap, lfi_sectors)`; `nand_gate.patch_driver` to a read-only copy; `nand_gate.scan_nand_gate(..., quiet=True)` must not raise (stop otherwise); write `fwsc-ro.bin`.
5. `brec, res = brec_image(db, lfi_sectors, ftype)`.
6. Load driver + chip record; `read_lfi` head; compare to expected (report only, never stop); `blk_size` + `read_lfi` full image; write the backup under an ISO-8601 timestamp; sector-diff + `sha256`; print power-cycle instructions.

`main` builds the real runner and `files` (extracted from the `.fw` via `fwu.get_key`/`decrypt_body` + `repack.FirmwareDB`) and calls `dryrun`. Keep the backup directory name `datetime.now().strftime("%Y-%m-%dT%H-%M-%S")`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest discover -s tests -k TestDryrun`
Expected: PASS. Then the full suite: `python3 -m unittest discover -s tests` (all green).

- [ ] **Step 5: Stage and hand over the commit**

```bash
git add tools/adfu_dryrun.py tests/test_adfu_dryrun.py
```

Print for the human: `feat(tools): add scan-first read-only ADFU dry-run` with bullets (port of a02 dryrun; scan-first driver selection; M3PL ADFUS.BIN loader; unconditional ISO-8601 backup; head diff informational; gate-first). The human runs `git commit`.

---

### Task 4: Human-run integration check (`tools/adfu_check.py`)

The no-device verification the human runs against the real stock firmware, mirroring `tools/gate_check.py` (whose 12-driver check is human-run because the drivers are git-ignored). It validates the two things unit tests cannot: the a02 manufacturer table against the real M3PL `flash_id.bin`, and `adfu_prep` against the real `.fw`.

**Files:**
- Create: `tools/adfu_check.py`

**Interfaces:**
- Consumes: `adfu_prep` (`search_id`, the image builders), `repack` (`FirmwareDB`, `build_lfi`), `nand_gate` (`patch_driver`, `scan_nand_gate`), `fwu` (`get_key`, `decrypt_body`).
- Produces: `main()` — argparse (`fw`, optional `--workdir`); prints a per-check PASS/FAIL line and exits nonzero on any failure. No device, no `actions_dump`.

- [ ] **Step 1: Write the check script**

Three checks, each printing `PASS`/`FAIL` and the offending value:
1. **Table validation:** for every gated 128-byte record in the real `flash_id.bin`, `search_id` on that record's own 8 ID bytes returns one of the 12 known flash types (`0xF644`..`0xF655`); a record whose ID maps to no known type is a FAIL (the table does not cover the M3PL).
2. **Prep round trip:** open the real `.fw` (`fwu.get_key` -> `decrypt_body` -> `repack.FirmwareDB`), run the image builders, and assert `build_lfi` size/sectors are sane and `fwsc_image`/`brec_image` produce the expected sizes.
3. **Gate:** `patch_driver` + `scan_nand_gate(quiet=True)` on a selected driver must not raise.

- [ ] **Step 2: Run it (human, real firmware under `work/`)**

Run: `python3 tools/adfu_check.py <stock.fw>` (the human supplies the path to the git-ignored stock `.fw`).
Expected: all three checks PASS. If check 1 FAILs, the a02 table does not cover the M3PL and an RE sub-task (decode the vendor `FuncSpec`/`ExSymbol` script) is needed before any device session.

- [ ] **Step 3: Stage and hand over the commit**

```bash
git add tools/adfu_check.py
```

Print for the human: `feat(tools): add human-run ADFU prep integration check` (validates the chip-record table and prep against the real stock firmware, no device). The human runs `git commit`.

---

## Out of scope (do not build)

- The write/flash path (`work/ref/a02/adfu_flash.py`): non-goal, separate gated future work.
- A separate `adfu_paths.py`: builder call — path handling is folded in (`adfu_prep` takes `fw`/`workdir` args; `adfu_dryrun` reads `ACTIONS_DUMP_DIR` from the environment). Only `adfu_dryrun` needs path resolution.
- Any change to `nand_gate.py`, `repack.py`, or `fwu.py`: this plan consumes them as-is.