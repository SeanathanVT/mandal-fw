#!/usr/bin/env bash
# fetch_firmware.sh: download the stock files that the patchers and their tests need into firmware/.
#
# Vendor files stay out of git. Each file is checked against a fixed SHA-256, and one that is already there is kept.
# Requirements: curl, bsdtar (libarchive), sha256sum.
# Usage: bash tools/fetch_firmware.sh
set -euo pipefail

cd "$(dirname "$0")/.."
VENDOR='https://www.hommiehk.com/mbt-image/Download'
MATRIX='https://raw.githubusercontent.com/scottmconway/ats2833-and-family-firmware-tools/b070989c1fd19a30b5fff8456e7071b98d3e5add/atstool/data/actions-cipher-matrix.json'

part=
trap 'rm -rf "$part"' EXIT

ok() { echo "$2  $1" | sha256sum --check --status 2>/dev/null; }

# fetch NAME SHA256 URL [MEMBER]: MEMBER is a pattern for the one file to take from the archive at URL.
fetch() {
    local out="firmware/$1"
    if ok "$out" "$2"; then echo "have $out"; return; fi
    if [ -e "$out" ]; then echo "error: $out exists and is another file" >&2; return 1; fi
    part=$(mktemp -d firmware/.fetch.XXXXXX)
    curl --fail --silent --show-error --location --globoff --retry 3 --output "$part/download" "$3"
    if [ $# -gt 3 ]; then
        bsdtar -xOf "$part/download" --include "$4" > "$part/file"
    else
        mv "$part/download" "$part/file"
    fi
    if ! ok "$part/file" "$2"; then echo "error: the download for $out has the wrong SHA-256" >&2; return 1; fi
    mv "$part/file" "$out"
    rm -rf "$part"
    echo "got  $out"
}

mkdir -p firmware
fetch m3pl-20250704.fw 2fb58b38bce3f8c3237c12015e60d023c1afdf4a401244f6e6109490a466bc87 "$VENDOR/AGPTEK_M3PL(20250704).rar" 'AGPTEK-M3PL(20250704)*'
fetch btupg.hex 83518a9a62d272e880b3371ff5377e9b7ea1a8ae53ee644ad3d690380413bb6f "$VENDOR/AGPTEK_A09(20221221).rar" '*[Bb][Tt][Uu][Pp][Gg].[Hh][Ee][Xx]'
fetch actions-cipher-matrix.json 31d5f7c134d17f342b7fb7bbf2f9a89870c0d2d8c2fb06e4ca680729b2b075b2 "$MATRIX"
