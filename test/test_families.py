# CHAIN / MERGE / PATH across hash families: the cases test.py does not cover.
# References: hashlib (FIPS 202), RFC 9861 TurboSHAKE, MiniSHAKE (Keccak-p[800], rounds 10..21).
import hashlib, random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles
from test import Host, join, split, il4, log, DATA, PARAM, WR_S, WR_A, FINAL, GO, READ, DUAL, CHAIN, MERGE, HASH, PATH
from ref_minishake import minishake128
from ref_rfc9861 import TurboSHAKE256


def sha3_256(m, D, n): return hashlib.sha3_256(m).digest()[:n]
def shake256(m, D, n): return hashlib.shake_256(m).digest(n)
def tshake256(m, D, n): return TurboSHAKE256(m, D, n)


@cocotb.test()
async def test_families(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.ena.value = 1; dut.ui_in.value = 0; dut.uio_in.value = 0; dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 3)
    h = Host(dut)
    r = random.Random(1129)
    rb = lambda n: bytes(r.getrandbits(8) for _ in range(n))
    res = []

    def check(name, ok):
        res.append((name, ok))
        dut._log.info(f"{name}: {'OK' if ok else 'MISMATCH'}")

    s0, s1 = rb(16), rb(16)
    a0, a1 = bytearray(rb(16)), bytearray(rb(16))
    await h.fields(s0, a0, s1, a1)
    S, A = il4(s0, s1), lambda: il4(bytes(a0), bytes(a1))

    # ---- single-state CHAIN: SHAKE256 (24 rounds), SHA3-256, TurboSHAKE256 with another D
    fams = [("shake256", 0x1F, 0, shake256), ("sha3_256", 0x06, 0, sha3_256),
            ("turboshake256_D0B", 0x0B, 12, tshake256)]
    for name, D, first, ref in fams:
        for K in (1, 17):
            x = rb(32)
            await h.params(D, CHAIN, first, 23, 136, 32, K)
            await h.data(x); await h.cmd(GO)
            got = await h.read(32)
            for _ in range(K):
                x = ref(x + bytes(32) + S + A(), D, 32)
                a0[15] = (a0[15] + 1) & 0xFF; a1[15] = (a1[15] + 1) & 0xFF
            check(f"chain_{name}_{K}", got == x)

    # ---- single-state MERGE: SHAKE256, SHA3-256, TurboSHAKE256
    for name, D, first, ref in fams + [("turboshake256", 0x1F, 12, tshake256)]:
        for k in range(3):
            L, R = rb(32), rb(32)
            await h.params(D, MERGE, first, 23, 136, 32, 1)
            await h.data(L + R); await h.cmd(GO)
            got = await h.read(32)
            check(f"merge_{name}_{k}", got == ref(L + R + S + A(), D, 32))

    # ---- single-state PATH, height 8: SHAKE256 and TurboSHAKE256
    for name, D, first, ref in [("shake256", 0x1F, 0, shake256), ("turboshake256", 0x1F, 12, tshake256)]:
        await h.params(D, PATH, first, 23, 136, 32, 1)
        node = rb(32)
        await h.data(node)
        for lev in range(8):
            aa0, aa1 = bytearray(a0), bytearray(a1)
            aa0[14] = lev; aa1[14] = lev
            for b in aa0: await h.cmd(WR_A, b, 0)
            for b in aa1: await h.cmd(WR_A, b, 1)
            right = r.getrandbits(1)
            sib = rb(32)
            await h.cmd(GO, 0, right)
            await h.data(sib)
            m = (sib + node) if right else (node + sib)
            node = ref(m + S + il4(bytes(aa0), bytes(aa1)), D, 32)
        got = await h.read(32)
        check(f"path_{name}_h8", got == node)

    # ---- dual MiniSHAKE with other domain bytes (CHAIN D=0x0B, MERGE D=0x1F)
    await h.fields(s0, a0, s1, a1)          # PATH left the level byte in the address register
    for k in range(2):
        x0, x1 = rb(16), rb(16)
        await h.params(0x0B, DUAL | CHAIN, 10, 21, 68, 16, 9)
        await h.data(join(x0, x1)); await h.cmd(GO)
        g0, g1 = split(await h.read(32))
        for _ in range(9):
            x0 = minishake128(x0 + bytes(16) + s0 + bytes(a0), 0x0B, 16)
            x1 = minishake128(x1 + bytes(16) + s1 + bytes(a1), 0x0B, 16)
            a0[15] = (a0[15] + 1) & 0xFF; a1[15] = (a1[15] + 1) & 0xFF
        check(f"chain_minishake_dual_D0B_{k}", (g0, g1) == (x0, x1))
        l0, r0, l1, r1 = rb(16), rb(16), rb(16), rb(16)
        await h.params(0x1F, DUAL | MERGE, 10, 21, 68, 32, 1)
        await h.data(join(l0 + r0, l1 + r1)); await h.cmd(GO)
        g0, g1 = split(await h.read(64))
        check(f"merge_minishake_dual_D1F_{k}",
              (g0, g1) == (minishake128(l0 + r0 + s0 + bytes(a0), 0x1F, 32), minishake128(l1 + r1 + s1 + bytes(a1), 0x1F, 32)))

    # ---- after all of that, a plain HASH still works (state and mode fully released)
    await h.params(0x06, HASH, 0, 23, 136, 32, 1)
    await h.data(b"abc"); await h.cmd(FINAL)
    check("hash_sha3_256_abc_after", (await h.read(32)) == hashlib.sha3_256(b"abc").digest())

    bad = [n for n, ok in res if not ok]
    dut._log.info(f"FAMILIES: {len(res) - len(bad)}/{len(res)} OK; bad={bad}")
    assert not bad, f"mismatch: {bad}"
