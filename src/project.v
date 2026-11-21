/*
 * GEB - a MiniSHAKE128 hash core (sponge over Keccak-p[800], 12 rounds) for Tiny Tapeout.
 *
 * One round per clock cycle: a permutation is 12 cycles. Two fast paths share the datapath:
 *   CHAIN: x <- H(x | 0^16 | seed | address), repeated n times with no idle cycle between steps.
 *   MERGE: parent <- H(left | right | seed | address).
 * The 16-byte digest lands in state lanes 0-3, where the next chain step reads x, so chaining
 * needs no data movement. The last block word (bytes 64-67: domain byte and padding) is a
 * register, so padding stays under software control.
 *
 * Storage is flip-flops only: no memories, no latches, no clock gating.
 *
 * Copyright (c) 2026 Mohamed El-Hadedy, Reconfigurable Space Computing Lab, Cal Poly Pomona
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

// -----------------------------------------------------------------------------------------
// Datapath: 800-bit state, 16-byte seed and 16-byte address hold registers, one round.
//   State bytes  0-15  (lanes 0-3)  : x / left / digest      byte-shift load, in-place feedback
//   State bytes 16-31  (lanes 4-7)  : right / second half    byte-shift load, zeroed in CHAIN
//   State bytes 32-47  (lanes 8-11) : seed                   reloaded from hs on every (re)start
//   State bytes 48-63  (lanes 12-15): address                reloaded from ha on every (re)start
//   State bytes 64-67  (lane 16)    : tail (D byte, padding) reloaded from the tail register
//   State bytes 68-99  (lanes 17-24): capacity               zeroed on every (re)start
// -----------------------------------------------------------------------------------------
module geb_core (
    input  wire        clk,
    input  wire [7:0]  din,     // registered input byte
    input  wire        run,     // a round executes this cycle
    input  wire        rs,      // (re)start: reload template and zero capacity on this edge
    input  wire        z47,     // CHAIN mode: lanes 4-7 are zeroed on (re)start
    input  wire        shx,     // shift a byte into lanes 0-3
    input  wire        shr,     // shift a byte into lanes 4-7
    input  wire        shs,     // shift a byte into the seed register
    input  wire        sha,     // shift a byte into the address register
    input  wire        rd,      // read: lanes 0-3 rotate as a 16-byte ring
    input  wire        rd32,    // wide read: lanes 0-7 rotate as a 32-byte ring
    input  wire        inc,     // increment the step byte (address byte 15)
    input  wire [31:0] tail,    // block bytes 64-67
    input  wire [31:0] rc,      // round constant
    output wire [7:0]  dout     // state byte 0
);

  reg  [799:0] st;
  reg  [127:0] hs;
  reg  [127:0] ha;
  wire [799:0] rnd;

  geb_round u_round (
      .s (st),
      .rc(rc),
      .o (rnd)
  );

  wire tk   = run & ~rs;            // lanes 8-24 take the round output
  wire tk47 = run & ~(rs & z47);    // lanes 4-7 take the round output

  wire [7:0] xin = rd32 ? st[135:128] : (rd ? st[7:0] : din);
  wire [7:0] rin = rd32 ? st[7:0] : din;

  always @(posedge clk) begin
    if (shs) hs <= {din, hs[127:8]};

    if (sha) ha <= {din, ha[127:8]};
    else if (inc) ha[127:120] <= ha[127:120] + 8'd1;

    // Lanes 0-3: the round output on every round, including the restart edge, so the
    // digest of one chain step is the x of the next without any multiplexing.
    if (run | shx) st[127:0] <= run ? rnd[127:0] : {xin, st[127:8]};

    if (run | shr | (rs & z47))
      st[255:128] <= tk47 ? rnd[255:128] : (rs ? 128'h0 : {rin, st[255:136]});

    if (run | rs) st[543:256] <= tk ? rnd[543:256] : {tail, ha, hs};

    if (run | rs) st[799:544] <= tk ? rnd[799:544] : 256'h0;
  end

  assign dout = st[7:0];

endmodule

// -----------------------------------------------------------------------------------------
// Top level: pin protocol and control.
//
//   ui_in[7:0]   DIN    data byte in
//   uo_out[7:0]  DOUT   state byte 0 (forced to 0 while BUSY)
//   uio_in[2:0]  CMD    0 NOP, 1 WR_X, 2 WR_R, 3 WR_S, 4 WR_A, 5 WR_CFG, 6 RD, 7 START
//   uio_in[3]    WIDE   with RD: rotate 32 bytes (lanes 0-7) instead of 16
//   uio_out[6]   DONE
//   uio_out[7]   BUSY
//
// Every pin is registered once. One byte moves per clock while a write or read command is
// held. Commands are ignored while BUSY, so a run needs no pin activity.
//
// WR_CFG shifts 7 bytes: T0 (block byte 64, the domain byte D), T1, T2, T3 (block byte 67,
// normally 0x80), MODE (bit 0 MERGE, bit 1 CONT), COUNT low, COUNT high.
// Reset values: T = 1F 00 00 80, MODE = 0 (CHAIN), COUNT = 1.
// -----------------------------------------------------------------------------------------
module tt_um_mealycpp_geb (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

  localparam [2:0] CMD_WR_X   = 3'd1;
  localparam [2:0] CMD_WR_R   = 3'd2;
  localparam [2:0] CMD_WR_S   = 3'd3;
  localparam [2:0] CMD_WR_A   = 3'd4;
  localparam [2:0] CMD_WR_CFG = 3'd5;
  localparam [2:0] CMD_RD     = 3'd6;
  localparam [2:0] CMD_START  = 3'd7;

  // Pin registers
  reg [2:0] cmd_r;
  reg       wide_r;
  reg [7:0] din_r;

  // Control
  reg        busy;
  reg        done;
  reg        fin;        // the running step is the last one
  reg [3:0]  ri;         // round index 0..11
  reg [15:0] cnt;        // steps left, including the running one
  reg [55:0] cfg;        // {COUNT[15:0], MODE[7:0], T3, T2, T1, T0}

  wire [31:0] cfg_tail  = cfg[31:0];
  wire        cfg_merge = cfg[32];
  wire        cfg_cont  = cfg[33];
  wire [15:0] cfg_count = cfg[55:40];

  wire idle    = ~busy;
  wire c_start = idle & (cmd_r == CMD_START);
  wire c_rd    = idle & (cmd_r == CMD_RD);
  wire c_cfg   = idle & (cmd_r == CMD_WR_CFG);
  wire last    = busy & (ri == 4'd11);
  wire rs      = (c_start & ~cfg_cont) | (last & ~fin);

  // Round constants for rounds 10..21 of Keccak-f[800], as plain equations. Only bit
  // positions 0, 1, 3, 7, 15 and 31 are ever set.
  wire rc_b0  = (ri == 4'd0) | (ri == 4'd2) | (ri == 4'd3) | (ri == 4'd4) | (ri == 4'd5) | (ri == 4'd10);
  wire rc_b1  = (ri == 4'd1) | (ri == 4'd2) | (ri == 4'd3) | (ri == 4'd5) | (ri == 4'd6) | (ri == 4'd8) | (ri == 4'd9);
  wire rc_b3  = (ri == 4'd0) | (ri == 4'd1) | (ri == 4'd2) | (ri == 4'd3) | (ri == 4'd4) | (ri == 4'd8) | (ri == 4'd9);
  wire rc_b7  = (ri == 4'd2) | (ri == 4'd3) | (ri == 4'd4) | (ri == 4'd7) | (ri == 4'd10) | (ri == 4'd11);
  wire rc_b15 = (ri == 4'd0) | (ri == 4'd2) | (ri == 4'd4) | (ri == 4'd5) | (ri == 4'd6) | (ri == 4'd8) | (ri == 4'd10) | (ri == 4'd11);
  wire rc_b31 = (ri == 4'd0) | (ri == 4'd1) | (ri == 4'd2) | (ri == 4'd9) | (ri == 4'd10);

  wire [31:0] rc = {rc_b31, 15'b0, rc_b15, 7'b0, rc_b7, 3'b0, rc_b3, 1'b0, rc_b1, rc_b0};

  always @(posedge clk) begin
    if (!rst_n) begin
      cmd_r  <= 3'd0;
      wide_r <= 1'b0;
      din_r  <= 8'h00;
      busy   <= 1'b0;
      done   <= 1'b0;
      fin    <= 1'b0;
      ri     <= 4'd0;
      cnt    <= 16'd1;
      cfg    <= {16'd1, 8'h00, 32'h8000001F};
    end else begin
      cmd_r  <= uio_in[2:0];
      wide_r <= uio_in[3];
      din_r  <= ui_in;

      fin <= (cnt == 16'd1);

      if (c_cfg) cfg <= {din_r, cfg[55:8]};

      if (busy) ri <= last ? 4'd0 : ri + 4'd1;

      if (c_start) cnt <= cfg_count;
      else if (last & ~fin) cnt <= cnt - 16'd1;

      if (c_start) begin
        busy <= 1'b1;
        done <= 1'b0;
      end else if (last & fin) begin
        busy <= 1'b0;
        done <= 1'b1;
      end
    end
  end

  wire [7:0] dout;

  geb_core u_core (
      .clk (clk),
      .din (din_r),
      .run (busy),
      .rs  (rs),
      .z47 (~cfg_merge),
      .shx ((idle & (cmd_r == CMD_WR_X)) | c_rd),
      .shr ((idle & (cmd_r == CMD_WR_R)) | (c_rd & wide_r)),
      .shs (idle & (cmd_r == CMD_WR_S)),
      .sha (idle & (cmd_r == CMD_WR_A)),
      .rd  (c_rd),
      .rd32(c_rd & wide_r),
      .inc (rs & ~cfg_merge),
      .tail(cfg_tail),
      .rc  (rc),
      .dout(dout)
  );

  // Round intermediates never reach the pins: DOUT is forced low while BUSY.
  assign uo_out  = dout & {8{idle}};
  assign uio_out = {busy, done, 6'b000000};
  assign uio_oe  = 8'hC0;

  // List all unused inputs to prevent warnings
  wire _unused = &{ena, uio_in[7:4], cfg[39:34], 1'b0};

endmodule
