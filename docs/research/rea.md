# REA evaluation and install record

Reviewed `morluto/rea` at `b6df940` (MIT). npm `rea-agents` 7.2.0 points at the same repo.

**Installed (2026-12-19):** REA 7.2.0 registered for OpenCode; Ghidra 12.2 + JDK 25 +
a locally built linux/arm64 native decompiler. `rea doctor --provider ghidra --json`
reports `healthy: true` (all Ghidra checks OK). Findings from first use:
[module-re.md](module-re.md).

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

Superseded (2026-12-19): the firmware is decoded, so REA is installed and in use. The
vector-table and MMIO tools remain the strongest reasons to use it, at Phase 2 if the target is an RTOS blob.

## Install record (Linux aarch64 container, root)

1. `dnf install java-25-openjdk java-25-openjdk-devel` — Ghidra 12.2 requires JDK ≥ 25
   (`application.java.min=25`); the launcher needs `javac`, so the devel package too.
2. Ghidra `ghidra_12.2_PUBLIC_20261016.zip` (sha256
   `2c2cd776db3c1f6a097ba418922378ac3649cadd5e844a6f5f088ae628a7be67`) extracted to
   `/opt/ghidra_12.2_PUBLIC`.
3. The official archive ships no linux/arm64 native decompiler (only `linux_x86_64`,
   `win_x86_64`). Built from the bundled source — the Makefile's Linux branch is x86-only,
   so `ARCH_TYPE`/`OSDIR` are overridden on the command line:

   ```bash
   cd /opt/ghidra_12.2_PUBLIC/Ghidra/Features/Decompiler/src/decompile/cpp
   dnf install -y gcc-c++ make bison flex
   make -j5 ghidra_opt ARCH_TYPE= OSDIR=linux_arm_64   # 26 s, warnings only
   mkdir -p ../../os/linux_arm_64
   install -m 755 ghidra_opt ../../os/linux_arm_64/decompile
   ```

   Resulting `decompile`: ELF aarch64, sha256
   `1afa4877cd0fe5c3b8e8841ff08ee3fd5e9a12f7482a0bf471dc49750ef9e429`.
4. `npx rea-agents setup --client opencode --yes` — registration in
   `~/.config/opencode/opencode.jsonc` with `GHIDRA_INSTALL_DIR` and `JAVA_HOME` baked
   into the MCP server environment. Env also in `/etc/profile.d/ghidra-jdk25.sh`.

Notes:

- The MCP server caches provider state at startup; a server started before step 3 keeps
  reporting Ghidra unavailable until it respawns. OpenCode respawns a killed local MCP
  server on the next tool call, which is enough.
- `open_binary` on a headerless raw blob needs `architecture_variant` + explicit
  `entry_point` (M-profile validation otherwise rejects even Reset vectors);
  `base_address` maps file offset 0 to the given address.
- Binwalk/Unblob remain x64-verified only; the FWU container is already decoded by
  [`tools/fwu.py`](../../tools/fwu.py), so this has not blocked anything.

## Persistence and rebuild (ephemeral container)

The dev container is ephemeral; **only `/root` persists**. Everything needed is now
under `/root`; the original installs in `/opt` and `/usr/lib/jvm` are left in place
but unreferenced (they vanish on reset anyway):

| Path | Contents |
|---|---|
| `/root/opt/ghidra_12.2_PUBLIC` | Ghidra 12.2 + built linux/arm64 decompiler |
| `/root/opt/jdk-25` | JDK 25, relocated (verified working) |
| `/root/opt/bin/rea` | CLI wrapper resolving the npx-cached installation |
| `/root/.npm/_npx/…` | rea-agents 7.2.0 package |
| `/root/.config/opencode/opencode.jsonc` | MCP registration; `environment` → `/root/opt` paths |
| `/root/.config/opencode/skills/` | REA skill |
| `/root/.bashrc` | `GHIDRA_INSTALL_DIR` / `JAVA_HOME` / `PATH` |

Rebuild from zero (new machine, or after `/root` is wiped):

```bash
bash tools/bootstrap-dev-env.sh
```

Sha256-pinned Ghidra download, aarch64 decompiler build, OpenCode registration,
doctor verification — idempotent (skips existing end states), tested 2026-12-19.
A running MCP server picks up registration changes only at restart/respawn.

The JDK copy dereferences symlinks (`cp -aL`) and is validated by initializing
the security classes: the RHEL java-25 package symlinks `conf/` to `/etc/java`,
which is ephemeral, and `java -version` does not touch those classes, so a
broken copy would otherwise pass a naive check and fail at analysis time.
