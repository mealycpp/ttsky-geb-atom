/*
 * GEB-ATOM with an on-chip microsequencer (Tiny Tapeout top).
 *
 * The host sends parameters once, then only data. The microsequencer drives the verified
 * v3 engine (engine.v, geb_engine) through its original command stream, one command per clock:
 * absorbing, padding, block permutations, CHAIN / MERGE / PATH jobs and squeezing all happen
 * inside the chip. Flip-flops and logic only: no memories, no latches, no clock gating.
 *
 * Host interface (asynchronous handshake, works with the free-running PWM project clock and a
 * host of any speed):
 *   ui_in[7:0]  data byte          uio_in[2:0] command        uio_in[3] SEL (core / direction)
 *   uio_in[4]   TOGGLE: the host flips it to issue the command present on the pins
 *   uio_out[6]  ACK: the TOGGLE level of the last accepted DATA byte or finished command
 *               (host waits for ACK == its TOGGLE after a non-DATA command)
 *   uio_out[7]  BUSY: the microsequencer or the engine is working
 *   uo_out[7:0] after READ: the byte read; after DATA: count of DATA bytes consumed (mod 256)
 * DATA is a burst: bytes go into an 8-byte FIFO with no ACK. The host keeps at most 8 bytes in
 * flight (credit = sent - consumed, read on uo) and holds each byte at least 2 clocks after its
 * TOGGLE flip. Every other command waits until the FIFO is empty.
 * Commands:
 *   1 DATA   absorb one byte (HASH: auto block permutation every RATE bytes; PATH: sibling byte)
 *   2 PARAM  shift one parameter byte: {D, MODE, FIRST, LAST, RATE, N, COUNT lo, COUNT hi}
 *            MODE b0 DUAL, b1 CHAIN, b2 MERGE, b3 HASH (sponge), b4 PATH
 *   3 WR_S   seed byte of core SEL          4 WR_A  address byte of core SEL
 *   5 FINAL  HASH: pad (D, 0x80) and run the last permutation
 *   6 GO     CHAIN / MERGE: run the job on the absorbed input
 *            PATH: start one level (ACK at once), SEL = 1 if the kept node is the right child;
 *            the next 32 DATA bytes are the sibling (image order), then the MERGE runs
 *   7 READ   return the next output byte on uo_out (HASH: auto permutation every RATE bytes)
 * The first DATA after a finished job or a PARAM starts a new input (the state is cleared).
 *
 * Copyright (c) 2026 Mohamed El-Hadedy, Reconfigurable Space Computing Lab, Cal Poly Pomona
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

module tt_um_mealycpp_geb (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);

  // ---- host commands
  localparam [2:0] H_DATA = 3'd1, H_PARAM = 3'd2, H_WR_S = 3'd3, H_WR_A = 3'd4,
                   H_FINAL = 3'd5, H_GO = 3'd6, H_READ = 3'd7;
  // ---- engine (v3) commands
  localparam [2:0] E_NOP = 3'd0, E_RING = 3'd1, E_CLR = 3'd2, E_WR_S = 3'd3, E_WR_A = 3'd4,
                   E_WR_CFG = 3'd5, E_START = 3'd6;

  // ---- states
  localparam [3:0] S_IDLE = 4'd0, S_ROT = 4'd1, S_CFG = 4'd2, S_START = 4'd3, S_WAIT = 4'd4,
                   S_DATA1 = 4'd5, S_PATH = 4'd6, S_READ2 = 4'd7, S_ACK = 4'd8,
                   S_FIN1 = 4'd9, S_FIN2 = 4'd10;

  // ---- handshake: TOGGLE synchronizer
  reg t1, t2, tseen, ack;
  reg       cmd_tog;        // TOGGLE level of the non-DATA command being executed
  reg [2:0] pin_cmd_q;      // pins sampled one clock after t1 saw the flip (data held >= 2 clk)
  reg       pin_sel_q;
  reg [7:0] pin_din_q;
  reg [63:0] fq;            // DATA FIFO, byte 0 = head
  reg [3:0]  fcnt;          // 0..8
  reg [7:0]  cons;          // DATA bytes consumed (mod 256), on uo while not reading
  reg        rd_mode;       // uo shows out_r (1) or cons (0)
  reg        do_pop;        // blocking temporaries of the clocked block (not registers):
  reg        push;          //   the sequencer takes the FIFO head / a DATA flip enters it
  reg [2:0] h_cmd;
  reg       h_sel;
  reg [7:0] h_din;
  wire      tnew = (t2 != tseen);

  // ---- parameters {COUNT hi, COUNT lo, N, RATE, LAST, FIRST, MODE, D}
  reg [63:0] prm;
  wire [7:0]  p_dom   = prm[7:0];
  wire [7:0]  p_mode  = prm[15:8];
  wire [7:0]  p_first = prm[23:16];
  wire [7:0]  p_last  = prm[31:24];
  wire [7:0]  p_rate  = prm[39:32];
  wire [15:0] p_count = prm[63:48];
  wire m_dual = p_mode[0], m_chain = p_mode[1], m_merge = p_mode[2], m_hash = p_mode[3],
       m_path = p_mode[4];

  // ---- engine virtual pins
  reg  [2:0] e_cmd;
  reg        e_sel;
  reg  [7:0] e_din;
  wire [7:0] e_uo, e_uio;
  wire       e_busy = e_uio[7];

  // ---- sequencer
  reg [3:0]  st;
  reg [3:0]  after_rot;     // state after S_ROT
  reg [7:0]  pos;           // ring offset of byte 0 relative to the aligned state (0..199)
  reg [8:0]  steps;         // S_ROT: RING steps left; S_PATH: steps done
  reg        fresh;         // next DATA starts a new input (clear first)
  reg [7:0]  absn;          // HASH: bytes absorbed in the current block
  reg [7:0]  rdn;           // HASH: bytes squeezed from the current block
  reg [2:0]  cfgi;          // S_CFG: byte index
  reg [1:0]  wcnt;          // S_WAIT: settle counter
  reg        plain;         // the job to start is a plain permutation (HASH)
  reg        pend_read;     // S_WAIT then S_READ2 (squeeze continues after a block permutation)
  reg        path_right;    // PATH level: kept node is the right child
  reg [1:0]  quiet;         // cycles since the last RING (dout settles after 2)
  reg [7:0]  out_r;

  // Byte of the CFG for the job: {D, MODE, FIRST, LAST, COUNT lo, COUNT hi}
  // The engine applies the template only with its CHAIN bit set; MERGE and PATH need it too.
  // Tree jobs also carry the pad-bit lane, from RATE: 136 -> 0, 144 -> 1 (SHA3-224), 168 -> 2.
  wire [1:0]  e_pl    = (p_rate == 8'd144) ? 2'd1 : (p_rate == 8'd168) ? 2'd2 : 2'd0;
  wire [7:0] e_mode = plain ? {7'd0, m_dual} :
                      {3'd0, e_pl, m_merge | m_path, m_chain | m_merge | m_path, m_dual};
  wire [15:0] e_count = (plain | m_path) ? 16'd1 : p_count;
  reg [7:0] cfg_byte;
  always @(*) begin
    case (cfgi)
      3'd0: cfg_byte = p_dom;
      3'd1: cfg_byte = e_mode;
      3'd2: cfg_byte = p_first;
      3'd3: cfg_byte = p_last;
      3'd4: cfg_byte = e_count[7:0];
      default: cfg_byte = e_count[15:8];
    endcase
  end

  // PATH: steps at which the sibling bytes enter at ring position 0.
  //   node left : 200 steps, sibling into aligned bytes 32..63  -> steps 32..63
  //   node right: 368 steps (net shift +32), sibling ends at 0..31 -> steps 168..199
  wire [8:0] path_total = path_right ? 9'd368 : 9'd200;
  wire [8:0] sib_lo     = path_right ? 9'd168 : 9'd32;
  wire       sib_step   = (steps >= sib_lo) && (steps < sib_lo + 9'd32);

  function [7:0] inc200(input [7:0] p);
    inc200 = (p == 8'd199) ? 8'd0 : p + 8'd1;
  endfunction

  always @(posedge clk) begin
    if (!rst_n) begin
      t1 <= 1'b0; t2 <= 1'b0; tseen <= 1'b0; ack <= 1'b0; cmd_tog <= 1'b0;
      pin_cmd_q <= 3'd0; pin_sel_q <= 1'b0; pin_din_q <= 8'd0;
      fq <= 64'd0; fcnt <= 4'd0; cons <= 8'd0; rd_mode <= 1'b0;
      h_cmd <= 3'd0; h_sel <= 1'b0; h_din <= 8'd0;
      prm <= {16'd1, 8'd32, 8'd136, 8'd23, 8'd12, 8'h08, 8'h1F};
      e_cmd <= E_NOP; e_sel <= 1'b0; e_din <= 8'd0;
      st <= S_IDLE; after_rot <= S_IDLE;
      pos <= 8'd0; steps <= 9'd0; fresh <= 1'b1; absn <= 8'd0; rdn <= 8'd0;
      cfgi <= 3'd0; wcnt <= 2'd0; plain <= 1'b0; pend_read <= 1'b0;
      path_right <= 1'b0; quiet <= 2'd3; out_r <= 8'd0;
    end else begin
      t1 <= uio_in[4];
      t2 <= t1;
      pin_cmd_q <= uio_in[2:0]; pin_sel_q <= uio_in[3]; pin_din_q <= ui_in;
      e_cmd <= E_NOP;
      do_pop = 1'b0;
      push = 1'b0;
      if (quiet != 2'd3) quiet <= quiet + 2'd1;

      case (st)
        // ------------------------------------------------------------------ host command
        S_IDLE: if (fcnt != 4'd0 && quiet == 2'd3) begin
          // ---- DATA from the FIFO head
          do_pop = 1'b1; cons <= cons + 8'd1;
          if (fresh) begin
            // clear, then absorb this byte on the next cycle
            e_cmd <= E_CLR; fresh <= 1'b0; pos <= 8'd0; absn <= 8'd0; rdn <= 8'd0;
            h_din <= fq[7:0]; quiet <= 2'd0; st <= S_DATA1;
          end else begin
            e_cmd <= E_RING; e_din <= fq[7:0]; quiet <= 2'd0; pos <= inc200(pos);
            absn <= absn + 8'd1;
            if (m_hash && (absn + 8'd1 == p_rate)) begin
              // block full: realign (200 - RATE steps), permute, continue absorbing
              steps <= 9'd200 - {1'b0, p_rate}; after_rot <= S_CFG; plain <= 1'b1;
              pend_read <= 1'b0; absn <= 8'd0; st <= S_ROT;
            end
          end
        end else if (tnew && pin_cmd_q != H_DATA && fcnt == 4'd0 && quiet == 2'd3) begin
          tseen <= t2; cmd_tog <= t2;
          h_cmd <= pin_cmd_q; h_sel <= pin_sel_q; h_din <= pin_din_q;
          rd_mode <= (pin_cmd_q == H_READ);
          case (pin_cmd_q)
            H_PARAM: begin prm <= {pin_din_q, prm[63:8]}; fresh <= 1'b1; st <= S_ACK; end
            H_WR_S:  begin e_cmd <= E_WR_S; e_sel <= pin_sel_q; e_din <= pin_din_q; st <= S_ACK; end
            H_WR_A:  begin e_cmd <= E_WR_A; e_sel <= pin_sel_q; e_din <= pin_din_q; st <= S_ACK; end
            H_FINAL: begin
              if (fresh) begin
                e_cmd <= E_CLR; fresh <= 1'b0; pos <= 8'd0; absn <= 8'd0; quiet <= 2'd0;
              end
              st <= S_FIN1;
            end
            H_GO: begin
              path_right <= pin_sel_q;
              plain <= 1'b0; pend_read <= 1'b0; rdn <= 8'd0;
              if (m_path) begin
                ack <= t2;                        // PATH: ACK at once, the sibling bytes follow
                steps <= 9'd0; st <= S_PATH;
                if (pos != 8'd0) begin
                  steps <= {1'b0, 8'd200 - pos}; after_rot <= S_PATH; st <= S_ROT;
                end
              end else begin
                steps <= (pos == 8'd0) ? 9'd0 : {1'b0, 8'd200 - pos};
                after_rot <= S_CFG; st <= S_ROT;
              end
            end
            H_READ: begin
              if (m_hash && rdn == p_rate) begin
                // squeeze past a block: realign, permute, then return the byte
                steps <= 9'd200 - {1'b0, p_rate}; after_rot <= S_CFG; plain <= 1'b1;
                pend_read <= 1'b1; rdn <= 8'd0; st <= S_ROT;
              end else st <= S_READ2;
            end
            default: st <= S_ACK;
          endcase
        end

        // ------------------------------------------------------------------ DATA after a CLR
        S_DATA1: if (quiet == 2'd3) begin
          e_cmd <= E_RING; e_din <= h_din; quiet <= 2'd0; pos <= inc200(pos);
          absn <= absn + 8'd1;
          if (m_hash && (absn + 8'd1 == p_rate)) begin
            steps <= 9'd200 - {1'b0, p_rate}; after_rot <= S_CFG; plain <= 1'b1;
            pend_read <= 1'b0; absn <= 8'd0; st <= S_ROT;
          end else st <= S_IDLE;
        end

        // ------------------------------------------------------------------ FINAL: padding
        // D at the next byte, 0x80 at byte RATE-1 (D ^ 0x80 when that is the same byte), then
        // realign: absn + 1 + zeros + 1 + (200 - RATE) = 200 RING steps in total.
        S_FIN1: if (quiet == 2'd3) begin
          e_cmd <= E_RING; quiet <= 2'd0; pos <= inc200(pos);
          plain <= 1'b1; pend_read <= 1'b0; rdn <= 8'd0;
          if (absn == p_rate - 8'd1) begin
            e_din <= p_dom ^ 8'h80;
            steps <= 9'd200 - {1'b0, p_rate}; after_rot <= S_CFG;
          end else begin
            e_din <= p_dom;
            steps <= {1'b0, p_rate - absn - 8'd2}; after_rot <= S_FIN2;
          end
          absn <= 8'd0;
          st <= S_ROT;
        end
        S_FIN2: begin
          e_cmd <= E_RING; e_din <= 8'h80; quiet <= 2'd0; pos <= inc200(pos);
          steps <= 9'd200 - {1'b0, p_rate}; after_rot <= S_CFG; st <= S_ROT;
        end

        // ------------------------------------------------------------------ RING x steps (din 0)
        S_ROT: begin
          if (steps == 9'd0) st <= after_rot;
          else begin
            e_cmd <= E_RING; e_din <= 8'd0; quiet <= 2'd0; pos <= inc200(pos);
            steps <= steps - 9'd1;
            if (steps == 9'd1) st <= after_rot;
          end
        end

        // ------------------------------------------------------------------ write the 6 CFG bytes
        S_CFG: begin
          e_cmd <= E_WR_CFG; e_din <= cfg_byte;
          cfgi <= cfgi + 3'd1;
          if (cfgi == 3'd5) begin cfgi <= 3'd0; st <= S_START; end
        end
        S_START: begin e_cmd <= E_START; wcnt <= 2'd0; st <= S_WAIT; end
        S_WAIT: begin
          if (wcnt != 2'd3) wcnt <= wcnt + 2'd1;
          else if (!e_busy) begin
            if (pend_read) st <= S_READ2;
            else begin
              if (!plain || h_cmd == H_FINAL) fresh <= 1'b1;
              if (!plain || h_cmd == H_FINAL) rdn <= 8'd0;
              // ACK only the command that started this: FINAL, or GO of CHAIN / MERGE.
              // Block permutations inside a DATA burst and PATH levels (GO already ACKed) do not.
              if (h_cmd == H_FINAL || (h_cmd == H_GO && !m_path)) st <= S_ACK;
              else st <= S_IDLE;
            end
          end
        end

        // ------------------------------------------------------------------ PATH level
        S_PATH: begin
          if (steps == path_total) begin
            pos <= 8'd0;            // the shifted layout is the new aligned state
            steps <= 9'd0; st <= S_CFG;
          end else if (sib_step) begin
            // a sibling byte enters here, from the FIFO, once DOUT has settled
            if (fcnt != 4'd0 && quiet == 2'd3) begin
              do_pop = 1'b1; cons <= cons + 8'd1;
              e_cmd <= E_RING; e_din <= e_uo ^ fq[7:0]; quiet <= 2'd0; pos <= inc200(pos);
              steps <= steps + 9'd1;
            end
          end else begin
            e_cmd <= E_RING; e_din <= 8'd0; quiet <= 2'd0; pos <= inc200(pos);
            steps <= steps + 9'd1;
          end
        end

        // ------------------------------------------------------------------ READ: latch, advance
        S_READ2: if (quiet == 2'd3 && !e_busy) begin
          out_r <= e_uo;
          e_cmd <= E_RING; e_din <= 8'd0; quiet <= 2'd0; pos <= inc200(pos);
          rdn <= rdn + 8'd1;
          st <= S_ACK;
        end

        S_ACK: begin ack <= cmd_tog; st <= S_IDLE; end
        default: st <= S_IDLE;
      endcase

      // ---- DATA FIFO: push the pending DATA flip, pop what the sequencer took
      push = tnew && (pin_cmd_q == H_DATA) && ((fcnt != 4'd8) || do_pop);
      if (push) begin tseen <= t2; ack <= t2; rd_mode <= 1'b0; end
      case ({push, do_pop})
        2'b10: begin fq <= fq | ({56'd0, pin_din_q} << {fcnt[2:0], 3'b000}); fcnt <= fcnt + 4'd1; end
        2'b01: begin fq <= {8'd0, fq[63:8]}; fcnt <= fcnt - 4'd1; end
        2'b11: fq <= {8'd0, fq[63:8]} | ({56'd0, pin_din_q} << {fcnt[2:0] - 3'd1, 3'b000});
        default: ;
      endcase
    end
  end

  geb_engine u_eng (
      .ui_in  (e_din),
      .uo_out (e_uo),
      .uio_in ({4'd0, e_sel, e_cmd}),
      .uio_out(e_uio),
      .uio_oe (),
      .ena    (1'b1),
      .clk    (clk),
      .rst_n  (rst_n)
  );

  wire busy_any = (st != S_IDLE) | e_busy | (fcnt != 4'd0);
  assign uo_out  = rd_mode ? out_r : cons;
  assign uio_out = {busy_any, ack, 6'b000000};
  assign uio_oe  = 8'hC0;

  wire _unused = &{ena, uio_in[7:5], prm[47:40], 1'b0};

endmodule
