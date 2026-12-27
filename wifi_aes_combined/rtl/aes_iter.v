`timescale 1ns / 1ps
// Small AES-128 encryption: ONE round per clock, one block every 11 clocks (145 MB/s at 100 MHz).
// Replaces aes_pipeline + aes_key_schedule (10 rounds in hardware, 1 block per clock) where area matters:
// the WiFi link needs far less than 1 MB/s. Uses the project's own subbytes / shiftrows / mixcolumns / key_expansion.
// Round keys are computed on the fly, next to the data, so no round key is stored.
//   in_valid && in_ready : block accepted, state = block ^ K0
//   10 clocks later      : out_valid, held until out_ready. A new block can enter on the clock the result leaves.
module aes_iter #(parameter SIDE_W = 1)(
    input                   clk,
    input                   rst,          // synchronous, active high: drops the block in work, clears the key register
    input      [127:0]      key,          // K0, stable while blocks are in work
    input                   in_valid,
    output                  in_ready,
    input      [127:0]      in_block,
    input      [SIDE_W-1:0] in_side,
    output reg              out_valid,
    input                   out_ready,
    output     [127:0]      out_block,
    output     [SIDE_W-1:0] out_side
);
reg  [127:0]      state, rk;              // rk = key of the round that is computed now
reg  [3:0]        round;                  // 1..10 while busy
reg               busy;
reg  [SIDE_W-1:0] side;
wire [127:0]      sb, sr, mc, rk_next;
wire              load = in_valid && in_ready;

assign in_ready = !busy && (!out_valid || out_ready);
subbytes   u_sb (state, sb);
shiftrows  u_sr (sb, sr);
mixcolumns u_mc (sr, mc);
key_expansion u_ke (load ? key : rk, load ? 4'd1 : round + 4'd1, rk_next);

always @(posedge clk) begin
    if (rst) begin
        busy <= 1'b0; out_valid <= 1'b0; round <= 4'd0; rk <= 128'd0;
    end else begin
        if (out_valid && out_ready) out_valid <= 1'b0;
        if (load) begin
            busy <= 1'b1; round <= 4'd1; rk <= rk_next;
        end else if (busy) begin
            round <= round + 4'd1; rk <= rk_next;
            if (round == 4'd10) begin busy <= 1'b0; out_valid <= 1'b1; end
        end
    end
end
always @(posedge clk) begin
    if (load) begin state <= in_block ^ key; side <= in_side; end
    else if (busy) state <= (round == 4'd10 ? sr : mc) ^ rk;
end
assign out_block = state;
assign out_side  = side;
endmodule
