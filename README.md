![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg) ![](../../workflows/fpga/badge.svg)

<p align="center"><img src="assets/rscl_seal.png" width="220" alt="Reconfigurable Space Computing Lab seal"></p>

# GEB: a MiniSHAKE128 hash core for Tiny Tapeout

GEB is a flip-flop-only hardware core for MiniSHAKE128, the extendable-output function built on
the Keccak-p[800] permutation with 12 rounds (IACR ePrint 2026/2363). It is named after the
Egyptian earth god whose laughter was said to shake the ground.

Reconfigurable Space Computing Lab (RSCL), Cal Poly Pomona. Prof. Mohamed El-Hadedy, Director.

- [Datasheet: how it works, pins, protocol and timing](docs/info.md)

## At a glance

| | |
|---|---|
| Function | MiniSHAKE128, single-block messages up to 67 bytes |
| Fast paths | CHAIN (zero idle cycles between steps) and MERGE |
| Latency | 12 cycles per permutation; `1 + 12 n` cycles for an `n`-step chain |
| Storage | 1,147 flip-flops; no memories, no latches, no clock gating |
| Logic depth | 3 LUT6 levels register to register (yosys flowmap) |
| Area estimate | about 70,000 um^2 of SKY130 cells before layout, about 6.5 tiles at 60% utilization |
| Tiles requested | 4x2 |
| Target clock | 50 MHz |

The area and depth figures come from synthesis estimates; the GitHub `gds` action produces the
real numbers.

## Repository layout

| Path | Content |
|---|---|
| `src/project.v` | top level `tt_um_mealycpp_geb` (pin protocol, control) and the datapath `geb_core` |
| `src/geb_round.v` | one combinational Keccak-p[800] round (generated) |
| `test/minishake_ref.py` | Python reference model of MiniSHAKE |
| `test/geb_driver.py` | pin-level driver and seven self-checking scenarios |
| `test/test.py` | cocotb binding (`cd test && make`) |
| `tools/gen_rtl.py` | regenerates `geb_round.v` and the round-constant equations from the reference |
| `tools/check_no_memories.sh` | fails if synthesis would infer a memory, ROM, dynamic shift or latch |
| `tools/cxxrtl/run.py` | runs the same scenarios on the RTL with yosys CXXRTL and g++, no Verilog simulator needed |

## Verification status

- `geb_round.v` matches the reference round on random states (yosys `eval`).
- All seven scenarios pass on the RTL through a cycle-accurate CXXRTL model (`tools/cxxrtl/run.py`).
- `tools/check_no_memories.sh` passes.
- Not yet done: the cocotb run under Icarus Verilog, the gate-level run, lint, and place and
  route. The GitHub actions cover these on the first push.
- The reference model agrees with the `turboshake` JavaScript package (version 1.0.4) on 33
  vectors. It has not been checked against test vectors from the specification itself.

## Acknowledgments

<p>
<img src="assets/sponsor_afrl.png" width="200" alt="AFRL, agreement FA8650-24-2-2403">
<img src="assets/sponsor_dod.png" width="200" alt="U.S. DoD, award W911NF-24-1-0265">
<img src="assets/sponsor_neec.png" width="200" alt="U.S. Navy NEEC, grant N00174-23-1-0002">
<img src="assets/sponsor_onr.png" width="200" alt="ONR Summer Faculty Research Program">
</p>

This work is supported by the Air Force Research Laboratory (agreement FA8650-24-2-2403), the
U.S. DoD (award W911NF-24-1-0265), the U.S. Navy NEEC (grant N00174-23-1-0002) and the Office
of Naval Research Summer Faculty Research Program.

## What is Tiny Tapeout?

Tiny Tapeout is an educational project that makes it easier and cheaper to get digital and analog
designs manufactured on a real chip. To learn more, visit https://tinytapeout.com.

## License

Apache-2.0. See [LICENSE](LICENSE).
