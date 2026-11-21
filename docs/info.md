<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

GEB is a hardware core for MiniSHAKE128, the extendable-output function that the Keccak team
defined over the Keccak-p[800] permutation with 12 rounds (IACR ePrint 2026/2363). The state is
25 lanes of 32 bits. The rate is 68 bytes and the capacity is 256 bits, so any message of up to
67 bytes is hashed with a single permutation.

The core executes one round per clock cycle, so a permutation takes 12 cycles. Besides plain
single-block hashing it has two fast paths for short-message workloads such as hash-based
signatures, hash chains and Merkle trees:

- **CHAIN** computes `x <- H(x | 0^16 | seed | address)` repeatedly. The 16-byte digest lands in
  the state bytes where the next step reads `x`, so `n` steps take exactly `12 n` cycles with no
  idle cycle in between. Address byte 15 is a step counter that the core increments once per step.
- **MERGE** computes `H(left | right | seed | address)` for one tree node.

The 64 message bytes of a block are four 16-byte fields. The last four bytes of the block
(the domain byte and the padding) come from a register, so padding and domain separation stay
under software control.

| Block bytes | Field | Loaded by |
|---|---|---|
| 0-15 | `x` / left / digest | `WR_X` |
| 16-31 | right (zeroed by the core in CHAIN mode) | `WR_R` |
| 32-47 | seed | `WR_S` |
| 48-63 | address (byte 63 is the step counter) | `WR_A` |
| 64-67 | tail: domain byte D, 0, 0, 0x80 by default | `WR_CFG` |

All storage is flip-flops: an 800-bit state register, two 16-byte hold registers and about 90
control and configuration bits. There are no memories, no latches and no clock gating. The round
constants are plain logic equations.

### Pins

| Pin | Direction | Function |
|---|---|---|
| `ui_in[7:0]` | in | `DIN`, data byte |
| `uo_out[7:0]` | out | `DOUT`, state byte 0; forced to 0 while `BUSY` |
| `uio[2:0]` | in | `CMD` |
| `uio[3]` | in | `WIDE`: with `RD`, read 32 bytes instead of 16 |
| `uio[6]` | out | `DONE` |
| `uio[7]` | out | `BUSY` |

| `CMD` | Name | Effect, once per clock cycle while held |
|---|---|---|
| 0 | `NOP` | nothing |
| 1 | `WR_X` | shift `DIN` into block bytes 0-15 |
| 2 | `WR_R` | shift `DIN` into block bytes 16-31 |
| 3 | `WR_S` | shift `DIN` into the seed register |
| 4 | `WR_A` | shift `DIN` into the address register |
| 5 | `WR_CFG` | shift `DIN` into the 7-byte configuration register |
| 6 | `RD` | rotate the digest by one byte; `DOUT` shows the next byte |
| 7 | `START` | start a run (hold for one cycle) |

Every pin is registered once. A field is complete after 16 cycles of its write command, first
byte first. Commands are ignored while `BUSY`, so a run needs no pin activity.

`WR_CFG` takes 7 bytes in this order: `T0` (block byte 64, the domain byte D), `T1`, `T2`,
`T3` (block byte 67, normally 0x80), `MODE`, `COUNT` low, `COUNT` high. `MODE` bit 0 selects
MERGE, and bit 1 (`CONT`) starts a run without reloading the block, which permutes the current
state again and yields the next squeeze block. After reset the configuration is D = 0x1F,
CHAIN mode, `COUNT` = 1. `COUNT` = 0 means 65,536 steps.

### Timing

`DONE` rises `1 + 12 * COUNT` cycles after the cycle in which `START` was applied. `DOUT` then
shows digest byte 0. Each further `RD` cycle presents the next byte; after 16 `RD` cycles (32
with `WIDE`) and one more clock the digest is back in place, so a following CHAIN run continues
from it.

## How to test

Reset the design, then run one chain step with the reset configuration:

1. Hold `CMD` = `WR_S` for 16 cycles while presenting the 16 seed bytes on `DIN`.
2. Hold `CMD` = `WR_A` for 16 cycles with the 16 address bytes.
3. Hold `CMD` = `WR_X` for 16 cycles with the 16 bytes of `x`.
4. Apply `CMD` = `START` for one cycle, then `NOP`. `BUSY` goes high, and `DONE` rises 13 cycles
   after the `START` cycle.
5. Read `DOUT` for byte 0, then hold `CMD` = `RD` for 16 cycles to read the 16 digest bytes.

The result equals `MiniSHAKE128(x | 0^16 | seed | address, D = 0x1F)` truncated to 16 bytes.

To hash an arbitrary message of up to 67 bytes, select MERGE mode, write the message into the
four fields, put the domain byte right after the last message byte, and set the tail so that
block byte 67 has bit 7 set (0x80, or D xor 0x80 for a 67-byte message).

`test/geb_driver.py` contains these sequences and seven self-checking scenarios against a Python
reference model (`test/minishake_ref.py`): a single step, a three-step in-place chain, a merge
with a 32-byte digest, a 20-byte and a 67-byte generic message, a second squeeze block, and a
300-step chain. `cd test && make` runs them with cocotb and Icarus Verilog.

### Limits

- Single-block messages only: there is no multi-block absorb. `CONT` exposes the first 32 bytes
  of each further squeeze block.
- A 16-byte digest gives 64-bit collision resistance. It suits seeded, addressed chains and
  honestly built trees; use the 32-byte read for plain hashing and commitments.
- No protection against side-channel or fault attacks. Use keyed modes only where physical access
  is excluded.
- The reference model is validated against an independent software implementation of MiniSHAKE,
  not yet against official test vectors.

## External hardware

None. Any controller that can drive 12 pins and read 10 pins in step with the clock works, for
example the RP2040 on the Tiny Tapeout demo board.

## Acknowledgments

This work is supported by the Air Force Research Laboratory (agreement FA8650-24-2-2403), the
U.S. DoD (award W911NF-24-1-0265), the U.S. Navy NEEC (grant N00174-23-1-0002) and the Office
of Naval Research Summer Faculty Research Program.
