#!/usr/bin/env bash
# bootstrap-dev-env.sh — rebuild the REA/Ghidra static-analysis environment.
#
# Why: the dev container is ephemeral; only /root persists. This reproduces the
# full install documented in docs/research/rea.md. Idempotent: every step is
# skipped when its end state already exists.
#
# Requirements: Rocky/RHEL-like distro with dnf, running as root.
# Usage: bash tools/bootstrap-dev-env.sh
set -euo pipefail

ROOT_OPT=/root/opt
GHIDRA_DIR="$ROOT_OPT/ghidra_12.2_PUBLIC"
JDK_DIR="$ROOT_OPT/jdk-25"
GHIDRA_ZIP_SHA256=2c2cd776db3c1f6a097ba418922378ac3649cadd5e844a6f5f088ae628a7be67
GHIDRA_ZIP_URL="https://github.com/NationalSecurityAgency/ghidra/releases/download/Ghidra_12.2_build/ghidra_12.2_PUBLIC_20261016.zip"

log() { printf '==> %s\n' "$*"; }

# 1. Ghidra 12.2: reuse the persistent copy, else download + verify + extract.
if [ -d "$GHIDRA_DIR" ]; then
    log "Ghidra already present at $GHIDRA_DIR"
else
    command -v unzip >/dev/null 2>&1 || dnf install -y unzip
    log "Downloading Ghidra 12.2 (sha256-pinned)"
    curl -sL --retry 3 -o /tmp/ghidra_12.2.zip "$GHIDRA_ZIP_URL"
    echo "$GHIDRA_ZIP_SHA256  /tmp/ghidra_12.2.zip" | sha256sum -c -
    mkdir -p "$ROOT_OPT"
    unzip -q /tmp/ghidra_12.2.zip -d "$ROOT_OPT"
    rm -f /tmp/ghidra_12.2.zip
fi

# 2. JDK 25 (Ghidra 12.2 requires >= 25; the launcher needs javac too).
#    The RHEL java-25 package symlinks conf/ to /etc/java (ephemeral), so
#    the persistent copy must dereference symlinks (cp -aL). Validate by
#    initializing the security classes for real: java -version does not
#    touch them, so a broken copy passes that check and fails later.
jdk_ok() {
    [ -x "$1/bin/java" ] && [ -f "$1/conf/security/java.security" ] || return 1
    printf 'public class T { public static void main(String[] a) throws Exception { java.security.MessageDigest.getInstance("SHA-256"); } }' \
        > /tmp/jdk-sectest.java
    "$1/bin/java" /tmp/jdk-sectest.java >/dev/null 2>&1
    local rc=$?
    rm -f /tmp/jdk-sectest.java
    return $rc
}
if jdk_ok "$JDK_DIR"; then
    log "JDK already present at $JDK_DIR"
else
    dnf install -y java-25-openjdk java-25-openjdk-devel
    rm -rf "$JDK_DIR"
    cp -aL /usr/lib/jvm/java-25-openjdk "$JDK_DIR"
    jdk_ok "$JDK_DIR" || { log "ERROR: JDK smoke test failed after copy"; exit 1; }
    log "Installed JDK 25 (dereferenced copy) at $JDK_DIR"
fi

# 3. Native decompiler for linux/arm64 (the official archive ships x86_64/win
#    only). The Makefile's Linux branch is x86-only, so ARCH_TYPE/OSDIR are
#    overridden on the command line. x86_64 hosts use the bundled binary.
DEC="$GHIDRA_DIR/Ghidra/Features/Decompiler/os/linux_arm_64/decompile"
if [ "$(uname -m)" = "aarch64" ]; then
    if [ ! -x "$DEC" ]; then
        dnf install -y gcc-c++ make bison flex
        log "Building Ghidra native decompiler for linux/arm64"
        make -C "$GHIDRA_DIR/Ghidra/Features/Decompiler/src/decompile/cpp" \
            -j"$(nproc)" ghidra_opt ARCH_TYPE= OSDIR=linux_arm_64
        mkdir -p "$(dirname "$DEC")"
        install -m 755 \
            "$GHIDRA_DIR/Ghidra/Features/Decompiler/src/decompile/cpp/ghidra_opt" "$DEC"
    fi
    # The binary needs the system libstdc++/libgcc, which live on the
    # ephemeral root. The base image carries versions that satisfy it;
    # refresh only if it cannot load (loader failure exits 127, or ldd
    # reports a missing library). The binary itself exits 1 when run bare.
    rc=0; "$DEC" >/dev/null 2>&1 || rc=$?
    if [ "$rc" -eq 127 ] || ldd "$DEC" 2>&1 | grep -q 'not found'; then
        dnf install -y libstdc++ libgcc
    fi
fi

# 4. Shell environment: ephemeral profile.d + persistent .bashrc. The rea
#    wrapper resolves the npx-cached CLI installation.
mkdir -p "$ROOT_OPT/bin"
cat > "$ROOT_OPT/bin/rea" <<'EOF'
#!/bin/sh
# rea CLI wrapper: resolve the npx-cached rea-agents installation.
# If this fails, reinstall with: npx rea-agents setup --client opencode --yes
for c in /root/.npm/_npx/*/node_modules/.bin/rea; do
    [ -x "$c" ] && exec "$c" "$@"
done
echo "rea not found in npx cache; run: npx rea-agents setup --client opencode --yes" >&2
exit 1
EOF
chmod 755 "$ROOT_OPT/bin/rea"
cat > /etc/profile.d/ghidra-jdk25.sh <<EOF
export GHIDRA_INSTALL_DIR=$GHIDRA_DIR
export JAVA_HOME=$JDK_DIR
export PATH="\$JAVA_HOME/bin:$ROOT_OPT/bin:\$PATH"
EOF
grep -q GHIDRA_INSTALL_DIR /root/.bashrc 2>/dev/null || cat /etc/profile.d/ghidra-jdk25.sh >> /root/.bashrc

# 5. REA MCP registration for OpenCode: run setup when the registration is
#    missing or still points at another install (setup refreshes env values
#    from the exported provider settings and keeps a config backup).
if ! grep -q '"rea"' /root/.config/opencode/opencode.jsonc 2>/dev/null \
    || ! grep -q "$GHIDRA_DIR" /root/.config/opencode/opencode.jsonc 2>/dev/null; then
    command -v node >/dev/null 2>&1 || dnf install -y nodejs  # REA needs Node 22.x >=22.23.4
    log "Registering REA with OpenCode"
    GHIDRA_INSTALL_DIR="$GHIDRA_DIR" JAVA_HOME="$JDK_DIR" \
        npx -y rea-agents setup --client opencode --yes
else
    log "REA registration already present"
fi

# 6. Verify the end state.
log "Verifying with rea doctor"
GHIDRA_INSTALL_DIR="$GHIDRA_DIR" JAVA_HOME="$JDK_DIR" \
    npx -y rea-agents doctor --provider ghidra --json 2>/dev/null \
    | python3 -c 'import sys, json
raw = sys.stdin.read()
d = json.loads(raw[raw.index("{"):])
print("doctor healthy:", d["healthy"])
sys.exit(0 if d["healthy"] else 1)'