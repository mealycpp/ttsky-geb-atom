#!/usr/bin/env python3
"""
ref_rfc9861.py - pure-Python reference for RFC 9861 (R02_turbo_k12, GEB-ATOM lab).

  TurboSHAKE128(M, D, L) / TurboSHAKE256(M, D, L)   D in 0x01..0x7F   (RFC 9861 Sec. 2)
  KT128(M, C, L) / KT256(M, C, L)                                     (RFC 9861 Sec. 3)

Self-contained (no imports beyond the standard library). Every Keccak-p[1600, n_r=12]
call goes through keccak_p12(), which increments PERM_COUNT, so permutation counts per
job can be measured, not estimated.

The KangarooTwelve tree is also exposed as an explicit job list (k12_plan / k12_jobs /
kt_from_jobs) so that the chip's split into independent leaf jobs and one final-node job
can be checked against the monolithic function byte for byte.

Usage:
  python3 ref_rfc9861.py            # self-test against vectors_rfc9861.json (same dir)
  python3 ref_rfc9861.py --plan N   # print the K12 job decomposition for |S| = N bytes
"""
import json
import os
import sys

# ----------------------------------------------------------------------------------
# Keccak-p[1600, 12]: the last 12 rounds of Keccak-f[1600] (round indices 12..23).
# ----------------------------------------------------------------------------------
_RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
# rho offsets indexed [x + 5*y]
_ROT = [0, 1, 62, 28, 27,
        36, 44, 6, 55, 20,
        3, 10, 43, 25, 39,
        41, 45, 15, 21, 8,
        18, 2, 61, 56, 14]
_M64 = (1 << 64) - 1
PERM_COUNT = 0


def _rol(v, n):
    n %= 64
    return ((v << n) | (v >> (64 - n))) & _M64 if n else v


def keccak_p_slow(lanes, nr):
    """Keccak-p[1600, nr], written step by step as in FIPS 202 Sec. 3.2 (theta, rho, pi, chi, iota).
    Kept as the readable definition; keccak_p below is the same function, table-driven, and the
    self-test checks one against the other."""
    A = lanes
    for ir in range(24 - nr, 24):
        C = [A[x] ^ A[x + 5] ^ A[x + 10] ^ A[x + 15] ^ A[x + 20] for x in range(5)]
        D = [C[(x - 1) % 5] ^ _rol(C[(x + 1) % 5], 1) for x in range(5)]
        for i in range(25):
            A[i] ^= D[i % 5]
        B = [0] * 25
        for x in range(5):
            for y in range(5):
                # pi: B[y, 2x+3y] = rot(A[x, y], r[x, y])
                B[y + 5 * ((2 * x + 3 * y) % 5)] = _rol(A[x + 5 * y], _ROT[x + 5 * y])
        for x in range(5):
            for y in range(5):
                A[x + 5 * y] = B[x + 5 * y] ^ ((~B[(x + 1) % 5 + 5 * y]) & B[(x + 2) % 5 + 5 * y])
        A[0] ^= _RC[ir]
    return A


# (source lane, theta column, destination lane, rotation) for rho+pi
_RHOPI = [(x + 5 * y, x, y + 5 * ((2 * x + 3 * y) % 5), _ROT[x + 5 * y]) for x in range(5) for y in range(5)]
_CHI = [(x + 5 * y, (x + 1) % 5 + 5 * y, (x + 2) % 5 + 5 * y) for y in range(5) for x in range(5)]


def keccak_p(lanes, nr):
    """Keccak-p[1600, nr] on 25 lanes (index x + 5*y), in place. Counts calls in PERM_COUNT."""
    global PERM_COUNT
    PERM_COUNT += 1
    A = lanes
    M = _M64
    B = [0] * 25
    for rc in _RC[24 - nr:]:
        C = [A[x] ^ A[x + 5] ^ A[x + 10] ^ A[x + 15] ^ A[x + 20] for x in range(5)]
        D = [C[(x - 1) % 5] ^ (((C[(x + 1) % 5] << 1) | (C[(x + 1) % 5] >> 63)) & M) for x in range(5)]
        for s, x, d, r in _RHOPI:
            v = A[s] ^ D[x]
            B[d] = ((v << r) | (v >> (64 - r))) & M if r else v
        A[:] = [B[i] ^ (~B[j] & B[k]) for i, j, k in _CHI]
        A[0] ^= rc
    return A


