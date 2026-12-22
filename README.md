# Mandal

Firmware research toolkit and patcher for the AGPTEK M3PL digital audio player.

Mandal patches stock firmware that you supply. It does not ship vendor binaries.

Status: research — firmware decoded + repack-verified (Phase 3), ADFU entry confirmed on hardware, first patch vetted; the read-only ADFU dry-run backup is the current prerequisite. Nothing has been flash-tested on a device yet. See [docs/research/STATUS.md](docs/research/STATUS.md).

## Tools

Research tooling under [`tools/`](tools/):

- [`fwu.py`](tools/fwu.py): decrypt and re-encrypt Actions FWU v3 firmware containers.
- [`repack.py`](tools/repack.py): no-op repack round trip and LFI/UPGRADE.HEX build.
- [`nand_gate.py`](tools/nand_gate.py): the read-only NAND safety gate, proves a flash driver cannot erase or program.
- [`gate_check.py`](tools/gate_check.py): grounds the gate's constants in the real stock flash drivers.
- [`adfu_prep.py`](tools/adfu_prep.py): ADFU session-file prep, chip-record search and image helpers.
- [`adfu_check.py`](tools/adfu_check.py): human-run ADFU prep integration check, no device needed.
- [`adfu_dryrun.py`](tools/adfu_dryrun.py): read-only rehearsal of the ADFU flash procedure.

## Credits

Modelled on [Koensayr](https://github.com/SeanathanVT/koensayr), the Innioasis Y1 patcher, and the Y1 community's [koensayr-auto](https://github.com/ryan-specter/koensayr-auto) release pipeline.

## License

GPL-3.0. See [LICENSE](LICENSE).
