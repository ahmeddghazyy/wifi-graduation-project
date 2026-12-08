# Builds the PYNQ overlay of the openwifi transmitter PHY for the ZC702 (xc7z020clg484-1).
#   PS7 (FCLK0 100 MHz = the clock openofdm_tx has in openwifi, M_AXI_GP0 only: no DMA, no HP port)
#   ow_tx_core (openofdm_tx unchanged + packet RAM + IQ RAM + start/status)
#   pkt_bram : AXI BRAM Controller 64 bit, 8 KB    -> core PKT port
#   iq_bram  : AXI BRAM Controller 32 bit, 128 KB  -> core IQ port
#   ctrl_gpio: channel 1 = ctrl (out), channel 2 = status (in)
#   openofdm_tx registers: core/s00_axi
# Output: results/fpga_tx_build/ow_tx.bit + ow_tx.hwh (the two files PYNQ needs, same base name)
# Run:  vivado -mode batch -source build.tcl
set W   /home/ahmed/openwifi_work
set F   $W/fpga_tx
set SRC $W/ip/openofdm_tx/src
set OUT $W/results/fpga_tx_build
file mkdir $OUT
create_project ow_tx $OUT/vivado -part xc7z020clg484-1 -force

set mods {}
foreach f [glob $SRC/*.v] {
    if {[string match *_tb.v $f]} continue
    lappend mods $f
}
add_files $mods
add_files [glob $SRC/*.mem]
add_files $F/ow_tx_core.v
foreach h {board_def.v clock_speed.v fpga_scale.v has_side_ch_flag.v openofdm_tx_pre_def.v openwifi_hw_git_rev.v spi_command.v} {
    set_property file_type {Verilog Header} [get_files $SRC/$h]
}
set_property include_dirs $SRC [current_fileset]
update_compile_order -fileset sources_1

create_bd_design system
set ps [create_bd_cell -type ip -vlnv xilinx.com:ip:processing_system7:5.5 ps7]
set_property -dict [list CONFIG.PCW_USE_M_AXI_GP0 {1} CONFIG.PCW_FPGA0_PERIPHERAL_FREQMHZ {100} \
    CONFIG.PCW_EN_CLK0_PORT {1} CONFIG.PCW_EN_RST0_PORT {1} CONFIG.PCW_USE_S_AXI_HP0 {0}] $ps
apply_bd_automation -rule xilinx.com:bd_rule:processing_system7 \
    -config {make_external "FIXED_IO, DDR" Master "Disable" Slave "Disable"} $ps

create_bd_cell -type module -reference ow_tx_core core
create_bd_cell -type ip -vlnv xilinx.com:ip:axi_bram_ctrl:4.1 pkt_bram
set_property -dict [list CONFIG.DATA_WIDTH {64} CONFIG.SINGLE_PORT_BRAM {1} CONFIG.ECC_TYPE {0}] [get_bd_cells pkt_bram]
create_bd_cell -type ip -vlnv xilinx.com:ip:axi_bram_ctrl:4.1 iq_bram
set_property -dict [list CONFIG.DATA_WIDTH {32} CONFIG.SINGLE_PORT_BRAM {1} CONFIG.ECC_TYPE {0}] [get_bd_cells iq_bram]
create_bd_cell -type ip -vlnv xilinx.com:ip:axi_gpio:2.0 ctrl_gpio
set_property -dict [list CONFIG.C_IS_DUAL {1} CONFIG.C_ALL_OUTPUTS {1} CONFIG.C_GPIO_WIDTH {32} \
    CONFIG.C_ALL_INPUTS_2 {1} CONFIG.C_GPIO2_WIDTH {32}] [get_bd_cells ctrl_gpio]

foreach s {pkt_bram/S_AXI iq_bram/S_AXI ctrl_gpio/S_AXI core/s00_axi} {
    apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config [list Master /ps7/M_AXI_GP0 Clk_master {Auto} \
        Clk_slave {Auto} Clk_xbar {Auto} Slave /$s ddr_seg {Auto} intc_ip {New AXI Interconnect} master_apm {0}] \
        [get_bd_intf_pins $s]
}
connect_bd_intf_net [get_bd_intf_pins pkt_bram/BRAM_PORTA] [get_bd_intf_pins core/PKT]
connect_bd_intf_net [get_bd_intf_pins iq_bram/BRAM_PORTA] [get_bd_intf_pins core/IQ]
connect_bd_net [get_bd_pins ctrl_gpio/gpio_io_o] [get_bd_pins core/ctrl]
connect_bd_net [get_bd_pins core/status] [get_bd_pins ctrl_gpio/gpio2_io_i]
# the clock and reset of the core = those of the AXI slaves (100 MHz FCLK0 and its reset)
set clk [get_bd_nets -of_objects [get_bd_pins ps7/FCLK_CLK0]]
if {[llength [get_bd_nets -of_objects [get_bd_pins core/clk]]] == 0} { connect_bd_net [get_bd_pins ps7/FCLK_CLK0] [get_bd_pins core/clk] }
set rst [get_bd_pins -of_objects [get_bd_cells -filter {VLNV =~ *proc_sys_reset*}] -filter {NAME == peripheral_aresetn}]
if {[llength [get_bd_nets -of_objects [get_bd_pins core/resetn]]] == 0} { connect_bd_net $rst [get_bd_pins core/resetn] }

assign_bd_address
set_property range 8K   [get_bd_addr_segs -of_objects [get_bd_addr_spaces ps7/Data] -filter {NAME =~ *pkt_bram*}]
set_property range 128K [get_bd_addr_segs -of_objects [get_bd_addr_spaces ps7/Data] -filter {NAME =~ *iq_bram*}]
validate_bd_design
save_bd_design
foreach s [get_bd_addr_segs -of_objects [get_bd_addr_spaces ps7/Data]] {
    puts "ADDRESS [get_property NAME $s] [get_property OFFSET $s] [get_property RANGE $s]"
}

make_wrapper -files [get_files system.bd] -top
add_files -norecurse [glob $OUT/vivado/ow_tx.gen/sources_1/bd/system/hdl/system_wrapper.v]
set_property top system_wrapper [current_fileset]
update_compile_order -fileset sources_1
set_property STEPS.WRITE_BITSTREAM.TCL.PRE $F/bit_pre.tcl [get_runs impl_1]
launch_runs impl_1 -to_step write_bitstream -jobs 8
wait_on_run impl_1
open_run impl_1
report_timing_summary -file $OUT/timing.txt
report_utilization -file $OUT/utilization.txt
file copy -force $OUT/vivado/ow_tx.runs/impl_1/system_wrapper.bit $OUT/ow_tx.bit
file copy -force [glob $OUT/vivado/ow_tx.gen/sources_1/bd/system/hw_handoff/system.hwh] $OUT/ow_tx.hwh
puts "WNS [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -setup]]"
puts "BUILD DONE"
