# SPDX-License-Identifier: Apache-2.0
"""Pin-level driver and self-checking scenarios for the GEB MiniSHAKE128 core.

The driver only needs one awaitable: tick(ui, uio) -> (uo, uio_out). It applies the inputs
before a rising clock edge and returns the outputs after that edge. test.py supplies a cocotb
implementation; tools/cxxrtl/run.py supplies one that needs no Verilog simulator.
"""
from minishake_ref import keccak_p800_12, lanes_from_bytes, bytes_from_lanes, minishake128

NOP, WR_X, WR_R, WR_S, WR_A, WR_CFG, RD, START = range(8)
WIDE = 0x08
DONE, BUSY = 0x40, 0x80
MODE_CHAIN, MODE_MERGE, MODE_CONT = 0x00, 0x01, 0x02
TAIL_DEFAULT = bytes([0x1F, 0x00, 0x00, 0x80])


def permute(state100: bytes) -> bytes:
    return bytes_from_lanes(keccak_p800_12(lanes_from_bytes(state100)))


def block_state(first64: bytes, tail: bytes) -> bytes:
    """State after one permutation of the block (64 field bytes | 4 tail bytes | zero capacity)."""
    assert len(first64) == 64 and len(tail) == 4
    return permute(first64 + tail + bytes(32))


class Geb:
    def __init__(self, tick, log=print):
        self.tick, self.log, self.cycles = tick, log, 0

    async def t(self, ui=0, uio=NOP):
        self.cycles += 1
        return await self.tick(ui, uio)

    async def write(self, cmd, data: bytes):
        for b in data:
            await self.t(b, cmd)

    async def cfg(self, tail=TAIL_DEFAULT, mode=MODE_CHAIN, count=1):
        await self.write(WR_CFG, bytes(tail) + bytes([mode, count & 0xFF, (count >> 8) & 0xFF]))

    async def run(self, limit=200000):
        """Pulse START for one cycle and wait for DONE. Returns the cycles after the START cycle
        until DONE is visible on the pins: 1 + 12 * COUNT."""
        await self.t(0, START)
        n, seen_busy = 0, False
        while True:
            uo, uio = await self.t(0, NOP)
            n += 1
            if uio & BUSY:
                seen_busy = True
                assert uo == 0, "DOUT must be 0 while BUSY"
                assert not (uio & DONE), "DONE must be low while BUSY"
            elif seen_busy and (uio & DONE):
                return n
            assert n < limit, "timeout waiting for DONE"

    async def run_with_noise(self, limit=200000):
        """Like run(), but drives write commands on the pins while BUSY; they must be ignored.
        The noise stops two cycles before the known end so nothing is pending at DONE."""
        await self.t(0, START)
        n, seen_busy, quiet = 0, False, False
        while True:
            noisy = seen_busy and not quiet
            uo, uio = await self.t(0x5A if noisy else 0, WR_S if noisy else NOP)
            n += 1
            if uio & BUSY:
                seen_busy = True
                if n >= 9:
                    quiet = True
            elif seen_busy and (uio & DONE):
                return n
            assert n < limit, "timeout waiting for DONE"

    async def read(self, n=16):
        assert n in (16, 32)
        cmd = RD | (WIDE if n == 32 else 0)
        out = []
        for _ in range(n):
            uo, _ = await self.t(0, cmd)
            out.append(uo)
        await self.t(0, NOP)          # the last rotation step completes here; the ring is restored
        return bytes(out)


