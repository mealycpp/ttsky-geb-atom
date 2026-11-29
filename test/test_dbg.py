import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, ReadOnly
@cocotb.test()
async def dbg(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    dut.ena.value = 1; dut.ui_in.value = 0; dut.uio_in.value = 0; dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5); dut.rst_n.value = 1; await ClockCycles(dut.clk, 3)
    u = dut.user_project
    dut.ui_in.value = 0xAB; dut.uio_in.value = 1 | (1 << 4)
    for i in range(14):
        await RisingEdge(dut.clk); await ReadOnly()
        dut._log.info(f"c{i} t1={int(u.t1.value)} t2={int(u.t2.value)} tseen={int(u.tseen.value)} pcmd={int(u.pin_cmd_q.value)} fcnt={int(u.fcnt.value)} st={int(u.st.value)} cons={int(u.cons.value)} quiet={int(u.quiet.value)} fresh={int(u.fresh.value)} uo={int(dut.uo_out.value)}")