def keccak_p12(lanes):
    return keccak_p(lanes, 12)


def _xor_block(lanes, block):
    for i in range(len(block) // 8):
        lanes[i] ^= int.from_bytes(block[8 * i:8 * i + 8], "little")


def _lanes_bytes(lanes, n):
    return b"".join(l.to_bytes(8, "little") for l in lanes)[:n]


# ----------------------------------------------------------------------------------
# TurboSHAKE (RFC 9861 Sec. 2.2): sponge on Keccak-p[1600,12], capacity 256 / 512,
# rate 168 / 136 bytes. Padding: M || D || 0x00* , then XOR 0x80 into last rate byte.
# ----------------------------------------------------------------------------------
RATE = {128: 168, 256: 136}


def turboshake(c, M, D, L):
    if c not in RATE:
        raise ValueError("c must be 128 or 256")
    if not (0x01 <= D <= 0x7F):
        raise ValueError("D must be in 0x01..0x7F")
    if L < 0:
        raise ValueError("L must be >= 0")
    r = RATE[c]
    M = bytes(M)
    state = [0] * 25
    nfull = len(M) // r
    for i in range(nfull):
        _xor_block(state, M[i * r:(i + 1) * r])
        keccak_p12(state)
    last = bytearray(M[nfull * r:]) + bytes([D])
    last += bytes(r - len(last))
    last[r - 1] ^= 0x80
    _xor_block(state, bytes(last))
    keccak_p12(state)
    out = bytearray()
    while True:
        out += _lanes_bytes(state, r)
        if len(out) >= L:
            return bytes(out[:L])
        keccak_p12(state)


def TurboSHAKE128(M, D=0x1F, L=32):
    return turboshake(128, M, D, L)


def TurboSHAKE256(M, D=0x1F, L=64):
    return turboshake(256, M, D, L)


def turboshake_perms(c, mlen, L):
    """Closed form: absorb floor(mlen/r)+1 permutations, squeeze ceil(L/r)-1 more."""
    r = RATE[c]
    return mlen // r + 1 + max(0, -(-L // r) - 1)


# ----------------------------------------------------------------------------------
# KangarooTwelve (RFC 9861 Sec. 3)
# ----------------------------------------------------------------------------------
CHUNK = 8192
CV_LEN = {128: 32, 256: 64}
D_SINGLE, D_LEAF, D_FINAL = 0x07, 0x0B, 0x06


def length_encode(x):
    """RFC 9861 Sec. 3.3: big-endian minimal bytes of x, then the byte count."""
    s = b""
    while x > 0:
        s = bytes([x & 0xFF]) + s
        x >>= 8
    return s + bytes([len(s)])


def kt_S(M, C):
    return bytes(M) + bytes(C) + length_encode(len(C))


def k12_plan(c, slen, L):
    """Job decomposition for |S| = slen. Returns a list of dicts (no data, only shape)."""
    cv = CV_LEN[c]
    if slen <= CHUNK:
        return [dict(kind="single", D=D_SINGLE, in_len=slen, out_len=L,
                     perms=turboshake_perms(c, slen, L))]
    n = -(-slen // CHUNK)
    jobs = []
    for i in range(1, n):
        ln = min(CHUNK, slen - i * CHUNK)
        jobs.append(dict(kind="leaf", index=i, D=D_LEAF, in_off=i * CHUNK, in_len=ln,
                         out_len=cv, perms=turboshake_perms(c, ln, cv)))
    fin_len = CHUNK + 8 + (n - 1) * cv + len(length_encode(n - 1)) + 2
    jobs.append(dict(kind="final", D=D_FINAL, in_len=fin_len, out_len=L, n_chunks=n,
                     perms=turboshake_perms(c, fin_len, L)))
    return jobs


def k12_jobs(c, S, L):
    """Run the tree as separate jobs, exactly as a chip would: leaves first (any order),
    then the final node assembled from S_0, the 0x03 0x00^7 marker, the CVs in index
    order, length_encode(n-1), 0xFF 0xFF."""
    cv = CV_LEN[c]
    plan = k12_plan(c, len(S), L)
    if plan[0]["kind"] == "single":
        return turboshake(c, S, D_SINGLE, L), plan
    cvs = {}
    for j in plan[:-1]:
        cvs[j["index"]] = turboshake(c, S[j["in_off"]:j["in_off"] + j["in_len"]], D_LEAF, cv)
    n = plan[-1]["n_chunks"]
    node = S[:CHUNK] + b"\x03" + b"\x00" * 7
    for i in range(1, n):
        node += cvs[i]
    node += length_encode(n - 1) + b"\xff\xff"
    assert len(node) == plan[-1]["in_len"]
    return turboshake(c, node, D_FINAL, L), plan


def KT(c, M, C=b"", L=None):
    if L is None:
        L = CV_LEN[c]
    S = kt_S(M, C)
    if len(S) <= CHUNK:
        return turboshake(c, S, D_SINGLE, L)
    chunks = [S[i:i + CHUNK] for i in range(0, len(S), CHUNK)]
    node = chunks[0] + b"\x03" + b"\x00" * 7
    for ch in chunks[1:]:
        node += turboshake(c, ch, D_LEAF, CV_LEN[c])
    node += length_encode(len(chunks) - 1) + b"\xff\xff"
    return turboshake(c, node, D_FINAL, L)


def KT128(M, C=b"", L=32):
    return KT(128, M, C, L)


def KT256(M, C=b"", L=64):
    return KT(256, M, C, L)


def ptn(n):
    """RFC 9861 Sec. 5: n bytes of the repeating pattern 00 01 .. FA (period 251)."""
    return bytes(i % 251 for i in range(n))


# ----------------------------------------------------------------------------------
# Vector file driver
# ----------------------------------------------------------------------------------
def _gen(spec):
    """spec: {"kind": "ptn", "n": k} | {"kind": "rep", "byte": "ff", "n": k} | {"kind":"hex","hex":..}"""
    k = spec["kind"]
    if k == "ptn":
        return ptn(spec["n"])
    if k == "rep":
        return bytes.fromhex(spec["byte"]) * spec["n"]
    if k == "hex":
        return bytes.fromhex(spec["hex"])
    raise ValueError(k)


def run_vector(v):
    M = _gen(v["M"])
    L = v["L"]
    if v["fn"] in ("TurboSHAKE128", "TurboSHAKE256"):
        c = 128 if v["fn"].endswith("128") else 256
        out = turboshake(c, M, int(v["D"], 16), L)
    else:
        c = 128 if v["fn"].endswith("128") else 256
        out = KT(c, M, _gen(v["C"]), L)
        S = kt_S(M, _gen(v["C"]))
        out2, _ = k12_jobs(c, S, L)
        assert out2 == out, "job decomposition differs from monolithic KT"
    tail = v.get("tail")
    if tail:
        out = out[-tail:]
    return out.hex()


def selftest(path):
    with open(path) as f:
        vecs = json.load(f)["vectors"]
    a = [(0x0123456789ABCDEF * (i + 1)) & _M64 for i in range(25)]
    b = list(a)
    for _ in range(3):
        keccak_p(a, 12)
        keccak_p_slow(b, 12)
    assert a == b, "table-driven Keccak-p differs from the step-by-step definition"
    bad = 0
    for v in vecs:
        got = run_vector(v)
        ok = got == v["expected"].lower()
        bad += not ok
        print(("PASS " if ok else "FAIL ") + v["id"])
    print(f"{len(vecs) - bad}/{len(vecs)} vectors pass")
    return bad == 0


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--plan":
        for c in (128, 256):
            for j in k12_plan(c, int(sys.argv[2]), CV_LEN[c]):
                print(c, j)
        sys.exit(0)
    here = os.path.dirname(os.path.abspath(__file__))
    sys.exit(0 if selftest(os.path.join(here, "vectors_rfc9861.json")) else 1)
