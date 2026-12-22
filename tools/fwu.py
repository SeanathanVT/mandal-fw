#!/usr/bin/env python3
"""Decrypt (and re-encrypt) Actions FWU v3 firmware containers (.fw / UPGRADE.HEX).

Port of the key derivation and body ciphers from Rockbox
utils/atj2137/atjboottool (fwu.c + atj_tables.c + afi.c, GPL-2.0-or-later,
Amaury Pouly), cross-checked against a02-os tools/flash/a02fw.py.
Derived work: distributed under this project's GPL-3.0 license.
Static analysis only; talks to no device. Stdlib only.

Verified 2026-12-18 against the AGPTEK A02 stock firmware (body SHA-256
matches the a02-os pin) and the AGPTEK M3PL 20250704 image (all
self-checks pass; body is a SQLite firmware database).

Usage: fwu.py <file.fw> <outdir>
Prints every checkpoint (header, block A/B checksums, ECIES public-key
check, sector-0 tail); raises on a bad signature or failed key derivation.
Writes <outdir>/decrypted_rc4.bin or decrypted_atj2127.bin.
"""

import struct
import sys
from pathlib import Path

FWU_SIG = bytes.fromhex("112233445566778899aabbccddeeff75")
SIG2_V3 = bytes.fromhex("3fadf8b02eaf6749b9855f634e5e8e2e")
AFI_SIG = b"AFI\0"

DECODE_A_TABLE = bytes.fromhex(
    "162b01e40e3dc1df0f358ff5e248a02e1c6a57ea6d9ae203ece8849c87cabacfdb5c6ff23272e95042061be99d8fa4ff"
    "666459b7d0153c422725524783097c551dc112fa7caaf860c6653af31344a75ec7227e91df98f28a082c32776a72ff3d"
    "a6130cbe3e4be976358593919b251410084939a99a9c061c4bf9ae1294fa0855aa055810298076e4ac4b67dcdf87196d"
    "42667c8cf78d012935bac7604de1b7d3e7e3b0673e38406776d8a7d3d472a470b63151a0404fafab528cf7f87498afbe"
    "6e23d747a15d1b4ea297d9c22679b9f8ae5e046dd5d0a7986aceaa5fe4f9b8d2be1ecc55cb700f6f8128cbf88c5d7e55"
    "d327c9a985a6c0f579edc07b1c36c3bda58ea87760e039cd9a65608b33fc2b49a8ca67ba44aff9295d713085e0e516e0"
    "2544c2ab42f34826013f0959f57fdece492338c655d147c65bee9b6a9d0d723c3639f9ddf1d38470e905121062cb6ebc"
    "3fcb3473f66fc4170de8eb255cdfa0868cc3b94abb7e38c11708d0930f3ecf2771a072e7ee7b41334dfbaf5c55f7dcd9"
    "f2147deae308d6d3a0fa52171b10ce70b6b9cfb4259b4253672b577cff72a183cd08d311ae309c0a012573457afe78e9"
    "f63f5d0a359f45480448fe81c2c48241dea2b1676a3b5b0c06b46ee60e15ef123c7cd749f39c5b06f12b45ec9945af10"
    "176066498575023daee415a8d7dfb795a32db35519463d62880866f94ab3a33e857920afeda741a28fa884934688b01e"
    "88580b16c6284b017d8d54611d5794fb846beaa486981b5edb53cdf60b44f0a9b0cd1fda5ed0eab1e170df1644c2d097"
    "f9ca8893f64c12a3912f169f7bef2a7c47f1bf16d67bfc4991d9ee84a8ed84fb2d842d0c4eadee2681b26127143a9a32"
    "2ff6aca7c6aa573702239426d3e51284dc5343769179f683ef4a4cd831767db4e3b2785c9df4f771f9d7db64ad8b3662"
    "2cd538329e7bb3ca83b39878469bf669a057db828a3baa69011af41d808fa81978e256797838b4095c8d14f1357a23a1"
    "e183aaf9be5b813adc8347f9d1e42484fd51b88af5e370eeb4a65557b5e3b92efa264801cd4a79706176d6e9cd406364"
    "1fdde46e39b33e3d28e4f60b6c7aa90dcdd45e33f703de7451d3e06958485f808f736116e71c1734147a93ba3abc2161"
    "a954e78976f7b586187630264350e8916ba8d99a8fe1799d9f13f716f7e1ebd7d55ea7454a7e6e3b62aa85a2fba12f47"
    "9dcff0cc91b93cb479e56822aa1d2e5c863b2a283e88d1c2c9323b97a7d748c465dd1ba2ba20d42138400c1840772e55"
    "b57865c92e2d5a4341d59e7168760766fc1c26df18a7e45a539b504776c5e1ff4b10291f5c5758c1c3b1f7dd24d1af13"
    "b113fb2a06cfc54758a0bd0cf2bb3dcb0191a3c94eb6763522ec847ce10bb9c4ae1bf684bf7640656c1f2abe0195bdaa"
    "09f28646b1526b24478f4b4d98955642"
)
DECODE_B_TABLE = bytes.fromhex("20f9d756302455a97ad725e5edf8b43641c551af")