async def run_all(tick, log=print):
    g = Geb(tick, log)
    seed = bytes(range(0x10, 0x20))
    addr = bytearray(range(0xA0, 0xB0))            # byte 15 is the auto-incremented step byte
    x = bytes(range(0x30, 0x40))
    results = {}

    # 1. One chain step with reset defaults (D = 1F, COUNT = 1, CHAIN).
    await g.write(WR_S, seed)
    await g.write(WR_A, addr)
    await g.write(WR_X, x)
    n = await g.run()
    exp = minishake128(x + bytes(16) + seed + bytes(addr), 0x1F, 16)
    got = await g.read(16)
    assert got == exp, f"single step: got {got.hex()} expected {exp.hex()}"
    assert n == 1 + 12, f"single step took {n} cycles, expected 13"
    addr[15] = (addr[15] + 1) & 0xFF
    results["start_to_done_1_step"] = n
    log(f"1 single chain step          OK  ({n} cycles from START to DONE)")

    # 2. Three more steps, continuing in place from the digest, with another domain byte.
    await g.cfg(tail=bytes([0x01, 0, 0, 0x80]), count=3)
    n = await g.run()
    cur = exp
    for _ in range(3):
        cur = minishake128(cur + bytes(16) + seed + bytes(addr), 0x01, 16)
        addr[15] = (addr[15] + 1) & 0xFF
    got = await g.read(16)
    assert got == cur, f"3-step chain: got {got.hex()} expected {cur.hex()}"
    assert n == 1 + 36, f"3-step chain took {n} cycles, expected 37"
    results["start_to_done_3_steps"] = n
    log(f"2 three-step chain, in place OK  ({n} cycles, zero idle cycles between steps)")

    # 3. MERGE: 32-byte output of H(left | right | seed | address), address unchanged.
    left, right = bytes(range(0x40, 0x50)), bytes(range(0x50, 0x60))
    await g.write(WR_X, left)
    await g.write(WR_R, right)
    await g.cfg(tail=bytes([0x02, 0, 0, 0x80]), mode=MODE_MERGE, count=1)
    n = await g.run_with_noise()
    exp = minishake128(left + right + seed + bytes(addr), 0x02, 32)
    got = await g.read(32)
    assert got == exp, f"merge: got {got.hex()} expected {exp.hex()}"
    assert n == 13
    log("3 merge, 32-byte digest      OK  (pin noise while BUSY ignored)")

    # 4. Generic short message (20 bytes): software places D inside the fields, tail = 00 00 00 80.
    msg = b"GEB shakes the earth"
    blk = bytearray(64); blk[:20] = msg; blk[20] = 0x1F
    await g.write(WR_X, blk[0:16]); await g.write(WR_R, blk[16:32])
    await g.write(WR_S, blk[32:48]); await g.write(WR_A, blk[48:64])
    await g.cfg(tail=bytes([0, 0, 0, 0x80]), mode=MODE_MERGE, count=1)
    await g.run()
    exp = minishake128(msg, 0x1F, 32)
    got = await g.read(32)
    assert got == exp, f"20-byte hash: got {got.hex()} expected {exp.hex()}"
    log("4 generic 20-byte message    OK")

    # 5. Longest single-block message (67 bytes): D shares byte 67 with the pad bit.
    msg = bytes((i * 7 + 3) & 0xFF for i in range(67))
    await g.write(WR_X, msg[0:16]); await g.write(WR_R, msg[16:32])
    await g.write(WR_S, msg[32:48]); await g.write(WR_A, msg[48:64])
    await g.cfg(tail=bytes([msg[64], msg[65], msg[66], 0x1F ^ 0x80]), mode=MODE_MERGE, count=1)
    await g.run()
    stream = minishake128(msg, 0x1F, 68 + 32)
    got = await g.read(32)
    assert got == stream[:32], f"67-byte hash: got {got.hex()} expected {stream[:32].hex()}"
    log("5 generic 67-byte message    OK")

    # 6. CONT: permute again without reloading; gives the next squeeze block of the same XOF stream.
    await g.cfg(tail=bytes([0, 0, 0, 0x80]), mode=MODE_MERGE | MODE_CONT, count=1)
    await g.run()
    got = await g.read(32)
    assert got == stream[68:100], f"second squeeze block: got {got.hex()} expected {stream[68:100].hex()}"
    log("6 second squeeze block       OK")

    # 7. Long chain: 300 steps (16-bit count, step byte wraps past FF).
    seed2, x2 = bytes(range(0x60, 0x70)), bytes(range(0x70, 0x80))
    addr2 = bytearray(bytes(15) + bytes([0xF0]))
    await g.write(WR_S, seed2); await g.write(WR_A, addr2); await g.write(WR_X, x2)
    await g.cfg(tail=TAIL_DEFAULT, mode=MODE_CHAIN, count=300)
    n = await g.run()
    cur = x2
    for _ in range(300):
        cur = minishake128(cur + bytes(16) + seed2 + bytes(addr2), 0x1F, 16)
        addr2[15] = (addr2[15] + 1) & 0xFF
    got = await g.read(16)
    assert got == cur, f"300-step chain: got {got.hex()} expected {cur.hex()}"
    assert n == 1 + 12 * 300
    results["start_to_done_300_steps"] = n
    log(f"7 300-step chain             OK  ({n} cycles)")

    results["total_cycles"] = g.cycles
    return results
