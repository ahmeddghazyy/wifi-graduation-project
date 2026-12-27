# STAGE 5: stage 4 made ready for a ZC702 with no AD9361 card -> bitstream + .xsa
#  - radio clock (adc_clk / dac_clk, 40 MHz) comes from PS FCLK_CLK1 instead of an external port
#  - radio ports are tied off inside the design, so the PL uses no package pins (no pin XDC needed)
#  - bus crossings between 100 MHz and 40 MHz constrained like upstream (stage5_board.xdc)
# Usage: vivado -mode batch -source build_stage5_board.tcl
# The stage 4 project is copied, not changed.
source C:/Users/20103/Desktop/openwifi-hw/ip/system_test/common_pkg.tcl
set OUT $IP/system_test/stage5
catch {close_sim -force}
catch {close_project}

if {"reuse" in $argv} {
    # -tclargs reuse: fix and rebuild the existing stage5 project (stage 4 not needed)
    open_project $BUILD/stage5/stage5.xpr
    set old [get_ips -quiet -filter {IS_LOCKED}]   ;# IPs repackaged by an earlier stage are locked until upgraded
    if {[llength $old]} { upgrade_ip $old }
    open_bd_design [get_files sys_stage4.bd]
} else {
open_project $BUILD/stage4/stage4.xpr
save_project_as -force stage5 $BUILD/stage5
open_bd_design [get_files sys_stage4.bd]
puts "### STEP 1: project copied to $BUILD/stage5"

# ---- 40 MHz radio clock from the PS ----
set_property -dict [list CONFIG.PCW_EN_CLK1_PORT {1} CONFIG.PCW_FPGA1_PERIPHERAL_FREQMHZ {40}] [get_bd_cells ps7]
set clk_net [get_bd_nets -of [get_bd_ports adc_clk]]
set clk_pins [get_bd_pins -of $clk_net]
delete_bd_objs $clk_net [get_bd_ports adc_clk]
connect_bd_net [get_bd_pins ps7/FCLK_CLK1] [get_bd_pins $clk_pins]  ;# re-get: objects go stale once the net is deleted
puts "### STEP 2: FCLK_CLK1 40 MHz drives: $clk_pins"

# ---- radio ports -> constants inside the design ----
proc tie_input {port width val} {
    set net [get_bd_nets -of [get_bd_ports $port]]
    set pins [get_bd_pins -of $net]
    delete_bd_objs $net [get_bd_ports $port]
    set c [create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant:1.1 const_$port]
    set_property -dict [list CONFIG.CONST_WIDTH $width CONFIG.CONST_VAL $val] $c
    connect_bd_net [get_bd_pins $c/dout] [get_bd_pins $pins]
}
tie_input adc_data_0       64 0   ;# no ADC samples (RX can use the tx_intf loopback, rx_intf slv_reg3[8])
tie_input adc_valid_0       1 0
tie_input gpio_status_rf_0  8 0
tie_input dac_ready_0       1 1   ;# no DAC to wait for
foreach port {dac_data_0 dac_valid_0} {
    delete_bd_objs [get_bd_nets -of [get_bd_ports $port]] [get_bd_ports $port]
}
puts "### STEP 3: radio ports tied off. Ports left: [get_bd_ports]"
add_files -fileset constrs_1 -norecurse $OUT/stage5_board.xdc
}

# ---- DMA memory masters -> DDR ----
# Stage 4's automation gave each DMA master its own interconnect and only axi_mem_intercon reaches S_AXI_HP0,
# so 5 of the 6 masters (TX MM2S, side_ch S2MM, ...) had no path and no address. Put all 6 on axi_mem_intercon.
set stray [get_bd_cells -quiet {axi_mem_intercon_1 axi_mem_intercon_2 axi_mem_intercon_3 axi_mem_intercon_4 axi_mem_intercon_5}]
if {[llength $stray]} {
    delete_bd_objs $stray
    set_property CONFIG.NUM_SI 6 [get_bd_cells axi_mem_intercon]
    set i 1
    foreach m {axi_dma_0/M_AXI_MM2S axi_dma_0/M_AXI_S2MM axi_dma_1/M_AXI_SG axi_dma_1/M_AXI_MM2S axi_dma_1/M_AXI_S2MM} {
        connect_bd_intf_net [get_bd_intf_pins $m] [get_bd_intf_pins axi_mem_intercon/S0${i}_AXI]
        connect_bd_net [get_bd_pins ps7/FCLK_CLK0] [get_bd_pins axi_mem_intercon/S0${i}_ACLK]
        connect_bd_net [get_bd_pins rst_ps7_100M/peripheral_aresetn] [get_bd_pins axi_mem_intercon/S0${i}_ARESETN]
        incr i
    }
    assign_bd_address
}
foreach sp [get_bd_addr_spaces -filter {NAME =~ Data_*}] {
    set segs [get_bd_addr_segs -quiet -of $sp]
    puts "### ADDR $sp -> $segs"
    if {$segs eq ""} { error "address space $sp has no segment" }
}
puts "### IRQ_F2P: [get_bd_pins -quiet -of [get_bd_nets -quiet -of [get_bd_pins -quiet ps7/IRQ_F2P]]]"