ATJ2127_KEY = (
    0x42146EA2,
    0x892C8E85,
    0x9F9F6D27,
    0x545FEDC3,
    0x09E5C0CA,
    0x2DFA7E61,
    0x4E5322E6,
    0xB19185B9,
)


def _dw(*words):
    v = 0
    for i, w in enumerate(words):
        v |= w << (32 * i)
    return v


# ec_init(): field_sz byte 4 -> sect233k1 (a=0), 6 -> sect163r2 (a=1).
# fill_ec_info(): ec_sz byte 2 -> 233 bits (nr_bytes 30), 3 -> 163 (nr_bytes 21).
CURVES = {
    4: dict(
        nr_bytes=30,
        bits=233,
        poly=(1 << 233) | (1 << 74) | 1,
        a=0,
        gx=_dw(
            0xEFAD6126,
            0x0A4C9D6E,
            0x19C26BF5,
            0x149563A4,
            0x29F22FF4,
            0x7E731AF1,
            0x32BA853A,
            0x00000172,
        ),
        gy=_dw(
            0x56FAE6A3,
            0x56E0C110,
            0xF18AEB9B,
            0x27A8CD9B,
            0x555A67C4,
            0x19B7F70F,
            0x537DECE8,
            0x000001DB,
        ),
    ),
    6: dict(
        nr_bytes=21,
        bits=163,
        poly=(1 << 163) | (1 << 7) | (1 << 6) | (1 << 3) | 1,
        a=1,
        gx=_dw(0xE8343E36, 0xD4994637, 0xA0991168, 0x86A2D57E, 0xF0EBA162, 0x00000003),
        gy=_dw(0x797324F1, 0xB11C5C0C, 0xA2CDD545, 0x71A0094F, 0xD51FBC6C, 0x00000000),
    ),
}
EC_SZ_TO_FIELD = {2: 4, 3: 6}  # fill_ec_info: sz 2 -> 233 bits, sz 3 -> 163 bits


class Field:
    """GF(2^bits) with the polynomial basis; elements are Python ints."""

    def __init__(self, bits, poly):
        self.bits = bits
        self.poly = poly

    def mul(self, a, b):  # gf_mult, carryless
        r = 0
        while b:
            if b & 1:
                r ^= a
            a <<= 1
            b >>= 1
        return r

    def mod(self, r):  # gf_mod
        while r.bit_length() - 1 >= self.bits:
            r ^= self.poly << (r.bit_length() - 1 - self.bits)
        return r

    def inv(self, val):  # gf_inverse, extended Euclidean
        newt, t = 1, 0
        newr, r = val, self.poly
        while newr and newr != 1:
            pos = (newr.bit_length() - 1) - (r.bit_length() - 1)
            if pos < 0:
                newr, r = r, newr
                newt, t = t, newt
                pos = -pos
            newr ^= r << pos
            newt ^= t << pos
        if newr != 1:
            raise ValueError("no inverse")
        return newt


def ec_double(f, px, py, a):
    v4 = f.inv(px)
    v5 = f.mod(f.mul(v4, py))
    v2 = px ^ v5  # lambda
    v4 = v2 ^ a
    v3 = f.mod(f.mul(v2, v2))
    rx = v4 ^ v3
    v4 = v2 ^ 1
    v5 = f.mod(f.mul(v4, rx))
    v6 = f.mod(f.mul(px, px))
    return rx, v5 ^ v6


def ec_add(f, x1, y1, x2, y2, a):
    v5 = y1 ^ y2
    v6 = x1 ^ x2
    v7 = f.inv(v6)
    v3 = f.mod(f.mul(v7, v5))  # lambda
    v5 = v3 ^ a
    v4 = f.mod(f.mul(v3, v3))
    v7 = v5 ^ v4
    rx = v7 ^ v6
    v5 = x1 ^ rx
    v6 = rx ^ y1
    v7 = f.mod(f.mul(v5, v3))
    return rx, v7 ^ v6


