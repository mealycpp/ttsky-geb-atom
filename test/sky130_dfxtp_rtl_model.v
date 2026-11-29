// RTL-simulation stand-ins for the sky130 library cells the RTL instantiates
// (synthesis maps them to the real cells; gate-level sim uses the PDK models).
`ifndef SKY130_DFXTP_RTL_MODEL
`define SKY130_DFXTP_RTL_MODEL
module sky130_fd_sc_hd__dfxtp_1 (input wire CLK, input wire D, output reg Q);
  always @(posedge CLK) Q <= D;
endmodule
`endif
`ifndef SKY130_AND2B_RTL_MODEL
`define SKY130_AND2B_RTL_MODEL
module sky130_fd_sc_hd__and2b_1 (input wire A_N, input wire B, output wire X);
  assign X = ~A_N & B;
endmodule
`endif