# ---- RX sample input (no AD9361): axi_dma_1 MM2S -> rx_iq_dma_in -> rx_intf adc_data / adc_valid ----
# Replaces the zero constants on the ADC port. axi_dma_1 MM2S went to side_ch s00_axis, whose input logic is
# commented out upstream (side_ch.v), so nothing used it. The tx_intf loopback (rx_intf reg3 bit 8) still works.
if {[llength [get_files -quiet -of [get_filesets sources_1] */rx_iq_dma_in.v]] == 0} {
    add_files -norecurse $IP/rx_iq_dma_in/src/rx_iq_dma_in.v   ;# the module reference needs its source in the project
    update_compile_order -fileset sources_1
}
if {[llength [get_bd_cells -quiet rx_iq_dma_in_0]] == 0} {
    create_bd_cell -type module -reference rx_iq_dma_in rx_iq_dma_in_0
    foreach c {const_adc_data_0 const_adc_valid_0} {
        delete_bd_objs [get_bd_nets -of [get_bd_pins $c/dout]] [get_bd_cells $c]
    }
    delete_bd_objs [get_bd_intf_nets -of [get_bd_intf_pins axi_dma_1/M_AXIS_MM2S]]
    connect_bd_intf_net [get_bd_intf_pins axi_dma_1/M_AXIS_MM2S] [get_bd_intf_pins rx_iq_dma_in_0/s00_axis]
    connect_bd_net [get_bd_pins ps7/FCLK_CLK0]                   [get_bd_pins rx_iq_dma_in_0/s00_axis_aclk]
    connect_bd_net [get_bd_pins rst_ps7_100M/peripheral_aresetn] [get_bd_pins rx_iq_dma_in_0/s00_axis_aresetn]
    connect_bd_net [get_bd_pins ps7/FCLK_CLK1]                   [get_bd_pins rx_iq_dma_in_0/adc_clk]
    connect_bd_net [get_bd_pins rst_adc/peripheral_reset]        [get_bd_pins rx_iq_dma_in_0/adc_rst]
    connect_bd_net [get_bd_pins rx_iq_dma_in_0/adc_data]  [get_bd_pins rx_intf_0/adc_data]
    connect_bd_net [get_bd_pins rx_iq_dma_in_0/adc_valid] [get_bd_pins rx_intf_0/adc_valid]
}
puts "### RX input: axi_dma_1/M_AXIS_MM2S -> [get_bd_intf_pins -of [get_bd_intf_nets -of [get_bd_intf_pins axi_dma_1/M_AXIS_MM2S]]]"

validate_bd_design
save_bd_design
make_wrapper -files [get_files sys_stage4.bd] -top -force
update_compile_order -fileset sources_1
puts "### STEP 4: block design valid, constraints added"

# ---- synthesis, implementation, bitstream ----
reset_run synth_1
# IP runs left unfinished by an earlier launch (e.g. "couldn't read file ..._auto_pc_1.tcl") are not redone otherwise
foreach r [get_runs -quiet -filter {IS_SYNTHESIS && NAME != synth_1}] {
    if {[get_property PROGRESS $r] ne "100%" || [get_property NEEDS_REFRESH $r]} { puts "### resetting unfinished/out-of-date $r"; reset_run $r }
}
# default strategy left openofdm_rx's equalizer at WNS -0.096 ns once rx_iq_dma_in was added (+0.126 ns before)
set_property strategy Performance_ExplorePostRoutePhysOpt [get_runs impl_1]
launch_runs impl_1 -to_step write_bitstream -jobs 4
wait_on_run impl_1
puts "### STEP 5: synth [get_property STATUS [get_runs synth_1]] / impl [get_property STATUS [get_runs impl_1]]"

open_run impl_1
report_timing_summary -max_paths 20 -file $OUT/timing_summary.txt
report_clock_interaction -file $OUT/clock_interaction.txt
report_utilization -file $OUT/utilization.txt
report_drc -file $OUT/drc.txt
set bit [glob -nocomplain $BUILD/stage5/stage5.runs/impl_1/*.bit]
if {$bit ne ""} {
    file copy -force [lindex $bit 0] $OUT/sys_stage5.bit
    write_hw_platform -fixed -include_bit -force $OUT/sys_stage5.xsa
    # PYNQ Overlay needs the .hwh next to the .bit with the same name
    file copy -force [lindex [glob $BUILD/stage5/stage5.gen/sources_1/bd/sys_stage4/hw_handoff/*.hwh] 0] $OUT/sys_stage5.hwh
    puts "### STEP 6: bitstream and xsa in $OUT"
} else {
    puts "### STEP 6: NO BITSTREAM, see the impl_1 log"
}
puts "### WNS: [get_property SLACK [get_timing_paths -max_paths 1 -setup]]  WHS: [get_property SLACK [get_timing_paths -max_paths 1 -hold]]"
