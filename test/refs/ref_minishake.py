#!/usr/bin/env python3
"""MiniSHAKE reference (R03_minishake), written from IACR ePrint 2026/2363
(Bertoni, Daemen, Hoffert, Mella, Peeters, Van Assche, Van Keer).

Two independent computation paths:

  Path A  minishake(M, D, outlen, c)
          Byte-level, follows Section 1 "Procedure" literally:
          R = 100 - c/8 bytes; M' = M || D || 0x00*  (to a multiple of R);
          M'[-1] ^= 0x80; S = 0^100; absorb S <- f(S ^ (Mi || 0^(100-R)));
          squeeze first R bytes of S, S <- f(S), truncate.
          f = Keccak-p[800, nr=12] on 25 x 32-bit lanes, rounds ir = 10..21.

  Path B  minishake_via_equivalence(M, D, outlen, c)
          Bit-level, Section 3 "Equivalence":
          MS_c(M || unpad(D)) with MS_c = sponge[Keccak-p[800,12], pad10*1, r=800-c]
          as in FIPS 202. Bits LSB-first within each byte; state is a bit
          array A[x][y][z]; rho offsets, iota constants and round indices are
          generated from the FIPS 202 algorithms (Alg. 2-6), not from tables.

The two paths share no code.  Only D in 0x01..0x7F and c in {8,16,..,512}
are accepted, as the paper restricts them.  Default D = 0x01.
"""

# ---------------------------------------------------------------- common checks
def _check(c, D):
    if not (isinstance(c, int) and c % 8 == 0 and 0 < c <= 512):
        raise ValueError("capacity c must be a multiple of 8, 8..512 (paper Sec. 1)")
    if not (0x01 <= D <= 0x7F):
        raise ValueError("D must be in 0x01..0x7F (paper Sec. 1)")

# ================================================================ PATH A (lanes)
_MASK = 0xFFFFFFFF
# Keccak-f[800] rho offsets r[x][y] mod 32 (FIPS 202 Table 2, reduced mod w=32)
_RHO_A = [[0, 4, 3, 9, 18], [1, 12, 10, 13, 2], [30, 6, 11, 15, 29],
          [28, 23, 25, 21, 24], [27, 20, 7, 8, 14]]
# Keccak-f[800] round constants RC[0..21] (32-bit truncation of the Keccak-f[1600] RCs)
_RC_A = [0x00000001, 0x00008082, 0x0000808A, 0x80008000, 0x0000808B, 0x80000001,
         0x80008081, 0x00008009, 0x0000008A, 0x00000088, 0x80008009, 0x8000000A,
         0x8000808B, 0x0000008B, 0x00008089, 0x00008003, 0x00008002, 0x00000080,
         0x0000800A, 0x8000000A, 0x80008081, 0x00008080]

def _rol(v, n):
    return ((v << n) | (v >> (32 - n))) & _MASK if n else v

def keccak_f800_round(A, ir):
    """One Keccak-f[800] round with round index ir; A is a list of 25 lanes, A[x+5y]."""
    C = [A[x] ^ A[x + 5] ^ A[x + 10] ^ A[x + 15] ^ A[x + 20] for x in range(5)]
    Dt = [C[(x - 1) % 5] ^ _rol(C[(x + 1) % 5], 1) for x in range(5)]
    A = [A[i] ^ Dt[i % 5] for i in range(25)]
    B = [0] * 25
    for x in range(5):
        for y in range(5):
            B[y + 5 * ((2 * x + 3 * y) % 5)] = _rol(A[x + 5 * y], _RHO_A[x][y])
    A = [B[x + 5 * y] ^ ((~B[(x + 1) % 5 + 5 * y]) & B[(x + 2) % 5 + 5 * y])
         for y in range(5) for x in range(5)]
    A[0] ^= _RC_A[ir]
    return A

def keccak_p800_lanes(A, nr=12):
    for ir in range(22 - nr, 22):      # 12 + 2*5 - nr .. 21  -> 10..21 for nr = 12
        A = keccak_f800_round(A, ir)
    return A

def f_bytes(S):
    A = [int.from_bytes(S[4 * i:4 * i + 4], "little") for i in range(25)]
    A = keccak_p800_lanes(A, 12)
    return bytearray(b"".join(a.to_bytes(4, "little") for a in A))

def minishake(M, D=0x01, outlen=32, c=256):
    """Path A: MiniSHAKE[c](M, D), first outlen bytes."""
    _check(c, D)
    R = 100 - c // 8
    Mp = bytearray(M) + bytes([D])
    Mp += bytes((-len(Mp)) % R)            # minimum number of 0x00 bytes
    Mp[-1] ^= 0x80
    S = bytearray(100)
    for i in range(0, len(Mp), R):
        blk = Mp[i:i + R] + bytes(100 - R)
        S = f_bytes(bytes(a ^ b for a, b in zip(S, blk)))
    out = bytearray()
    while len(out) < outlen:
        out += S[:R]
        S = f_bytes(S)
    return bytes(out[:outlen])

