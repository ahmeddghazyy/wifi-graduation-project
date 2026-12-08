// ow_tx_core: the openwifi transmitter PHY (openofdm_tx, unchanged) on its own, for a PYNQ overlay.
//
// Replaces what tx_intf + the AD9361 did in openwifi:
//   packet RAM  1024 x 64 bit, written by the ARM through an AXI BRAM Controller (port PKT), read by
//               openofdm_tx exactly like tx_intf's BRAM: bram_addr -> bram_din one clock later.
//               Layout = openwifi .mem: word 0 L-SIG, word 1 HT-SIG, then the PSDU without FCS.
//   IQ RAM      every result_iq_valid sample is stored at the next address: {Q[15:0], I[15:0]} (I in the low
//               half, same order as the side channel capture). Read by the ARM through an AXI BRAM Controller.
//   ctrl        bit 0: start (rising edge -> 3-clock phy_tx_start pulse, like the testbench), bit 1: reset
//   status      [15:0] samples stored, [16] done, [17] started, [18] IQ RAM full, [19] busy
// result_iq_ready is always 1 (as in dot11_tx_tb.v): samples come out as fast as openofdm_tx makes them;
// the 20 MS/s timing is made later by GNU Radio / the USRP.
`timescale 1ns / 1ps

module ow_tx_core #(
    parameter integer PKT_ADDR_W = 13,      // byte address, 8 KB = 1024 x 64 bit
    parameter integer IQ_ADDR_W  = 17       // byte address, 128 KB = 32768 samples
) (
    (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s00_axi, ASSOCIATED_RESET resetn, FREQ_HZ 100000000" *)
    input  wire        clk,
    input  wire        resetn,
    input  wire [31:0] ctrl,
    output wire [31:0] status,

    (* X_INTERFACE_PARAMETER = "XIL_INTERFACENAME PKT, MASTER_TYPE BRAM_CTRL, MEM_SIZE 8192, MEM_WIDTH 64, MEM_ECC NONE, READ_WRITE_MODE READ_WRITE, READ_LATENCY 1" *)
    (* X_INTERFACE_INFO = "xilinx.com:interface:bram:1.0 PKT CLK" *)  input  wire                  pkt_clk,
    (* X_INTERFACE_INFO = "xilinx.com:interface:bram:1.0 PKT RST" *)  input  wire                  pkt_rst,
    (* X_INTERFACE_INFO = "xilinx.com:interface:bram:1.0 PKT EN" *)   input  wire                  pkt_en,
    (* X_INTERFACE_INFO = "xilinx.com:interface:bram:1.0 PKT WE" *)   input  wire [7:0]            pkt_we,
    (* X_INTERFACE_INFO = "xilinx.com:interface:bram:1.0 PKT ADDR" *) input  wire [PKT_ADDR_W-1:0] pkt_addr,
    (* X_INTERFACE_INFO = "xilinx.com:interface:bram:1.0 PKT DIN" *)  input  wire [63:0]           pkt_din,
    (* X_INTERFACE_INFO = "xilinx.com:interface:bram:1.0 PKT DOUT" *) output reg  [63:0]           pkt_dout,

    (* X_INTERFACE_PARAMETER = "XIL_INTERFACENAME IQ, MASTER_TYPE BRAM_CTRL, MEM_SIZE 131072, MEM_WIDTH 32, MEM_ECC NONE, READ_WRITE_MODE READ_WRITE, READ_LATENCY 1" *)
    (* X_INTERFACE_INFO = "xilinx.com:interface:bram:1.0 IQ CLK" *)   input  wire                  iq_clk,
    (* X_INTERFACE_INFO = "xilinx.com:interface:bram:1.0 IQ RST" *)   input  wire                  iq_rst,
    (* X_INTERFACE_INFO = "xilinx.com:interface:bram:1.0 IQ EN" *)    input  wire                  iq_en,
    (* X_INTERFACE_INFO = "xilinx.com:interface:bram:1.0 IQ WE" *)    input  wire [3:0]            iq_we,
    (* X_INTERFACE_INFO = "xilinx.com:interface:bram:1.0 IQ ADDR" *)  input  wire [IQ_ADDR_W-1:0]  iq_addr,
    (* X_INTERFACE_INFO = "xilinx.com:interface:bram:1.0 IQ DIN" *)   input  wire [31:0]           iq_din,
    (* X_INTERFACE_INFO = "xilinx.com:interface:bram:1.0 IQ DOUT" *)  output reg  [31:0]           iq_dout,

    // openofdm_tx registers (slv_reg0 bit 0 = reset, slv_reg1/2 = pilot/data scrambler start state)
    input  wire [6:0]  s00_axi_awaddr,
    input  wire [2:0]  s00_axi_awprot,
    input  wire        s00_axi_awvalid,
    output wire        s00_axi_awready,
    input  wire [31:0] s00_axi_wdata,
    input  wire [3:0]  s00_axi_wstrb,
    input  wire        s00_axi_wvalid,
    output wire        s00_axi_wready,
    output wire [1:0]  s00_axi_bresp,
    output wire        s00_axi_bvalid,
    input  wire        s00_axi_bready,
    input  wire [6:0]  s00_axi_araddr,
    input  wire [2:0]  s00_axi_arprot,
    input  wire        s00_axi_arvalid,
    output wire        s00_axi_arready,
    output wire [31:0] s00_axi_rdata,
    output wire [1:0]  s00_axi_rresp,
    output wire        s00_axi_rvalid,
    input  wire        s00_axi_rready
);
    localparam integer N_IQ = 1 << (IQ_ADDR_W - 2);

    // ---------------- packet RAM (port A: ARM, port B: openofdm_tx)
    reg  [63:0] pkt_mem [0:1023];
    wire [9:0]  bram_addr;
    reg  [63:0] bram_din;
    integer b;
    always @(posedge pkt_clk) begin
        if (pkt_en) begin
            for (b = 0; b < 8; b = b + 1)
                if (pkt_we[b]) pkt_mem[pkt_addr[12:3]][8*b +: 8] <= pkt_din[8*b +: 8];
            pkt_dout <= pkt_mem[pkt_addr[12:3]];
        end
    end
    always @(posedge clk) bram_din <= pkt_mem[bram_addr];

    // ---------------- start: short reset of openofdm_tx, then phy_tx_start, exactly like dot11_tx_tb.v
    // (dot11_tx loads the pilot scrambler state only in reset, dot11_tx.v:501, and the testbenches reset it
    //  before every packet with the scrambler registers already set; so every packet starts the same way)
    reg       start_d;
    reg [2:0] rst_cnt;
    reg [1:0] pulse_cnt;
    wire      start_edge = ctrl[0] & ~start_d;
    wire      phy_tx_start = (pulse_cnt != 0);
    wire      sys_resetn = resetn & ~ctrl[1];
    wire      core_resetn = sys_resetn & (rst_cnt == 0);
    always @(posedge clk) begin
        if (!sys_resetn) begin
            start_d <= 0;
            rst_cnt <= 0;
            pulse_cnt <= 0;
        end else begin
            start_d <= ctrl[0];
            if (start_edge) rst_cnt <= 4;
            else if (rst_cnt != 0) rst_cnt <= rst_cnt - 1;
            if (rst_cnt == 1) pulse_cnt <= 3;            // start in the clock the reset ends
            else if (pulse_cnt != 0) pulse_cnt <= pulse_cnt - 1;
        end
    end

    // ---------------- openofdm_tx, as in openwifi
    wire        phy_tx_done, phy_tx_started, result_iq_valid;
    wire [15:0] result_i, result_q;
    openofdm_tx openofdm_tx_i (
        .clk(clk), .phy_tx_arestn(core_resetn),
        .phy_tx_start(phy_tx_start), .phy_tx_done(phy_tx_done), .phy_tx_started(phy_tx_started),
        .bram_din(bram_din), .bram_addr(bram_addr),
        .result_iq_hold(1'b0), .result_iq_valid(result_iq_valid), .result_i(result_i), .result_q(result_q),
        .s00_axi_aclk(clk), .s00_axi_aresetn(resetn),
        .s00_axi_awaddr(s00_axi_awaddr), .s00_axi_awprot(s00_axi_awprot), .s00_axi_awvalid(s00_axi_awvalid),
        .s00_axi_awready(s00_axi_awready), .s00_axi_wdata(s00_axi_wdata), .s00_axi_wstrb(s00_axi_wstrb),
        .s00_axi_wvalid(s00_axi_wvalid), .s00_axi_wready(s00_axi_wready), .s00_axi_bresp(s00_axi_bresp),
        .s00_axi_bvalid(s00_axi_bvalid), .s00_axi_bready(s00_axi_bready), .s00_axi_araddr(s00_axi_araddr),
        .s00_axi_arprot(s00_axi_arprot), .s00_axi_arvalid(s00_axi_arvalid), .s00_axi_arready(s00_axi_arready),
        .s00_axi_rdata(s00_axi_rdata), .s00_axi_rresp(s00_axi_rresp), .s00_axi_rvalid(s00_axi_rvalid),
        .s00_axi_rready(s00_axi_rready));

    // ---------------- IQ capture RAM (port B: openofdm_tx output, port A: ARM)
    reg [31:0] iq_mem [0:N_IQ-1];
    reg [15:0] count;
    reg        done, started, full, busy;
    always @(posedge clk) begin
        if (!sys_resetn) begin
            count <= 0; done <= 0; started <= 0; full <= 0; busy <= 0;
        end else if (start_edge) begin
            count <= 0; done <= 0; started <= 0; full <= 0; busy <= 1;
        end else begin
            if (result_iq_valid) begin
                if (count < N_IQ) begin
                    iq_mem[count[IQ_ADDR_W-3:0]] <= {result_q, result_i};
                    count <= count + 1;
                end else
                    full <= 1;
            end
            if (phy_tx_started) started <= 1;
            if (phy_tx_done) begin
                done <= 1;
                busy <= 0;
            end
        end
    end
    always @(posedge iq_clk) if (iq_en) iq_dout <= iq_mem[iq_addr[IQ_ADDR_W-1:2]];

    assign status = {12'd0, busy, full, started, done, count};
endmodule
