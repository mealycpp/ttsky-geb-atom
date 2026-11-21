#!/usr/bin/env python3
"""Runs test/geb_driver.py against the real RTL without a Verilog simulator:
yosys (write_cxxrtl) -> g++ -> a pipe-driven cycle-accurate model. Needs yowasp-yosys (or yosys) and g++."""
import asyncio, glob, os, shutil, subprocess, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "test"))
import geb_driver

def build():
    b = os.path.join(ROOT, "tools", "cxxrtl", "build"); os.makedirs(b, exist_ok=True)
    yosys = shutil.which("yosys") or shutil.which("yowasp-yosys")
    srcs = " ".join(sorted(glob.glob(os.path.join(ROOT, "src", "*.v"))))
    subprocess.run([yosys, "-q", "-p", f"read_verilog {srcs}; hierarchy -top tt_um_mealycpp_geb; proc; flatten; opt; write_cxxrtl {b}/geb.cc"], check=True)
    inc = None
    try:
        import yowasp_yosys
        inc = os.path.join(os.path.dirname(yowasp_yosys.__file__), "share", "include", "backends", "cxxrtl", "runtime")
    except ImportError:
        inc = subprocess.run(["yosys-config", "--datdir"], capture_output=True, text=True).stdout.strip() + "/include/backends/cxxrtl/runtime"
    subprocess.run(["g++", "-std=c++14", "-O1", "-I", inc, "-I", b, os.path.join(ROOT, "tools", "cxxrtl", "harness.cc"), "-o", f"{b}/sim"], check=True)
    return f"{b}/sim"

def main():
    p = subprocess.Popen([build()], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    def raw(ui, uio, rstn=1):
        p.stdin.write(f"{ui} {uio} {rstn}\n"); p.stdin.flush()
        uo, uo2, oe = map(int, p.stdout.readline().split())
        assert oe == 0xC0
        return uo, uo2
    for _ in range(4): raw(0, 0, 0)
    async def tick(ui, uio): return raw(ui, uio)
    res = asyncio.run(geb_driver.run_all(tick))
    print("ALL SCENARIOS PASSED", res)
    p.stdin.close(); p.wait()

if __name__ == "__main__":
    main()