def minishake128(M, D=0x01, outlen=32): return minishake(M, D, outlen, 256)
def minishake256(M, D=0x01, outlen=64): return minishake(M, D, outlen, 512)

# ================================================================ PATH B (bits)
_W = 32
_L = 5

def _rc_bit(t):                          # FIPS 202 Algorithm 5
    if t % 255 == 0:
        return 1
    R = [1, 0, 0, 0, 0, 0, 0, 0]
    for _ in range(1, t % 255 + 1):
        R = [0] + R
        R[0] ^= R[8]; R[4] ^= R[8]; R[5] ^= R[8]; R[6] ^= R[8]
        R = R[:8]
    return R[0]

def _rho_offsets():                      # FIPS 202 Algorithm 2 (offsets (t+1)(t+2)/2)
    off = {(0, 0): 0}
    x, y = 1, 0
    for t in range(24):
        off[(x, y)] = ((t + 1) * (t + 2) // 2) % _W
        x, y = y, (2 * x + 3 * y) % 5
    return off

_RHO_B = _rho_offsets()

def _rnd_bits(A, ir):                    # FIPS 202 Algorithms 1-6, A[x][y][z]
    w = _W
    C = [[A[x][0][z] ^ A[x][1][z] ^ A[x][2][z] ^ A[x][3][z] ^ A[x][4][z] for z in range(w)] for x in range(5)]
    Dd = [[C[(x - 1) % 5][z] ^ C[(x + 1) % 5][(z - 1) % w] for z in range(w)] for x in range(5)]
    A = [[[A[x][y][z] ^ Dd[x][z] for z in range(w)] for y in range(5)] for x in range(5)]
    A = [[[A[x][y][(z - _RHO_B[(x, y)]) % w] for z in range(w)] for y in range(5)] for x in range(5)]
    A = [[[A[(x + 3 * y) % 5][x][z] for z in range(w)] for y in range(5)] for x in range(5)]
    A = [[[A[x][y][z] ^ ((A[(x + 1) % 5][y][z] ^ 1) & A[(x + 2) % 5][y][z]) for z in range(w)]
          for y in range(5)] for x in range(5)]
    for j in range(_L + 1):
        A[0][0][(1 << j) - 1] ^= _rc_bit(j + 7 * ir)
    return A

def keccak_p800_bits(S, nr=12):
    """S: list of 800 bits, S[w(5y+x)+z]."""
    w = _W
    A = [[[S[w * (5 * y + x) + z] for z in range(w)] for y in range(5)] for x in range(5)]
    for ir in range(12 + 2 * _L - nr, 12 + 2 * _L):
        A = _rnd_bits(A, ir)
    return [A[x][y][z] for y in range(5) for x in range(5) for z in range(w)]

def _bytes_to_bits(b):
    return [(byte >> i) & 1 for byte in b for i in range(8)]

def _bits_to_bytes(bits):
    return bytes(sum(bits[8 * k + i] << i for i in range(8)) for k in range(len(bits) // 8))

def unpad(D):
    """Paper Sec. 3: D as 8 bits LSB-first, drop trailing '0's, then the last '1'."""
    bits = [(D >> i) & 1 for i in range(8)]
    while bits and bits[-1] == 0:
        bits.pop()
    bits.pop()
    return bits

def sponge_ms(Nbits, d_bits, c):
    """sponge[Keccak-p[800,12], pad10*1, r=800-c](N, d) per FIPS 202 Algorithm 8."""
    b, r = 800, 800 - c
    j = (-len(Nbits) - 2) % r
    P = Nbits + [1] + [0] * j + [1]
    S = [0] * b
    for i in range(0, len(P), r):
        S = keccak_p800_bits([s ^ p for s, p in zip(S, P[i:i + r] + [0] * c)])
    Z = []
    while True:
        Z += S[:r]
        if len(Z) >= d_bits:
            return Z[:d_bits]
        S = keccak_p800_bits(S)

def minishake_via_equivalence(M, D=0x01, outlen=32, c=256):
    """Path B: MS_c(M || unpad(D)), first outlen bytes."""
    _check(c, D)
    return _bits_to_bytes(sponge_ms(_bytes_to_bits(M) + unpad(D), 8 * outlen, c))

# ---------------------------------------------------------------- self test
if __name__ == "__main__":
    assert unpad(0x01) == [] and unpad(0x0B) == [1, 1, 0]          # paper's own examples
    assert [_RHO_B[(x, y)] for x in range(5) for y in range(5)] == [v for row in _RHO_A for v in row]
    for ir in range(22):
        rc = sum(_rc_bit(j + 7 * ir) << ((1 << j) - 1) for j in range(_L + 1))
        assert rc == _RC_A[ir], ir
    for c in (256, 512):
        for D in (0x01, 0x06, 0x0B, 0x1F, 0x7F):
            for n in (0, 1, 35, 36, 37, 67, 68, 69):
                m = bytes((i * 7 + 3) & 0xFF for i in range(n))
                assert minishake(m, D, 80, c) == minishake_via_equivalence(m, D, 80, c), (c, D, n)
    print("self-test OK; MiniSHAKE128('') =", minishake128(b"").hex())
