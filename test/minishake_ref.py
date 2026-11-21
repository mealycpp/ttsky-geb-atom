"""MiniSHAKE reference (Keccak-p[800, nr=12] sponge). Checked against turboshake.js 1.0.4."""
W = 32; MASK = (1 << W) - 1
def rol(x, n): n %= W; return ((x << n) | (x >> (W - n))) & MASK if n else x
# rotation offsets rho[x][y] (mod 32 for w=32)
RHO = [[0,36,3,41,18],[1,44,10,45,2],[62,6,43,15,61],[28,55,25,21,56],[27,20,39,8,14]]
def _rc(t):
    R = 1
    for _ in range(t % 255):
        R <<= 1
        if R & 0x100: R ^= 0x171
    return R & 1
def round_constant(ir):  # 32-bit truncation
    rc = 0
    for j in range(7):
        pos = (1 << j) - 1
        if pos < W and _rc(j + 7 * ir): rc |= 1 << pos
    return rc
ROUNDS_800 = 22
RC12 = [round_constant(ir) for ir in range(ROUNDS_800 - 12, ROUNDS_800)]  # ir = 10..21
def keccak_round(A, rc):
    # A[x + 5*y], 25 lanes of 32 bits
    C = [A[x] ^ A[x+5] ^ A[x+10] ^ A[x+15] ^ A[x+20] for x in range(5)]
    D = [C[(x-1) % 5] ^ rol(C[(x+1) % 5], 1) for x in range(5)]
    A = [A[i] ^ D[i % 5] for i in range(25)]
    B = [0] * 25
    for x in range(5):
        for y in range(5):
            B[y + 5 * ((2*x + 3*y) % 5)] = rol(A[x + 5*y], RHO[x][y])
    A = [B[i] ^ (~B[(i % 5 + 1) % 5 + 5*(i // 5)] & MASK & B[(i % 5 + 2) % 5 + 5*(i // 5)]) for i in range(25)]
    A[0] ^= rc
    return A
def keccak_p800_12(A):
    for rc in RC12: A = keccak_round(A, rc)
    return A
def lanes_from_bytes(b): return [int.from_bytes(b[4*i:4*i+4], 'little') for i in range(25)]
def bytes_from_lanes(A): return b''.join(a.to_bytes(4, 'little') for a in A)
def minishake(msg, D=0x1F, outlen=32, rate=68):
    st = bytearray(100); pos = 0
    for byte in bytes(msg):
        st[pos] ^= byte; pos += 1
        if pos == rate:
            st = bytearray(bytes_from_lanes(keccak_p800_12(lanes_from_bytes(st)))); pos = 0
    st[pos] ^= D            # domain byte right after the message
    st[rate - 1] ^= 0x80    # final pad bit, last byte of the rate (may share a byte with D)
    out = b''
    while len(out) < outlen:
        st = bytearray(bytes_from_lanes(keccak_p800_12(lanes_from_bytes(st))))
        out += bytes(st[:rate])
    return out[:outlen]
def minishake128(msg, D=0x1F, outlen=32): return minishake(msg, D, outlen, 68)
if __name__ == "__main__":
    import sys, json
    print("RC12 =", [hex(r) for r in RC12])
    vec = []
    for n in [0, 1, 16, 48, 64, 66, 67, 68, 69, 135, 200]:
        m = bytes((i * 7 + 3) & 0xFF for i in range(n))
        for D in (0x01, 0x1F, 0x7F):
            vec.append({"len": n, "D": D, "out": minishake128(m, D, 48).hex()})
    json.dump(vec, open(sys.argv[1] if len(sys.argv) > 1 else "/dev/stdout", "w"))
