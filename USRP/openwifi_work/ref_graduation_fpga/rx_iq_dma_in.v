// rx_iq_dma_in: RX sample input for a board with no AD9361 (USRP -> GNU Radio -> PS -> DMA -> this -> rx_intf).
//
// In : AXI-Stream from axi_dma_1 MM2S, 100 MHz, one 64-bit word per 20 Msps sample, same layout as the side_ch
//      IQ capture and as rx_intf adc_data: [15:0] I ant0, [31:16] Q ant0, [63:32] ant1 (put 0 if unused).
// Out: rx_intf adc_data / adc_valid on adc_clk (40 MHz, FCLK_CLK1). rx_intf adc_intf keeps every 2nd adc sample
//      (40 -> 20 Msps), so each sample is held for 2 adc_clk cycles with adc_valid always 1.
// FIFO empty -> zeros (radio silence), so the receiver always sees a steady 20 Msps stream, like a real ADC.
// shortcut: no underflow flag; if the DMA ever falls behind mid-packet the gap is filled with zeros silently.
//           The DMA writes ~5x faster than samples are read, so add a status bit only if decoding fails on the board.

`timescale 1 ns / 1 ps

module rx_iq_dma_in #
(
  parameter integer FIFO_DEPTH = 1024
)
(
  (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 s00_axis_aclk CLK" *)
  (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s00_axis, ASSOCIATED_RESET s00_axis_aresetn" *)
  input  wire        s00_axis_aclk,
  input  wire        s00_axis_aresetn,
  input  wire [63:0] s00_axis_tdata,
  input  wire        s00_axis_tvalid,
  input  wire        s00_axis_tlast,   // not used: samples are one continuous stream
  output wire        s00_axis_tready,

  (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 adc_clk CLK" *)
  (* X_INTERFACE_PARAMETER = "ASSOCIATED_RESET adc_rst" *)
  input  wire        adc_clk,
  (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 adc_rst RST" *)
  (* X_INTERFACE_PARAMETER = "POLARITY ACTIVE_HIGH" *)
  input  wire        adc_rst,
  output reg  [63:0] adc_data,
  output wire        adc_valid
);
  wire full, empty, wr_rst_busy, rd_rst_busy;
  wire [63:0] dout;
  reg ph;  // 0: load the next sample, 1: hold it

  wire rd_en = ~ph & ~empty & ~rd_rst_busy;
  assign s00_axis_tready = ~full & ~wr_rst_busy;
  assign adc_valid = ~adc_rst;

  always @(posedge adc_clk) begin
    if (adc_rst) begin
      ph <= 0;
      adc_data <= 0;
    end else begin
      ph <= ~ph;
      if (!ph) adc_data <= rd_en ? dout : 64'd0;
    end
  end

  xpm_fifo_async #(
    .FIFO_MEMORY_TYPE("block"),
    .FIFO_WRITE_DEPTH(FIFO_DEPTH),
    .WRITE_DATA_WIDTH(64),
    .READ_DATA_WIDTH(64),
    .READ_MODE("fwft"),
    .FIFO_READ_LATENCY(0),
    .CDC_SYNC_STAGES(2),
    .USE_ADV_FEATURES("0000")
  ) fifo_i (
    .rst(~s00_axis_aresetn),
    .wr_clk(s00_axis_aclk),
    .wr_en(s00_axis_tvalid & s00_axis_tready),
    .din(s00_axis_tdata),
    .full(full),
    .wr_rst_busy(wr_rst_busy),
    .rd_clk(adc_clk),
    .rd_en(rd_en),
    .dout(dout),
    .empty(empty),
    .rd_rst_busy(rd_rst_busy),
    .sleep(1'b0),
    .injectsbiterr(1'b0),
    .injectdbiterr(1'b0),
    .overflow(), .prog_full(), .wr_data_count(), .almost_full(), .wr_ack(),
    .underflow(), .prog_empty(), .rd_data_count(), .almost_empty(), .data_valid(),
    .sbiterr(), .dbiterr()
  );

endmodule
