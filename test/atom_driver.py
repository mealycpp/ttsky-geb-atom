# SPDX-License-Identifier: Apache-2.0
"""Pin-level driver and self-checking scenarios for GEB-ATOM.

tick(ui, uio) -> (uo, uio_out) applies the inputs before a rising clock edge and returns the
outputs after it. test.py supplies the cocotb implementation.
"""
import hashlib
import random

from atom_ref import (keccak_p1600, p800, join, split, mini_block, single_message, single_block)
from minishake_ref import minishake128

NOP, RING, CLR, WR_S, WR_A, WR_CFG, START = range(7)
SEL = 0x08
DONE, BUSY = 0x40, 0x80
DUAL, CHAIN, MERGE = 0x01, 0x02, 0x04
MINI = (10, 21)     # Keccak-p[800, 12]
TURBO = (12, 23)    # Keccak-p[1600, 12]
SHAKE = (0, 23)     # Keccak-f[1600]


class Atom:
    def __init__(self, tick, log=print):
        self.tick, self.log, self.cycles = tick, log, 0

    async def t(self, ui=0, uio=NOP):
        self.cycles += 1
        return await self.tick(ui, uio)

    async def write(self, cmd, data, sel=0):
        for b in data:
            await self.t(b, cmd | (SEL if sel else 0))

    async def cfg(self, D=0x1F, mode=DUAL, rounds=MINI, count=1):
        await self.write(WR_CFG, bytes([D, mode, rounds[0], rounds[1], count & 0xFF, count >> 8]))

    async def fields(self, s0, a0, s1=None, a1=None):
        await self.write(WR_S, s0, 0)
        await self.write(WR_A, a0, 0)
        if s1 is not None:
            await self.write(WR_S, s1, 1)
            await self.write(WR_A, a1, 1)

    async def load(self, img: bytes):
        """Overwrite the whole state: CLR, then 200 RING cycles."""
        assert len(img) == 200
        await self.t(0, CLR)
        await self.write(RING, img)
        await self.t(0, NOP)
        await self.t(0, NOP)          # the datapath runs one cycle behind the control

    async def ring(self, data: bytes):
        """Rotate 200 bytes, XORing data in (absorb); returns the bytes seen on DOUT (the old state)."""
        assert len(data) == 200
        out = []
        for b in data:
            uo, _ = await self.t(b, RING)
            out.append(uo)
        uo, _ = await self.t(0, NOP)  # the datapath runs one cycle behind the control:
        out.append(uo)                # DOUT shows byte k one tick later than the command
        await self.t(0, NOP)
        return bytes(out[1:])

    async def read(self):
        return await self.ring(bytes(200))

    async def run(self, noise=False, limit=400000):
        """Pulse START, wait for DONE. Returns the cycles after the START cycle until DONE shows."""
        await self.t(0, START)
        n, seen, quiet = 0, False, False
        while True:
            noisy = noise and seen and not quiet
            uo, uio = await self.t(0x5A if noisy else 0, (WR_S if noisy else NOP))
            n += 1
            if uio & BUSY:
                seen = True
                assert uo == 0, "DOUT must be 0 while BUSY"
                assert not (uio & DONE)
                if n >= 9:
                    quiet = True
            elif seen and (uio & DONE):
                return n
            assert n < limit, "timeout waiting for DONE"


def rnd(r, n):
    return bytes(r.getrandbits(8) for _ in range(n))


