// Testbench of ow_tx_core: does what the PYNQ program will do, through the same ports.
// For every .mem file listed in list.txt: write it into the packet RAM (port PKT), set the scrambler
// registers to 0x7F (as dot11_tx_tb.v), rising edge on ctrl[0], wait for status done, read the IQ RAM
// (port IQ) and write out_NNNN.txt with one "I Q" line per sample (same format as dot11_tx.txt).
`timescale 1ns / 1ps
module tb_ow_tx_core;
    reg clk = 0, resetn = 0;
    always #5 clk = ~clk;                    // 100 MHz, the PYNQ FCLK0
    reg  [31:0] ctrl = 0;
    wire [31:0] status;
    reg  pkt_en = 0; reg [7:0] pkt_we = 0; reg [12:0] pkt_addr = 0; reg [63:0] pkt_din = 0; wire [63:0] pkt_dout;
    reg  iq_en = 0;  reg [16:0] iq_addr = 0; wire [31:0] iq_dout;
    reg  [6:0] awaddr = 0; reg awvalid = 0; reg [31:0] wdata = 0; reg wvalid = 0;
    wire awready, wready, bvalid, arready, rvalid; wire [1:0] bresp, rresp; wire [31:0] rdata;

    ow_tx_core dut (.clk(clk), .resetn(resetn), .ctrl(ctrl), .status(status),
        .pkt_clk(clk), .pkt_rst(1'b0), .pkt_en(pkt_en), .pkt_we(pkt_we), .pkt_addr(pkt_addr), .pkt_din(pkt_din), .pkt_dout(pkt_dout),
        .iq_clk(clk), .iq_rst(1'b0), .iq_en(iq_en), .iq_we(4'd0), .iq_addr(iq_addr), .iq_din(32'd0), .iq_dout(iq_dout),
        .s00_axi_awaddr(awaddr), .s00_axi_awprot(3'd0), .s00_axi_awvalid(awvalid), .s00_axi_awready(awready),
        .s00_axi_wdata(wdata), .s00_axi_wstrb(4'hF), .s00_axi_wvalid(wvalid), .s00_axi_wready(wready),
        .s00_axi_bresp(bresp), .s00_axi_bvalid(bvalid), .s00_axi_bready(1'b1),
        .s00_axi_araddr(7'd0), .s00_axi_arprot(3'd0), .s00_axi_arvalid(1'b0), .s00_axi_arready(arready),
        .s00_axi_rdata(rdata), .s00_axi_rresp(rresp), .s00_axi_rvalid(rvalid), .s00_axi_rready(1'b1));

    task axi_write(input [6:0] a, input [31:0] d);
        @(posedge clk); awaddr <= a; wdata <= d; awvalid <= 1; wvalid <= 1;
        wait (awready && wready); @(posedge clk); awvalid <= 0; wvalid <= 0;
        wait (bvalid); @(posedge clk);
    endtask

    reg [63:0] words [0:1023];
    string fn, out;
    integer fd, fo, k, i, n, t, npkt;
    initial begin
        repeat (20) @(posedge clk);
        resetn <= 1;
        repeat (10) @(posedge clk);
        axi_write(7'h04, 32'h7F);            // slv_reg1: pilot scrambler start state
        axi_write(7'h08, 32'h7F);            // slv_reg2: data scrambler start state
        fd = $fopen("list.txt", "r");
        npkt = 0;
        while ($fscanf(fd, "%s", fn) == 1) begin
            for (i = 0; i < 1024; i = i + 1) words[i] = 64'd0;
            $readmemh(fn, words);
            for (i = 0; i < 1024; i = i + 1) begin
                @(posedge clk); pkt_en <= 1; pkt_we <= 8'hFF; pkt_addr <= i * 8; pkt_din <= words[i];
            end
            @(posedge clk); pkt_en <= 0; pkt_we <= 0;
            @(posedge clk); ctrl[0] <= 1;
            repeat (5) @(posedge clk); ctrl[0] <= 0;
            t = 0;
            while (!status[16] && t < 2000000) begin @(posedge clk); t = t + 1; end
            repeat (50) @(posedge clk);
            n = status[15:0];
            $sformat(out, "out_%04d.txt", npkt);
            fo = $fopen(out, "w");
            for (k = 0; k < n; k = k + 1) begin
                @(posedge clk); iq_en <= 1; iq_addr <= k * 4;
                @(posedge clk); iq_en <= 0;
                @(posedge clk); $fwrite(fo, "%0d %0d\n", $signed(iq_dout[15:0]), $signed(iq_dout[31:16]));
            end
            $fclose(fo);
            $display("PKT %0d %s: done=%0d started=%0d full=%0d samples=%0d clocks=%0d", npkt, fn, status[16], status[17], status[18], n, t);
            npkt = npkt + 1;
        end
        $display("TB_DONE %0d", npkt);
        $finish;
    end
endmodule
