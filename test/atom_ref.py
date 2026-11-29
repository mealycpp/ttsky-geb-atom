# SPDX-License-Identifier: Apache-2.0
"""Reference model for GEB-ATOM: Keccak-p[1600] over a round range, two Keccak-p[800,12] cores,
and the byte layouts the chip uses. The Keccak-p[1600] model is checked against hashlib's SHAKE256
in the test itself; the Keccak-p[800] model is minishake_ref (checked against turboshake.js)."""
from minishake_ref import keccak_p800_12, lanes_from_bytes as lanes32, bytes_from_lanes as bytes32

M64 = (1 << 64) - 1
RHO = [0, 1, 62, 28, 27, 36, 44, 6, 55, 20, 3, 10, 43, 25, 39, 41, 45, 15, 21, 8, 18, 2, 61, 56, 14]


def _rcbit(t):
    r = 1
    for _ in range(t % 255):
        r <<= 1
        if r & 0x100:
            r ^= 0x171
    return r & 1


RC = [sum(_rcbit(j + 7 * i) << ((1 << j) - 1) for j in range(7)) for i in range(24)]


def rol64(v, n):
    n %= 64
    return ((v << n) | (v >> (64 - n))) & M64 if n else v


def keccak_p1600(state200: bytes, first: int, last: int) -> bytes:
    A = [int.from_bytes(state200[8 * i:8 * i + 8], "little") for i in range(25)]
    for ir in range(first, last + 1):
        C = [A[x] ^ A[x + 5] ^ A[x + 10] ^ A[x + 15] ^ A[x + 20] for x in range(5)]
        D = [C[(x - 1) % 5] ^ rol64(C[(x + 1) % 5], 1) for x in range(5)]
        A = [A[i] ^ D[i % 5] for i in range(25)]
        B = [0] * 25
        for x in range(5):
            for y in range(5):
                B[y + 5 * ((2 * x + 3 * y) % 5)] = rol64(A[x + 5 * y], RHO[x + 5 * y])
        A = [B[i] ^ (~B[(i % 5 + 1) % 5 + 5 * (i // 5)] & M64 & B[(i % 5 + 2) % 5 + 5 * (i // 5)])
             for i in range(25)]
        A[0] ^= RC[ir]
    return b"".join(a.to_bytes(8, "little") for a in A)


def p800(core100: bytes) -> bytes:
    return bytes32(keccak_p800_12(lanes32(core100)))


def join(c0: bytes, c1: bytes) -> bytes:
    """Two 100-byte core states -> the 200-byte register image (lane L = {core1 word, core0 word})."""
    assert len(c0) == len(c1) == 100
    out = bytearray()
    for L in range(25):
        out += c0[4 * L:4 * L + 4] + c1[4 * L:4 * L + 4]
    return bytes(out)


def split(img: bytes):
    c0, c1 = bytearray(), bytearray()
    for L in range(25):
        c0 += img[8 * L:8 * L + 4]
        c1 += img[8 * L + 4:8 * L + 8]
    return bytes(c0), bytes(c1)


def interleave16(f0: bytes, f1: bytes) -> bytes:
    """Two 16-byte core fields as they appear in the single-state message: 4 bytes of each in turn."""
    return b"".join(f0[4 * k:4 * k + 4] + f1[4 * k:4 * k + 4] for k in range(4))


def mini_block(x, right, seed, addr, D):
    """Core-view block: 64 field bytes | D 0 0 80 | 32 zero bytes, already padded (MiniSHAKE128)."""
    return x + right + seed + addr + bytes([D, 0, 0, 0x80]) + bytes(32)


def single_message(x32, right32, s0, s1, a0, a1):
    """The 128-byte single-state message the chip hashes in CHAIN/MERGE (rate 136)."""
    return x32 + right32 + interleave16(s0, s1) + interleave16(a0, a1)


def single_block(msg128, D):
    blk = bytearray(200)
    blk[:128] = msg128
    blk[128] ^= D
    blk[135] ^= 0x80
    return bytes(blk)
