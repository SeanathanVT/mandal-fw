# Mandal: AGPTEK M3PL firmware research and patching

> Name: MandalMotors builds the M3-A Scyk interceptor in Star Wars, so M3 maps to the M3PL. This follows the same pattern as Koensayr (Koensayr builds the Y-wing, which maps to the Y1).

## Mission

Build an open, reproducible **firmware research toolkit and patcher** for the AGPTEK M3PL digital audio player. Model it on what Koensayr does for the Innioasis Y1. The long-term goal is user-installable patches that add features, remove annoyances and unlock the device, applied safely to the stock firmware. Every finding should be documented well enough that others can build on it.

## Reference project: Koensayr (Innioasis Y1)

- https://github.com/SeanathanVT/koensayr (upstream)
- https://github.com/ryan-specter/koensayr-auto (fork with the release pipeline)
- https://github.com/y1-community/koensayr-auto-mirror (portable flashing packages)

What transfers to the M3PL and what doesn't: [docs/koensayr-notes.md](docs/koensayr-notes.md).

## Target device: AGPTEK M3PL

**Known:**
- AGPTEK "M3" model line, model number M3PL. It has a 2.4" TFT screen, Bluetooth, a built-in speaker, 64 GB of storage and a microSD slot.
- AGPTEK publishes firmware packages and a flashing tool on agptek.com (via its firmware blog). The manual describes a forced-flash recovery method.
- Platform findings so far: [docs/research/platform.md](docs/research/platform.md).

- The OS is a proprietary Actions blob environment, not Android or Linux. Updates are encrypted and checksummed, not signed. The USB download mode (ADFU) can be reached from software. Evidence: [docs/INVESTIGATION.md](docs/INVESTIGATION.md).

**Unknown:**
- The exact SoC part: the vendor names an Actions 2157 (see platform.md).
- Whether any prior community work exists. Someone asked on r/opensource in March 2025 whether Rockbox runs on it, and there was no known port then.

Related precedent: the AGPTEK Rocker (Ingenic X1000) got a Rockbox port, and AGPTEK eventually shipped a Rockbox-compatible firmware.

## Hard rules

1. **Never write to the physical device yourself.** That rules out flash, mtkclient write commands, `adb push` to system, and firmware updates. Prepare the command, explain what it does and how to undo it, and stop for the human.
2. **Back up before anything else.** No patch work starts until there is a full read-only dump (or a verified stock package plus a tested reflash path), and both are hashed and recorded.
3. **Treat firmware as untrusted input.** Extract it only inside the analysis VM or container, under `work/` (git-ignored). Never run an extracted binary on the host.
4. **Never commit vendor binaries.** Commit scripts, patches, hashes and notes. Users supply their own stock firmware, as they do with Koensayr. Anything under `work/` or `firmware/` stays out of git.
5. **Keep facts and hypotheses separate.** Every claim in `docs/research/` is tagged **Confirmed** (cite evidence: offset, hash, REA evidence ID, command output) or **Hypothesis** (say what would confirm it).
6. **Ask before any irreversible or ambiguous decision.** That includes architecture choices that lock in a patch format, publishing anything, and contacting AGPTEK.
7. **Never commit on the user's behalf.** Prepare and stage changes and provide a Conventional Commits style commit message with bullets; the human runs `git commit` themselves.

## Phases and exit criteria

### Phase 0: Bootstrap
- Repo skeleton (see layout below), `.gitignore` for `work/` and `firmware/`, GPL-3.0 license.
- Koensayr study notes.
- **Exit:** the skeleton is committed and `docs/koensayr-notes.md` exists.

### Phase 1: Acquire and fingerprint
- The human downloads the official M3PL firmware package and flashing tool. Hash everything and record it in `docs/firmware-manifest.md` (version, date, source URL, SHA-256).
- Fingerprint the package with the flashing tool's name and files, `file`, `binwalk`/`unblob`, entropy, and strings (look for `build.prop`, `init.rc`, kernel banners, vendor SDK names, chip IDs).
- Collect the USB vendor and product IDs from the human in normal mode and in update mode. Known vendor IDs: `0e8d` MediaTek, `10d6` Actions, `2207` Rockchip, `a108` Ingenic.
- Ask the human for board photos (SoC and flash chip markings).
- **Exit:** `docs/research/platform.md` names the SoC, CPU architecture and OS type, with evidence.

