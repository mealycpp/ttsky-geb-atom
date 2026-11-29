![](../../workflows/gds/badge.svg) ![](../../workflows/docs/badge.svg) ![](../../workflows/test/badge.svg)

<p align="center"><img src="assets/rscl_seal.png" width="220" alt="Reconfigurable Space Computing Lab seal"></p>

# GEB-ATOM: a run-time splittable Keccak core for Tiny Tapeout

GEB-ATOM is a slice-serial Keccak engine with an on-chip microsequencer. One 1600-bit state
register runs either one Keccak-p[1600] state or, split per job, two independent Keccak-p[800]
states. The same silicon computes SHA-3, SHAKE, TurboSHAKE and MiniSHAKE, and runs hash chains,
Merkle merges and authentication-path climbs without host traffic between the steps. It is
named after Geb, the Egyptian earth god whose laughter was said to shake the ground.

Designed by Prof. Mohamed El-Hadedy, Director of the Reconfigurable Space Computing Lab (RSCL),
Cal Poly Pomona.

- [Datasheet: how it works, pins, protocol, performance and verification](docs/info.md)

## At a glance

| | |
|---|---|
| Permutations | Keccak-f[1600], Keccak-p[1600, 12], two Keccak-p[800, 12]; round range set per job |
| Functions | SHA3-224/256/384/512, SHAKE128/256, TurboSHAKE128/256, MiniSHAKE128; SP 800-185, KangarooTwelve and SLH-DSA through the sponge |
| Jobs | HASH (sponge of any length), CHAIN, MERGE, PATH, each optionally on two split states |
| Host interface | TOGGLE/ACK handshake, asynchronous to the project clock; 8-byte DATA FIFO |
| Storage | flip-flops only; no memories, no latches, no clock gating |
| Implementation | SKY130, 5x4 tiles, 78,924 cells, 50 MHz with positive setup and hold slack at all nine corners |

## Repository layout

| Path | Content |
|---|---|
| `src/project.v` | top level `tt_um_mealycpp_geb`: host handshake, DATA FIFO, microsequencer |
| `src/engine.v` | the slice-serial splittable Keccak engine (`geb_engine`) |
| `test/test.py` | cocotb host and the 45 self-checking cases (`cd test && make`) |
| `test/refs/` | reference models: RFC 9861 TurboSHAKE and MiniSHAKE |
| `test/test_eng.py` | engine-level permutation test against the references (`make -f Makefile.eng`) |
| `test/sky130_dfxtp_rtl_model.v` | behavioral models of the two SKY130 cells instantiated in the RTL |

## Verification

Every function is checked against independent references: hashlib (FIPS 202), RFC 9861 and the
MiniSHAKE reference (ePrint 2026/2363). The 45 cocotb cases pass on the RTL and on the routed
gate-level netlist, and yosys proves the netlist equivalent to the RTL. NIST ACVP vectors for
SHA-3, SHAKE, SP 800-185, TurboSHAKE, KangarooTwelve and SLH-DSA (FIPS 205) match on the RTL; the
datasheet lists the counts.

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