async def run_all(tick, log=print):
    g = Atom(tick, log)
    r = random.Random(2026_11_27)
    res = {}

    # 0. The Keccak-p[1600] reference agrees with hashlib SHAKE256 (so later checks are anchored).
    m = rnd(r, 128)
    assert keccak_p1600(single_block(m, 0x1F), *SHAKE)[:32] == hashlib.shake_256(m).digest(32)

    # 1. Generic permutation, single state: Keccak-f[1600] of a random state.
    img = rnd(r, 200)
    await g.load(img)
    await g.cfg(D=0x1F, mode=0, rounds=SHAKE, count=1)
    n = await g.run()
    exp = keccak_p1600(img, *SHAKE)
    got = await g.read()
    assert got == exp, "Keccak-f[1600] permutation mismatch"
    assert n == 2 + 24, n
    log(f"1 Keccak-f[1600] permutation        OK  ({n} cycles)")

    # 2. Absorb by RING-XOR, then TurboSHAKE rounds twice in a row (COUNT = 2): XOF of 2 blocks.
    data = rnd(r, 200)
    await g.ring(data)
    await g.cfg(mode=0, rounds=TURBO, count=2)
    n = await g.run()
    exp = keccak_p1600(keccak_p1600(bytes(a ^ b for a, b in zip(exp, data)), *TURBO), *TURBO)
    got = await g.read()
    assert got == exp, "absorb + 2x Keccak-p[1600,12] mismatch"
    assert n == 2 + 24, n
    log(f"2 RING absorb + 2x Keccak-p[1600,12] OK  ({n} cycles)")

    # 3. Same register split: two independent Keccak-p[800,12] states.
    c0, c1 = rnd(r, 100), rnd(r, 100)
    await g.load(join(c0, c1))
    await g.cfg(mode=DUAL, rounds=MINI, count=1)
    n = await g.run()
    got = split(await g.read())
    assert got == (p800(c0), p800(c1)), "dual Keccak-p[800,12] mismatch"
    assert n == 14, n
    log(f"3 split: 2x Keccak-p[800,12]         OK  ({n} cycles)")

    # 4. Dual CHAIN: two MiniSHAKE128 chains at once, 1 step then 40 more continuing in place.
    s0, s1 = rnd(r, 16), rnd(r, 16)
    a0, a1 = bytearray(rnd(r, 16)), bytearray(rnd(r, 16))
    x0, x1 = rnd(r, 16), rnd(r, 16)
    await g.fields(s0, a0, s1, a1)
    await g.load(join(x0 + bytes(84), x1 + bytes(84)))
    for steps in (1, 40):
        await g.cfg(D=0x1F, mode=DUAL | CHAIN, rounds=MINI, count=steps)
        n = await g.run()
        for _ in range(steps):
            x0 = minishake128(x0 + bytes(16) + s0 + bytes(a0), 0x1F, 16)
            x1 = minishake128(x1 + bytes(16) + s1 + bytes(a1), 0x1F, 16)
            a0[15] = (a0[15] + 1) & 0xFF
            a1[15] = (a1[15] + 1) & 0xFF
        g0, g1 = split(await g.read())
        assert (g0[:16], g1[:16]) == (x0, x1), f"dual chain {steps}: mismatch"
        assert n == 2 + 12 * steps, n
        res[f"dual_chain_{steps}"] = n
    log(f"4 dual CHAIN, 2 MiniSHAKE chains     OK  (1 step 14, 40 steps {n} cycles: 2 digests per 12)")

    # 5. Dual MERGE: two Merkle nodes at once, 32-byte outputs, pin noise while BUSY ignored.
    l0, r0, l1, r1 = rnd(r, 16), rnd(r, 16), rnd(r, 16), rnd(r, 16)
    await g.load(join(l0 + r0 + bytes(68), l1 + r1 + bytes(68)))
    await g.cfg(D=0x02, mode=DUAL | CHAIN | MERGE, rounds=MINI, count=1)
    n = await g.run(noise=True)
    g0, g1 = split(await g.read())
    e0 = minishake128(l0 + r0 + s0 + bytes(a0), 0x02, 32)
    e1 = minishake128(l1 + r1 + s1 + bytes(a1), 0x02, 32)
    assert (g0[:32], g1[:32]) == (e0, e1), "dual merge mismatch"
    assert p800(mini_block(l0, r0, s0, bytes(a0), 0x02))[:32] == e0
    log(f"5 dual MERGE, 2 nodes, noise ignored OK  ({n} cycles)")

    # 6. Single CHAIN with SHAKE256 rounds: checked step by step against hashlib.
    x = rnd(r, 32)
    a0, a1 = bytearray(a0), bytearray(a1)
    await g.load(x + bytes(168))
    await g.cfg(D=0x1F, mode=CHAIN, rounds=SHAKE, count=3)
    n = await g.run()
    for _ in range(3):
        x = hashlib.shake_256(single_message(x, bytes(32), s0, s1, bytes(a0), bytes(a1))).digest(32)
        a0[15] = (a0[15] + 1) & 0xFF
        a1[15] = (a1[15] + 1) & 0xFF
    got = await g.read()
    assert got[:32] == x, "single SHAKE256 chain mismatch"
    assert n == 2 + 24 * 3, n
    log(f"6 single CHAIN, SHAKE256 (hashlib)   OK  ({n} cycles)")

    # 7. Single CHAIN with TurboSHAKE256 rounds, 100 steps.
    await g.cfg(D=0x1F, mode=CHAIN, rounds=TURBO, count=100)
    n = await g.run()
    for _ in range(100):
        blk = single_block(single_message(x, bytes(32), s0, s1, bytes(a0), bytes(a1)), 0x1F)
        x = keccak_p1600(blk, *TURBO)[:32]
        a0[15] = (a0[15] + 1) & 0xFF
        a1[15] = (a1[15] + 1) & 0xFF
    got = await g.read()
    assert got[:32] == x, "single TurboSHAKE256 chain mismatch"
    assert n == 2 + 12 * 100, n
    res["single_turbo_chain_100"] = n
    log(f"7 single CHAIN, TurboSHAKE256 x100   OK  ({n} cycles)")

    # 8. Morph back to dual on the same register right after: the mode is per job.
    c0, c1 = rnd(r, 100), rnd(r, 100)
    await g.load(join(c0, c1))
    await g.cfg(mode=DUAL, rounds=MINI, count=1)
    await g.run()
    assert split(await g.read()) == (p800(c0), p800(c1)), "re-split mismatch"
    log("8 morph single -> dual again        OK")

    # 9. Generic sponge, multi-block: SHAKE128 of a 300-byte message (rate 168), checked by hashlib.
    async def sponge(msg, rate, D, outlen):
        blocks = bytearray(msg) + bytes([D])
        while len(blocks) % rate:
            blocks.append(0)
        blocks[-1] ^= 0x80
        await g.load(bytes(200))
        for i in range(0, len(blocks), rate):
            await g.ring(bytes(blocks[i:i + rate]) + bytes(200 - rate))
            await g.cfg(D=D, mode=0, rounds=SHAKE, count=1)
            await g.run()
        out = b""
        while len(out) < outlen:
            st = await g.read()
            out += st[:rate]
            if len(out) < outlen:
                await g.run()
        return out[:outlen]

    msg = rnd(r, 300)
    got = await sponge(msg, 168, 0x1F, 200)
    assert got == hashlib.shake_128(msg).digest(200), "SHAKE128 multi-block mismatch"
    log("9 SHAKE128, 300-byte msg, 200-B out OK  (3 absorbs + 2 squeezes, hashlib)")

    # 10. SHA3-256 of a 200-byte message (rate 136, D = 0x06), checked by hashlib.
    msg = rnd(r, 200)
    got = await sponge(msg, 136, 0x06, 32)
    assert got == hashlib.sha3_256(msg).digest(), "SHA3-256 mismatch"
    log("10 SHA3-256, 200-byte message      OK  (hashlib)")

    res["total_cycles"] = g.cycles
    return res
