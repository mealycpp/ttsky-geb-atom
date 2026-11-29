# SPDX-License-Identifier: Apache-2.0
# GEB-ATOM microsequencer: every function checked against independent references
# (hashlib FIPS 202, RFC 9861 TurboSHAKE, ePrint 2026/2363 MiniSHAKE). Free-running clock,
# host driven through the TOGGLE/ACK handshake exactly as the RP2350 firmware would.
import hashlib, os, random, sys
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, ReadOnly

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("GEB_REFS", os.path.join(HERE, "refs")))
from ref_minishake import minishake128
from ref_rfc9861 import TurboSHAKE128, TurboSHAKE256

DATA, PARAM, WR_S, WR_A, FINAL, GO, READ = 1, 2, 3, 4, 5, 6, 7
DUAL, CHAIN, MERGE, HASH, PATH = 1, 2, 4, 8, 16


class Host:
    def __init__(self, dut):
        self.d, self.tog, self.cmds, self.cyc0 = dut, 0, 0, 0
        self.sent = 0      # DATA bytes sent (the chip counts consumed bytes mod 256 on uo)
        self.polls = 0

    async def cmd(self, c, b=0, sel=0):
        d = self.d
        self.tog ^= 1
        d.ui_in.value = b & 0xFF
        d.uio_in.value = (c & 7) | (sel << 3) | (self.tog << 4)
        self.cmds += 1
        while True:
            await RisingEdge(d.clk)
            await ReadOnly()
            if ((int(d.uio_out.value) >> 6) & 1) == self.tog:
                break
        await RisingEdge(d.clk)
        return int(d.uo_out.value)

    async def params(self, D, mode, first, last, rate=136, n=32, count=1):
        for b in (D, mode, first, last, rate, n, count & 0xFF, count >> 8):
            await self.cmd(PARAM, b)

    async def consumed(self):
        await ReadOnly()
        self.polls += 1
        return int(self.d.uo_out.value)

    async def data(self, bs):
        # burst: no ACK per byte; hold each byte 2 clocks after its flip, <= 8 bytes in flight
        d = self.d
        # the FIFO is empty at the start of a burst (every other command waits for that), and uo
        # shows the consumed count only after the first DATA: no credit check for the first 8
        for k, b in enumerate(bs):
            while k >= 8 and ((self.sent - await self.consumed()) & 0xFF) >= 8:
                await RisingEdge(d.clk)
            await RisingEdge(d.clk)
            self.tog ^= 1
            d.ui_in.value = b & 0xFF
            d.uio_in.value = DATA | (self.tog << 4)
            self.sent += 1
            self.cmds += 1
            await ClockCycles(d.clk, 2)
        while bs and (await self.consumed()) != (self.sent & 0xFF):
            await RisingEdge(d.clk)
        await RisingEdge(d.clk)

    async def read(self, n):
        return bytes([await self.cmd(READ) for _ in range(n)])

    async def fields(self, s0, a0, s1, a1):
        for b in s0: await self.cmd(WR_S, b, 0)
        for b in a0: await self.cmd(WR_A, b, 0)
        for b in s1: await self.cmd(WR_S, b, 1)
        for b in a1: await self.cmd(WR_A, b, 1)


