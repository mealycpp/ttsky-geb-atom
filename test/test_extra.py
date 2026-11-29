# TurboSHAKE128 PATH (rate 168), two D bytes, height 6; plus TurboSHAKE128 / SHA3-224 MERGE right after a PATH.
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles
from test import Host, il4, WR_A, GO, MERGE, PATH
from ref_rfc9861 import TurboSHAKE128


@cocotb.test()
async def test_extra(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.ena.value = 1; dut.ui_in.value = 0; dut.uio_in.value = 0; dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 3)
    h = Host(dut)
    r = random.Random(4242)
    rb = lambda n: bytes(r.getrandbits(8) for _ in range(n))
    res = []
    s0, s1, a0, a1 = rb(16), rb(16), bytearray(rb(16)), bytearray(rb(16))
    await h.fields(s0, a0, s1, a1)
    S = il4(s0, s1)
    for D in (0x1F, 0x0B):
        await h.params(D, PATH, 12, 23, 168, 32, 1)
        node = rb(32)
        await h.data(node)
        for lev in range(6):
            aa0, aa1 = bytearray(a0), bytearray(a1); aa0[14] = lev; aa1[14] = lev
            for b in aa0: await h.cmd(WR_A, b, 0)
            for b in aa1: await h.cmd(WR_A, b, 1)
            right = r.getrandbits(1); sib = rb(32)
            await h.cmd(GO, 0, right); await h.data(sib)
            node = TurboSHAKE128(((sib + node) if right else (node + sib)) + S + il4(bytes(aa0), bytes(aa1)), D, 32)
        got = await h.read(32)
        res.append((f"path_turboshake128_D{D:02X}_h6", got == node))
        # MERGE right after, with the address register as PATH left it
        L, R = rb(32), rb(32)
        await h.params(D, MERGE, 12, 23, 168, 32, 1)
        await h.data(L + R); await h.cmd(GO)
        res.append((f"merge_turboshake128_after_path_D{D:02X}",
                    (await h.read(32)) == TurboSHAKE128(L + R + S + il4(bytes(aa0), bytes(aa1)), D, 32)))
    for n, ok in res: dut._log.info(f"{n}: {'OK' if ok else 'MISMATCH'}")
    bad = [n for n, ok in res if not ok]
    dut._log.info(f"EXTRA: {len(res) - len(bad)}/{len(res)} OK; bad={bad}")
    assert not bad
