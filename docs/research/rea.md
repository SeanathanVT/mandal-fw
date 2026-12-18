# REA evaluation

Reviewed `morluto/rea` at `b6df940` (MIT). npm `rea-agents` 7.2.0 points at the same repo. Not installed yet.

## Fit for this project

| Need | REA support | Source |
|---|---|---|
| Carve the M3PL `.fw` image | Binwalk 3.1.x / Unblob 26.6.x wrappers, Linux only, verified on Linux x64. They need recognizable structure; the 20250704 image is 8.00 bits/byte throughout ([platform.md](platform.md)), so expect no results until the container is decoded. | `docs/guides/firmware/firmware-analysis.md` |
| Raw RTOS blob, unknown base | `inspect_firmware_architecture_candidates` (Cortex-M vector-table bases, instruction-signature scoring), `inspect_firmware_vector_table` (ARM M-profile, RISC-V), `inspect_firmware_mmio` (ARM, Xtensa, RISC-V, MIPS32, PowerPC, ARM64). | same |
| Windows flashing tool (PE32) | PE imports and certificate inspection, Ghidra for x86. | `docs/pe-imports.md`, `docs/pe-certificates.md` |
| Evidence IDs for citations | Results carry `evidence_id`; summaries page through `inspect_analysis_view`. | `docs/rea-guide.md` |
| Android / APK / adb | Present, but unlikely to apply ([platform.md](platform.md)). | `docs/reference/supported-targets.md` |

## Constraints in this environment

- This container is Linux aarch64. REA's Binwalk/Unblob parsers are verified on x64 only; arm64 runs are accepted with a recorded limitation. Ghidra on Linux arm64 needs a matching native decompiler (`docs/reference/supported-targets.md`).
- Setup registers an MCP server in the agent config, which is a change outside this repo.

## Recommendation

Install REA once the firmware is decoded or a flash dump exists. Until then it adds little over `binwalk` and `strings`. The vector-table and MMIO tools are the strongest reason to use it, at Phase 2 if the target is an RTOS blob.
