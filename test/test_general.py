# Generalized tree jobs: CHAIN / MERGE for the rate-168 and rate-144 families (pad lane from RATE)
# (SHA3-224 with 28-byte nodes); MODE b5 is not a mode and must change nothing.
# References: hashlib (FIPS 202), RFC 9861 TurboSHAKE, FIPS 205 F / H definitions, MiniSHAKE.
import hashlib, random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles
from test import Host, join, split, il4, DATA, WR_S, WR_A, FINAL, GO, DUAL, CHAIN, MERGE, HASH, PATH
from ref_minishake import minishake128
from ref_rfc9861 import TurboSHAKE128

FIPS = 0x20


def halves(b32):          # 32-byte field -> (core-0 bytes, core-1 bytes) as the chip interleaves them
    return (b32[0:4] + b32[8:12] + b32[16:20] + b32[24:28], b32[4:8] + b32[12:16] + b32[20:24] + b32[28:32])


@cocotb.test()
async def test_general(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.ena.value = 1; dut.ui_in.value = 0; dut.uio_in.value = 0; dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 3)
    h = Host(dut)
    r = random.Random(20261129)
    rb = lambda n: bytes(r.getrandbits(8) for _ in range(n))
    res = []

    def check(name, ok):
        res.append((name, ok))
        dut._log.info(f"{name}: {'OK' if ok else 'MISMATCH'}")

    async def load(seed32, adrs32):
        s0, s1 = halves(seed32); a0, a1 = halves(adrs32)
        await h.fields(s0, a0, s1, a1)

    # ---- rate 168 / 144 families, original template order (x || y | 0 || seed || addr)
    s0, s1, a0, a1 = rb(16), rb(16), bytearray(rb(16)), bytearray(rb(16))
    await h.fields(s0, a0, s1, a1)
    S, A = il4(s0, s1), lambda: il4(bytes(a0), bytes(a1))
    fam = [("shake128", 0x1F, 0, 168, lambda m, n: hashlib.shake_128(m).digest(n)),
           ("turboshake128", 0x1F, 12, 168, lambda m, n: TurboSHAKE128(m, 0x1F, n)),
           ("turboshake128_D07", 0x07, 12, 168, lambda m, n: TurboSHAKE128(m, 0x07, n))]
    for name, D, first, R, ref in fam:
        for K in (1, 9):
            x = rb(32)
            await h.params(D, CHAIN, first, 23, R, 32, K)
            await h.data(x); await h.cmd(GO)
            got = await h.read(32)
            for _ in range(K):
                x = ref(x + bytes(32) + S + A(), 32)
                a0[15] = (a0[15] + 1) & 0xFF; a1[15] = (a1[15] + 1) & 0xFF
            check(f"chain_{name}_{K}", got == x)
        for k in range(2):
            L, Rr = rb(32), rb(32)
            await h.params(D, MERGE, first, 23, R, 32, 1)
            await h.data(L + Rr); await h.cmd(GO)
            check(f"merge_{name}_{k}", (await h.read(32)) == ref(L + Rr + S + A(), 32))
    # SHA3-224 (rate 144): 28-byte nodes in 32-byte fields (bytes 28..31 zero), MERGE / CHAIN / PATH
    z = lambda d: d[:28] + bytes(4)
    s224 = lambda m: hashlib.sha3_224(m).digest()
    for k in range(2):
        L, Rr = rb(32), rb(32)
        await h.params(0x06, MERGE, 0, 23, 144, 32, 1)
        await h.data(L + z(Rr)); await h.cmd(GO)
        check(f"merge_sha3_224_{k}", (await h.read(28)) == s224(z(L) + z(Rr) + S + A()))
    for K in (1, 9):
        x = rb(32)
        await h.params(0x06, CHAIN, 0, 23, 144, 32, K)
        await h.data(x); await h.cmd(GO)
        got = await h.read(28)
        x = z(x)
        for _ in range(K):
            x = z(s224(x + bytes(32) + S + A()))
            a0[15] = (a0[15] + 1) & 0xFF; a1[15] = (a1[15] + 1) & 0xFF
        check(f"chain_sha3_224_{K}", got == x[:28])
    await h.params(0x06, PATH, 0, 23, 144, 32, 1)
    node = z(rb(32))
    await h.data(node)
    for lev in range(4):
        aa0, aa1 = bytearray(a0), bytearray(a1); aa0[14] = lev; aa1[14] = lev
        for b in aa0: await h.cmd(WR_A, b, 0)
        for b in aa1: await h.cmd(WR_A, b, 1)
        right = r.getrandbits(1); sib = z(rb(32))
        await h.cmd(GO, 0, right); await h.data(sib)
        node = z(s224(((sib + node) if right else (node + sib)) + S + il4(bytes(aa0), bytes(aa1))))
    check("path_sha3_224_h4", (await h.read(28)) == node[:28])
    await h.fields(s0, a0, s1, a1)          # PATH left the level byte in the address register
    # PATH with SHAKE128 (rate 168), height 4
    await h.params(0x1F, PATH, 0, 23, 168, 32, 1)
    node = rb(32)
    await h.data(node)
    for lev in range(4):
        aa0, aa1 = bytearray(a0), bytearray(a1); aa0[14] = lev; aa1[14] = lev
        for b in aa0: await h.cmd(WR_A, b, 0)
        for b in aa1: await h.cmd(WR_A, b, 1)
        right = r.getrandbits(1); sib = rb(32)
        await h.cmd(GO, 0, right); await h.data(sib)
        node = hashlib.shake_128(((sib + node) if right else (node + sib)) + S + il4(bytes(aa0), bytes(aa1))).digest(32)
    check("path_shake128_h4", (await h.read(32)) == node)

    # ---- MODE b5 changes nothing (MiniSHAKE dual chain result unchanged)
    s0, s1, a0, a1 = rb(16), rb(16), bytearray(rb(16)), bytearray(rb(16))
    await h.fields(s0, a0, s1, a1)
    x0, x1 = rb(16), rb(16)
    await h.params(0x1F, DUAL | CHAIN | FIPS, 10, 21, 68, 16, 5)
    await h.data(join(x0, x1)); await h.cmd(GO)
    g0, g1 = split(await h.read(32))
    for _ in range(5):
        x0 = minishake128(x0 + bytes(16) + s0 + bytes(a0), 0x1F, 16)
        x1 = minishake128(x1 + bytes(16) + s1 + bytes(a1), 0x1F, 16)
        a0[15] = (a0[15] + 1) & 0xFF; a1[15] = (a1[15] + 1) & 0xFF
    check("dual_minishake_chain_b5_ignored", (g0, g1) == (x0, x1))

    # ---- plain HASH still right afterwards
    await h.params(0x1F, HASH, 0, 23, 168, 0, 1)
    await h.data(b"GEB"); await h.cmd(FINAL)
    check("hash_shake128_after", (await h.read(64)) == hashlib.shake_128(b"GEB").digest(64))

    bad = [nm for nm, ok in res if not ok]
    dut._log.info(f"GENERAL: {len(res) - len(bad)}/{len(res)} OK; bad={bad}")
    assert not bad, f"mismatch: {bad}"