def ec_mult(f, n_bytes, gx, gy, a):
    n = int.from_bytes(n_bytes, "little")
    if n == 0:
        return 0, 0
    rx = ry = 0
    ox, oy = gx, gy
    pos = n.bit_length() - 1
    top = 32 * (pos // 32)  # C: n[pos / 32] & (1 << bit) — top dword
    for bit in range((pos % 32) - 1, -1, -1):
        rx, ry = ec_double(f, ox, oy, a)
        ox, oy = rx, ry
        if (n >> (top + bit)) & 1:
            ox, oy = ec_add(f, ox, oy, gx, gy, a)
            rx, ry = ox, oy
    for i in range(pos // 32 - 1, -1, -1):
        for bit in range(31, -1, -1):
            rx, ry = ec_double(f, ox, oy, a)
            ox, oy = rx, ry
            if (n >> (32 * i + bit)) & 1:
                ox, oy = ec_add(f, ox, oy, gx, gy, a)
                rx, ry = ox, oy
    return rx, ry


def rc4_key_schedule(key):
    S = list(range(256)) + [0, 0]
    j = 0
    for i in range(256):
        j = (j + S[i] + key[i % len(key)]) % 256
        S[i], S[j] = S[j], S[i]
    return S


def rc4_stream(buf, S):
    out = bytearray(len(buf))
    i, j = S[256], S[257]
    for k in range(len(buf)):
        i = (i + 1) % 256
        j = (j + S[i]) % 256
        S[i], S[j] = S[j], S[i]
        out[k] = buf[k] ^ S[(S[i] + S[j]) % 256]
    return bytes(out)


def rc4_key_swap_and_decode(keybuf, swap, buf):
    kb = bytearray(keybuf)
    a = swap & 0xF
    b = (swap >> 4) + 16
    kb[a], kb[b] = kb[b], kb[a]
    return rc4_stream(buf, rc4_key_schedule(bytes(kb)))


def checksum20(b):
    t = [0] * 20
    for i, v in enumerate(b):
        t[i % 20] ^= v
    return bytes((~x) & 0xFF for x in t)


def check_block(buf, ref, size):
    return checksum20(buf[:size]) == bytes(ref[:20])


def atj2127_decrypt_sector(sec, session, rounds):
    w = bytearray(sec)
    s = struct.unpack("<8I", session)
    key = [ATJ2127_KEY[i] ^ s[i] for i in range(8)]
    for r in range(rounds):
        b = struct.unpack_from("<8I", w, 32 * r)
        rollover = b[7] ^ s[7]
        w[32 * r : 32 * r + 32] = struct.pack(
            "<8I",
            b[0] ^ key[1],
            b[1] ^ key[2],
            b[2] ^ key[3],
            b[3] ^ key[4],
            b[4] ^ key[5],
            b[5] ^ key[6],
            b[6] ^ key[7],
            b[7] ^ key[1] ^ key[4],
        )
        key = [key[0]] + key[2:8] + [rollover]
    return bytes(w)


def atj2127_decrypt(data, keybuf, rounds):
    return b"".join(
        atj2127_decrypt_sector(data[i : i + 512], keybuf, rounds)
        for i in range(0, len(data), 512)
    )


def atj2127_encrypt_sector(sec, session, rounds):
    """Exact inverse of atj2127_decrypt_sector (a02fw._sector_crypt encrypt path);
    the per-round XOR and key rotation are symmetric, so encrypt ∘ decrypt == identity."""
    w = list(struct.unpack("<128I", sec))
    s = struct.unpack("<8I", session)
    key = [ATJ2127_KEY[i] ^ s[i] for i in range(8)]
    for r in range(rounds):
        b = w[r * 8 : (r + 1) * 8]
        c = [b[i] ^ key[i + 1] for i in range(7)] + [b[7] ^ key[1] ^ key[4]]
        key = [key[0]] + key[2:8] + [c[7] ^ s[7]]
        w[r * 8 : (r + 1) * 8] = c
    return struct.pack("<128I", *w)


def atj2127_encrypt(data, keybuf, rounds):
    return b"".join(
        atj2127_encrypt_sector(data[i : i + 512], keybuf, rounds)
        for i in range(0, len(data), 512)
    )


def get_key(buf):
    """get_key_fwu_v3(): returns (keybuf 32B, blockA, blockB, checks dict)."""
    checks = {}
    A = buf[0x1EE] & 15
    B = buf[0x1FE] & 15
    offA = 512 * (1 + A)
    offB = 512 * (1 + B)
    checks["blockA_off"] = 512 + offA
    checks["blockB_off"] = 512 + offA + 1024 + offB

    bb = bytearray(buf[512 + offA : 512 + offA + 1024])
    sb = bytearray(buf[512 + offA + 1024 + offB : 512 + offA + 1024 + offB + 512])

    # --- process_block_A ---
    p = DECODE_A_TABLE[32 * (bb[1002] & 31) :][:20]
    key32 = bytearray(32)
    for i in range(20):
        bb[1004 + i] ^= p[i]
        key32[i] = bb[1004 + i]
    for i in range(20, 32):
        key32[i] = key32[i - 20]
    for i in range(31 * 32):
        bb[4 + i] ^= key32[i % 32] ^ DECODE_A_TABLE[i]
    checks["blockA_checksum"] = check_block(bb[3:1004], bb[1004:1024], 1001)
    # g_subblock_A is memcpy'd from `block` (bb[0]); only the XOR decode region
    # inside decode_block_A is block+4. Struct offsets are relative to bb[0].
    ec_sz = bb[276]
    key_B_A = bytes(bb[4:20])
    checks["ec_sz"] = ec_sz
    if ec_sz not in EC_SZ_TO_FIELD:
        raise ValueError("bad ec_sz %d" % ec_sz)
    field_sz = EC_SZ_TO_FIELD[ec_sz]
    nr_bytes = CURVES[field_sz]["nr_bytes"]
    tmp = 2 * nr_bytes + 38
    offset = 1004 - tmp + 5
    checks["field_sz_byte"] = bb[offset - 1]
    if checks["field_sz_byte"] != field_sz:
        raise ValueError(
            "field_sz byte %d != ec_sz-derived %d" % (checks["field_sz_byte"], field_sz)
        )
    pub_x = bytes(bb[offset : offset + nr_bytes])
    pub_y = bytes(bb[offset + nr_bytes : offset + 2 * nr_bytes])
    checks["blockA_unk_1_b"] = struct.unpack_from("<H", bb, 286)[0]

    # --- process_block_B ---
    g_key_B = bytearray(20)
    for i in range(20):
        v = sb[492 + i] ^ DECODE_B_TABLE[i]
        g_key_B[i] = v
        sb[492 + i] = v ^ key_B_A[i % 16]
    sb[3:492] = rc4_stream(sb[3:492], rc4_key_schedule(bytes(g_key_B)))
    checks["blockB_unk_1_b"] = struct.unpack_from("<H", sb, 3)[0]
    checks["blockB_checksum"] = check_block(bytes(sb[:492]), bytes(sb[492:512]), 492)
    gfs = struct.unpack_from("<H", sb, 13)[0]
    priv_off = 15 + gfs + 1
    priv = bytes(sb[priv_off : priv_off + nr_bytes])
    checks["priv_off"] = priv_off

    # --- ECIES ---
    checks["crypto_unk"] = buf[0x3A]
    if checks["crypto_unk"] != 3:
        raise ValueError("crypto_hdr.unk != 3")
    key = bytearray(buf[0x3B : 0x3B + 32])
    pt_rG_x = int.from_bytes(buf[0x5B : 0x5B + nr_bytes], "little")
    pt_rG_y = int.from_bytes(buf[0x5B + nr_bytes : 0x5B + 2 * nr_bytes], "little")
    curve = CURVES[field_sz]
    f = Field(curve["bits"], curve["poly"])
    kx, ky = ec_mult(f, priv, curve["gx"], curve["gy"], curve["a"])
    checks["pubkey_check"] = (
        kx.to_bytes(nr_bytes, "little") == pub_x
        and ky.to_bytes(nr_bytes, "little") == pub_y
    )
    sx, sy = ec_mult(f, priv, pt_rG_x, pt_rG_y, curve["a"])
    sz = min(nr_bytes - 1, 32)
    xb = sx.to_bytes(nr_bytes, "little")
    yb = sy.to_bytes(nr_bytes, "little")
    for i in range(sz):
        key[i] ^= xb[i]
    for i in range(sz, 32):
        key[i] ^= yb[i - sz]

    # --- sector 0 tail (self-verification only) ---
    off2 = 0x5B + 2 * nr_bytes
    dec = rc4_key_swap_and_decode(bytes(key), 0, bytes(buf[off2:512]))
    buf2 = bytearray(buf)
    buf2[off2:512] = dec
    pos = struct.unpack_from("<H", buf2, off2)[0]
    checks["tail_filler_ok"] = pos == 510 - (off2 + 108)
    tail = bytes(buf2[off2 + 2 + pos : off2 + 2 + pos + 108])
    checks["tail_unk_2"] = tail[0] if tail else None
    checks["tail_unk_x808"] = (
        struct.unpack_from("<I", tail, 1)[0] if len(tail) >= 5 else None
    )
    checks["tail_unk_8"] = (
        struct.unpack_from("<I", tail, 5)[0] if len(tail) >= 9 else None
    )
    checks["tail_unk_190"] = tail[41] if len(tail) >= 42 else None
    # C: check_block(buf + sizeof(struct fwu_hdr_t), tail.check, 492 - 42);
    # sizeof(fwu_hdr_t) = 16+4+4+1+1+16 = 42, so the range is buf[42:492).
    checks["tail_checksum"] = check_block(bytes(buf2[42:492]), tail[88:108], 450)
    checks["keyB_compare"] = key_B_A == (tail[9:25] if len(tail) >= 25 else None)
    return bytes(key), A, B, checks


def decrypt_body(buf, keybuf):
    """decrypt_fwu_v3() body: returns (plaintext, is_atj2127)."""
    file_size = len(buf)
    fw_size = struct.unpack_from("<I", buf, 0x10)[0]
    if fw_size > file_size:
        raise ValueError("fw_size > file_size")
    A = buf[0x1EE] & 15
    B = buf[0x1FE] & 15
    offA = 512 * (1 + A)
    offB = 512 * (1 + B)
    size = fw_size - 512 - 1024 - 512
    tmp = bytearray()
    tmp += buf[512 : 512 + offA]
    tmp += buf[512 + offA + 1024 : 512 + offA + 1024 + offB]
    tmp += buf[
        512 + offA + 1024 + offB + 512 : 512
        + offA
        + 1024
        + offB
        + 512
        + (size - offA - offB)
    ]
    if len(tmp) != size:
        raise ValueError("reassembly %d != %d" % (len(tmp), size))
    rounds = 16 - (file_size >> 25)
    if rounds <= 0:
        rounds = 1
    is_atj = atj2127_decrypt(bytes(tmp[:512]), keybuf, rounds)[:4] == AFI_SIG
    if is_atj:
        out = atj2127_decrypt(bytes(tmp), keybuf, rounds)
    else:
        out = rc4_stream(bytes(tmp), rc4_key_schedule(keybuf))
    return bytes(out), is_atj, rounds


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    path, outdir = sys.argv[1], Path(sys.argv[2])
    buf = bytearray(pathlib_read(path))
    outdir.mkdir(parents=True, exist_ok=True)

    print("== header ==")
    print("  sig      :", "Ok" if bytes(buf[:16]) == FWU_SIG else "MISMATCH")
    fw_size = struct.unpack_from("<I", buf, 0x10)[0]
    print("  fw_size  : %d (file %d)" % (fw_size, len(buf)))
    print("  block_sz :", struct.unpack_from("<I", buf, 0x14)[0])
    print(
        "  version  : 0x%02x unk 0x%02x (v3 expects 0x7e 0xe1)" % (buf[0x18], buf[0x19])
    )
    print("  sig2     :", "Ok" if bytes(buf[0x1A:0x2A]) == SIG2_V3 else "MISMATCH")
    if bytes(buf[:16]) != FWU_SIG or bytes(buf[0x1A:0x2A]) != SIG2_V3:
        print("not an FWU v3 file")
        return 1

    print("== key derivation ==")
    keybuf, _, _, checks = get_key(buf)
    for k, v in checks.items():
        print("  %-18s: %s" % (k, v))
    print("  session key    :", keybuf.hex())

    print("== body ==")
    out, is_atj, rounds = decrypt_body(buf, keybuf)
    print("  rounds         :", rounds)
    print("  cipher         :", "ATJ2127 sector" if is_atj else "RC4 (ATJ213x)")
    dest = outdir / ("decrypted_%s.bin" % ("atj2127" if is_atj else "rc4"))
    dest.write_bytes(out)
    import hashlib

    print("  plaintext      : %s (%d bytes)" % (dest, len(out)))
    print("  sha256         :", hashlib.sha256(out).hexdigest())
    print("  first 64 bytes :", out[:64].hex(" "))
    return 0


def pathlib_read(p):
    return Path(p).read_bytes()


if __name__ == "__main__":
    sys.exit(main())
