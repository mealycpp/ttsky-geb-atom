# Direct engine test (geb_engine, v3 pin protocol): one permutation vs the reference.
import os, random, sys
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, ReadOnly
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "refs"))
from ref_rfc9861 import keccak_p
from ref_minishake import keccak_p800_lanes

RING, CLR, WR_CFG, START = 1, 2, 5, 6


async def put(d, cmd, b=0):
    d.ui_in.value = b; d.uio_in.value = cmd
    await RisingEdge(d.clk)


@cocotb.test()
async def perm(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    e = dut
    dut.ena.value = 1; dut.rst_n.value = 0; dut.uio_in.value = 0; dut.ui_in.value = 0
    await ClockCycles(dut.clk, 4); dut.rst_n.value = 1; await ClockCycles(dut.clk, 2)
    # drive the engine pins directly (bypass the microsequencer): force its inputs
    r = random.Random(5)
    for dual, first, last in ((0, 23, 23), (0, 0, 23), (0, 12, 23), (1, 21, 21), (1, 10, 21)):
        st = [r.getrandbits(64) for _ in range(25)]
        img = b"".join(x.to_bytes(8, "little") for x in st)
        e.ui_in.value = 0; e.uio_in.value = CLR; await RisingEdge(dut.clk)
        for b in img:
            e.ui_in.value = b; e.uio_in.value = RING; await RisingEdge(dut.clk)
        for b in (0x1F, dual, first, last, 1, 0):
            e.ui_in.value = b; e.uio_in.value = WR_CFG; await RisingEdge(dut.clk)
        e.ui_in.value = 0; e.uio_in.value = START; await RisingEdge(dut.clk)
        e.uio_in.value = 0
        n = 0
        await ClockCycles(dut.clk, 4)
        while True:
            await ReadOnly()
            if not (int(e.uio_out.value) >> 7) & 1: break
            await RisingEdge(dut.clk); n += 1
            if n > 20000:
                dut._log.info(f"stuck: ts={int(dut.ts.value)} ri={int(dut.ri.value)} ph={int(dut.u_core.ph.value)} c={int(dut.u_core.c.value)}")
                assert False
        await RisingEdge(dut.clk)
        out = []
        e.uio_in.value = RING; e.ui_in.value = 0
        for _ in range(200):
            await RisingEdge(dut.clk); await ReadOnly(); out.append(int(e.uo_out.value))
        await RisingEdge(dut.clk)
        e.uio_in.value = 0
        await ClockCycles(dut.clk, 2)
        got = [int.from_bytes(bytes(out[8 * i:8 * i + 8]), "little") for i in range(25)]
        if dual:
            nr = last - first + 1
            c0 = keccak_p800_lanes([x & 0xFFFFFFFF for x in st], nr); c1 = keccak_p800_lanes([x >> 32 for x in st], nr)
            exp = [c0[i] | (c1[i] << 32) for i in range(25)]
        else:
            exp = keccak_p(list(st), last - first + 1)
        dut._log.info(f"dual={dual} rounds {first}..{last}: cycles {n + 4}, match={got == exp}")
        assert got == exp