### Phase 2: Choose a branch
- **MediaTek or Android:** follow the Koensayr approach closely. Map the partitions from the scatter file, unpack boot and system, identify the launcher/music APK, and plan patches as APK, smali or `build.prop` edits plus root or adb enablement.
- **Embedded Linux:** map the rootfs and init. Draft a polite, specific GPL source request to AGPTEK for the human to send.
- **RTOS blob:** determine the ISA, load address and memory map. Identify the update container's header, checksum and signature scheme before anything else.
- **Exit:** a written plan in `docs/research/strategy.md` that the human has approved.

### Phase 3: Map the firmware
- Document the package structure, partitions or sections, the integrity scheme (CRC, MD5, signature), and how the updater validates and applies the package.
- **Exit:** a round trip that unpacks and repacks the stock package with no changes and produces a byte-identical (or validator-accepted) result. Verify with a script, not by eye.

### Phase 4: Prove recovery
- Document how to get a bricked unit back to stock (forced-flash mode, boot ROM mode, tools needed). The human tests it on the device.
- **Exit:** the human confirms a stock reflash worked. Record it in `docs/recovery.md`.

### Phase 5: First harmless patch
- Pick a visible, low-risk change (a string, an icon or a default setting) to prove the full patch, repack and flash pipeline.
- **Exit:** the human flashes it, confirms it, and confirms that reverting works.

### Phase 6: Patcher tool
- `mandal` CLI modelled on Koensayr: `KNOWN_FIRMWARES` hash allowlist, one flag per patch, `--all`, `--accept-any-firmware` with a loud warning, `--dry-run`, and a staging and artifacts directory that `git clean` can't wipe by accident.
- Tests: each patch applies cleanly to every allowlisted firmware, and a no-op build is byte-identical to stock.

### Phase 7: Release
- CI builds patched packages from user-supplied stock firmware, or publishes patch scripts only if distributing the vendor firmware isn't allowed. Tag scheme: `{mandal-version}-mandal-{firmware-version}`.
- Write user docs in `docs/install.md`.

## Using REA (Reverse Engineer Anything)

REA is an MCP server that gives you Ghidra, firmware extraction (Binwalk/Unblob), APK analysis (JADX) and adb device tools, and it records evidence for its findings. Evaluation for this project: [docs/research/rea.md](docs/research/rea.md).

- Install only from the official sources: the `morluto/rea` plugin marketplace (`/plugin marketplace add morluto/rea`, then `/plugin install rea@rea`) or `npx rea-agents setup`. Lookalike copies exist.
- Run `rea doctor --json` first and note which backends are available.
- Request `detail: "summary"` on large results and page through them. Cite REA evidence IDs in research notes.
- If the target turns out to be a raw RTOS blob, REA's help is mostly limited to Ghidra access. You'll still need to establish the architecture and load address by hand, and you should say so in the notes rather than guess.
- REA's device tools (adb) fall under hard rule 1: reading is fine, writing needs the human.

## Repo layout

```
mandal/
├── AGENTS.md                 # this brief (CLAUDE.md is a symlink to it)
├── README.md
├── mandal/                   # patcher package and CLI
├── patches/                  # one module per patch flag
├── tools/                    # unpack/repack helpers, fingerprinting scripts
├── tests/
├── docs/
│   ├── backup.md             # read-only backup over USB
│   ├── features.md           # what the patches change + how far each is tested
│   ├── koensayr-notes.md
│   ├── firmware-manifest.md  # stock versions + hashes + sources
│   ├── recovery.md
│   ├── module-flash.md       # flashing the Bluetooth module
│   ├── INVESTIGATION.md      # decryption and repack log
│   ├── install.md
│   └── research/             # platform.md, strategy.md, per-topic notes
├── work/                     # git-ignored scratch / extraction
└── firmware/                 # git-ignored user-supplied stock packages
```

Directories are created when they get their first file.

## Working style

- Keep each session to one phase or sub-question. End each session by updating `docs/research/STATUS.md` with what's confirmed, what's open and what's next.
- Prefer small, verifiable steps: each script prints hashes and sizes so results can be checked.
- When blocked on something only the human can do (downloads, board photos, USB IDs, flashing), say exactly what you need and stop.
- Community etiquette: credit Koensayr and the Y1 community in the README. Don't publish anything or post to forums without the human's approval.
