# SPDX-FileCopyrightText: © 2026 Mohamed El-Hadedy, Reconfigurable Space Computing Lab, Cal Poly Pomona
# SPDX-License-Identifier: Apache-2.0
"""cocotb test for GEB. All scenarios and checks live in geb_driver.py; this file only binds the
driver to the simulator. Inputs change and outputs are sampled on the falling clock edge, so each
tick spans exactly one rising edge."""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

import geb_driver


def read(sig):
    v = sig.value
    return int(v) if v.is_resolvable else -1   # -1: undefined (state not loaded yet); never compared


@cocotb.test()
async def test_project(dut):
    dut._log.info("Start")
    clock = Clock(dut.clk, 20, unit="ns")       # 50 MHz
    cocotb.start_soon(clock.start())

    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1

    async def tick(ui, uio):
        dut.ui_in.value = ui
        dut.uio_in.value = uio
        await FallingEdge(dut.clk)
        assert read(dut.uio_oe) == 0xC0
        return read(dut.uo_out), read(dut.uio_out)

    results = await geb_driver.run_all(tick, dut._log.info)
    dut._log.info(f"All scenarios passed: {results}")
