// Sends many packets through dot11_tx in one simulation.
// For k = 0..NPKT-1: reads mem/pkt_%04d.mem, writes iq/tx_%04d.txt ("I Q" per sample).
// Same clocking, reset and scrambler seed as the repo's dot11_tx_tb.v. Run: xsim tb -testplusarg NPKT=132 -R
`timescale 1ns/1ps
module dot11_tx_multi_tb;
  reg clock = 0, reset = 1, phy_tx_start = 0;
  wire phy_tx_done, phy_tx_started, iq_valid;
  reg  [63:0] bram_din;
  wire [9:0]  bram_addr;
  wire signed [15:0] result_i, result_q;
  reg  [63:0] Memory [0:1023];
  integer npkt, k, i, fd, t;
  string name;

  always #2.5 clock = !clock;

  always @(posedge clock) begin
    if (reset) bram_din <= 0;
    else       bram_din <= Memory[bram_addr];
    if (!reset && iq_valid && fd != 0) $fwrite(fd, "%0d %0d\n", result_i, result_q);
  end

  initial begin
    fd = 0;
    if (!$value$plusargs("NPKT=%d", npkt)) npkt = 1;
    for (k = 0; k < npkt; k = k + 1) begin
      for (i = 0; i < 1024; i = i + 1) Memory[i] = 0;
      name = $sformatf("mem/pkt_%04d.mem", k);
      $readmemh(name, Memory);
      name = $sformatf("iq/tx_%04d.txt", k);
      reset = 1;
      fd = $fopen(name, "w");
      #20 reset = 0; phy_tx_start = 1;
      #25 phy_tx_start = 0;
      t = 0;
      while (phy_tx_done !== 1 && t < 2000000) begin @(posedge clock); #1; t = t + 1; end
      @(posedge clock); #1;                  // the repo testbench also stores the sample of the "done" cycle
      $fclose(fd); fd = 0;
      if (t >= 2000000) begin $display("ERROR: packet %0d timeout", k); $finish; end
      reset = 1; #50;
    end
    $display("TX_MULTI_DONE %0d packets", npkt);
    $finish;
  end

  dot11_tx dut (.clk(clock), .phy_tx_arest(reset), .phy_tx_start(phy_tx_start), .phy_tx_done(phy_tx_done),
    .phy_tx_started(phy_tx_started), .init_pilot_scram_state(7'b1111111), .init_data_scram_state(7'b1111111),
    .bram_din(bram_din), .bram_addr(bram_addr), .result_iq_ready(1'b1), .result_iq_valid(iq_valid),
    .result_i(result_i), .result_q(result_q));
endmodule
