// Cycle-accurate harness for the yosys CXXRTL model of tt_um_mealycpp_geb.
// stdin: one line per clock cycle "ui uio rst_n"; stdout: "uo uio_out uio_oe" after the rising edge.
#include "geb.cc"
#include <cstdio>
int main() {
  cxxrtl_design::p_tt__um__mealycpp__geb top;
  unsigned ui, uio, rstn;
  top.p_ena.set<bool>(true);
  while (scanf("%u %u %u", &ui, &uio, &rstn) == 3) {
    top.p_ui__in.set<unsigned>(ui);
    top.p_uio__in.set<unsigned>(uio);
    top.p_rst__n.set<bool>(rstn);
    top.p_clk.set<bool>(false); top.step();
    top.p_clk.set<bool>(true);  top.step();
    top.step();
    printf("%u %u %u\n", top.p_uo__out.get<unsigned>(), top.p_uio__out.get<unsigned>(), top.p_uio__oe.get<unsigned>());
    fflush(stdout);
  }
  return 0;
}