def join(c0, c1):      # two core byte strings -> image order (4 bytes of each in turn)
    return b"".join(c0[4 * k:4 * k + 4] + c1[4 * k:4 * k + 4] for k in range(len(c0) // 4))


def split(img):
    n = len(img) // 8
    return (b"".join(img[8 * k:8 * k + 4] for k in range(n)), b"".join(img[8 * k + 4:8 * k + 8] for k in range(n)))


def il4(f0, f1):
    return b"".join(f0[4 * k:4 * k + 4] + f1[4 * k:4 * k + 4] for k in range(4))


def log(dut, s):
    dut._log.info(s)
    with open(os.path.join(HERE, "useq_cycles.csv"), "a") as f:
        f.write(s + "\n")


@cocotb.test()
async def test_useq(dut):
    open(os.path.join(HERE, "useq_cycles.csv"), "w").write("case,cycles,host_cmds,check,proto=useq_v2_burst_ss4\n")
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 3)
    h = Host(dut)
    r = random.Random(2026)
    cyc = [0]

    async def counter():
        while True:
            await RisingEdge(dut.clk)
            cyc[0] += 1
    cocotb.start_soon(counter())

    def mark():
        return cyc[0], h.cmds

    def done(name, m, ok):
        assert ok, f"{name}: mismatch"
        log(dut, f"{name},{cyc[0] - m[0]},{h.cmds - m[1]},OK")

    # ---- HASH: SHA3 / SHAKE / TurboSHAKE, lengths around the rate, squeeze past the rate
    cases = [("sha3_256", 0x06, 0, 23, 136, 32, lambda m, n: hashlib.sha3_256(m).digest()),
             ("sha3_512", 0x06, 0, 23, 72, 64, lambda m, n: hashlib.sha3_512(m).digest()),
             ("shake128", 0x1F, 0, 23, 168, 32, lambda m, n: hashlib.shake_128(m).digest(n)),
             ("shake256", 0x1F, 0, 23, 136, 32, lambda m, n: hashlib.shake_256(m).digest(n)),
             ("turboshake128", 0x1F, 12, 23, 168, 32, lambda m, n: TurboSHAKE128(m, 0x1F, n)),
             ("turboshake256", 0x1F, 12, 23, 136, 32, lambda m, n: TurboSHAKE256(m, 0x1F, n))]
    for name, D, f, l, R, n, ref in cases:
        await h.params(D, HASH, f, l, R, n, 1)
        for L in (0, 1, R - 1, R, R + 1, 300):
            msg = bytes(r.getrandbits(8) for _ in range(L))
            m = mark()
            await h.data(msg)
            await h.cmd(FINAL)
            got = await h.read(n)
            done(f"{name}_len{L}", m, got == ref(msg, n))
    # XOF output longer than the rate
    await h.params(0x1F, HASH, 0, 23, 168, 0, 1)
    msg = b"GEB-ATOM"
    m = mark()
    await h.data(msg); await h.cmd(FINAL)
    got = await h.read(400)
    done("shake128_out400", m, got == hashlib.shake_128(msg).digest(400))

    # ---- CHAIN, dual MiniSHAKE128 (two chains at once), 1 and 40 steps
    s0, s1 = bytes(r.getrandbits(8) for _ in range(16)), bytes(r.getrandbits(8) for _ in range(16))
    a0, a1 = bytearray(r.getrandbits(8) for _ in range(16)), bytearray(r.getrandbits(8) for _ in range(16))
    await h.fields(s0, a0, s1, a1)
    for K in (1, 40):
        x0, x1 = bytes(r.getrandbits(8) for _ in range(16)), bytes(r.getrandbits(8) for _ in range(16))
        await h.params(0x1F, DUAL | CHAIN, 10, 21, 68, 16, K)
        m = mark()
        await h.data(join(x0, x1)); await h.cmd(GO)
        g0, g1 = split(await h.read(32))
        for _ in range(K):
            x0 = minishake128(x0 + bytes(16) + s0 + bytes(a0), 0x1F, 16)
            x1 = minishake128(x1 + bytes(16) + s1 + bytes(a1), 0x1F, 16)
            a0[15] = (a0[15] + 1) & 0xFF; a1[15] = (a1[15] + 1) & 0xFF
        done(f"minishake_chain_dual_{K}", m, (g0, g1) == (x0, x1))

    # ---- CHAIN, single TurboSHAKE256, 100 steps (template message, rate 136)
    x = bytes(r.getrandbits(8) for _ in range(32))
    await h.params(0x1F, CHAIN, 12, 23, 136, 32, 100)
    m = mark()
    await h.data(x); await h.cmd(GO)
    got = await h.read(32)
    for _ in range(100):
        x = TurboSHAKE256(x + bytes(32) + il4(s0, s1) + il4(bytes(a0), bytes(a1)), 0x1F, 32)
        a0[15] = (a0[15] + 1) & 0xFF; a1[15] = (a1[15] + 1) & 0xFF
    done("turboshake_chain_100", m, got == x)

    # ---- MERGE, dual MiniSHAKE128: two Merkle parents at once, 32-byte outputs
    for k in range(4):
        l0, r0, l1, r1 = (bytes(r.getrandbits(8) for _ in range(16)) for _ in range(4))
        await h.params(0x02, DUAL | MERGE, 10, 21, 68, 32, 1)
        m = mark()
        await h.data(join(l0 + r0, l1 + r1)); await h.cmd(GO)
        g0, g1 = split(await h.read(64))
        e0 = minishake128(l0 + r0 + s0 + bytes(a0), 0x02, 32)
        e1 = minishake128(l1 + r1 + s1 + bytes(a1), 0x02, 32)
        done(f"minishake_merge_dual_{k}", m, (g0, g1) == (e0, e1))

    # ---- PATH: two authentication paths of height 8 at once, node kept on chip
    await h.params(0x02, DUAL | PATH, 10, 21, 68, 16, 1)
    n0, n1 = bytes(r.getrandbits(8) for _ in range(16)), bytes(r.getrandbits(8) for _ in range(16))
    m = mark()
    await h.data(join(n0, n1))
    for lev in range(8):
        aa0, aa1 = bytearray(a0), bytearray(a1)
        aa0[14] = lev; aa1[14] = lev
        for b in aa0: await h.cmd(WR_A, b, 0)
        for b in aa1: await h.cmd(WR_A, b, 1)
        right = r.getrandbits(1)
        sib0, sib1 = bytes(r.getrandbits(8) for _ in range(16)), bytes(r.getrandbits(8) for _ in range(16))
        await h.cmd(GO, 0, right)
        await h.data(join(sib0, sib1))
        m0 = (sib0 + n0) if right else (n0 + sib0)
        m1 = (sib1 + n1) if right else (n1 + sib1)
        n0 = minishake128(m0 + s0 + bytes(aa0), 0x02, 32)[:16]
        n1 = minishake128(m1 + s1 + bytes(aa1), 0x02, 32)[:16]
    g0, g1 = split(await h.read(32))
    done("minishake_path_dual_h8", m, (g0, g1) == (n0, n1))
