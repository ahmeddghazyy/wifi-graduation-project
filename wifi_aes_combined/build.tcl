# Combined design for the ZC702, Vivado 2022.2: WiFi (openwifi stage5) + AES-128-CTR in ONE bitstream.
#   vivado -mode batch -source build.tcl -tclargs <project|synth|build> <name> [aes=0|1|small]
# WiFi: same registers and DMAs as sys_stage5.bit (0x4000_0000.., 0x4040_0000, 0x4041_0000), memory on HP0.
# AES : same registers as aes_system.bit (DMA 0x41E0_0000, core 0x43C0_0000), own DMA on HP1.
#       The AXI-Lite side shares the WiFi block's interconnect (no SmartConnect: it alone took 9,400 LUTs).
set_param general.maxThreads 4
set mode [lindex $argv 0]; set name [lindex $argv 1]; set with_aes 1; set small 0
foreach o [lrange $argv 2 end] { if {$o eq "aes=0"} { set with_aes 0 } elseif {$o eq "aes=small"} { set small 1 } }
set here [pwd]; set S $here/src; set OUT $here/out/$name; file mkdir $OUT
set AES "/home/ahmed/Graduation Project 2/AES_Military_Demo_New/AES_Military_Demo.srcs/sources_1/new"
set fd [open $OUT/result.txt w]
proc note {m} { global fd; puts "### $m"; puts $fd $m; flush $fd }
note "started [clock format [clock seconds]], aes=$with_aes small=$small"

create_project -force $name $here/build/$name -part xc7z020clg484-1
set_property ip_repo_paths [list $S/ip_repo] [current_project]
update_ip_catalog -rebuild
add_files -norecurse [list $S/rx_iq_dma_in.v]
if {$with_aes} {
    # aes=small: rtl/aes_axi_stream.v (one round per clock, same registers and results) instead of the pipelined core
    if {$small} { foreach f {aes_axi_stream aes_iter} { add_files -norecurse [list $here/rtl/$f.v] } } \
    else { foreach f {aes_axi_stream aes_pipeline aes_round aes_key_schedule} { add_files -norecurse [list "$AES/$f.v"] } }
    foreach f {henon_keygen Key_Expansion MixColumns SBOX ShiftRows SubBytes} { add_files -norecurse [list "$AES/$f.v"] }
}
add_files -fileset constrs_1 -norecurse [list $S/wifi_clocks.xdc]
update_compile_order -fileset sources_1

create_bd_design system
set ps [create_bd_cell -type ip -vlnv xilinx.com:ip:processing_system7:5.5 ps7]
set_property CONFIG.preset {ZC702} $ps
set_property -dict [list CONFIG.PCW_USE_M_AXI_GP0 {1} CONFIG.PCW_USE_S_AXI_HP0 {1} CONFIG.PCW_USE_S_AXI_HP1 $with_aes \
    CONFIG.PCW_FPGA0_PERIPHERAL_FREQMHZ {100} CONFIG.PCW_EN_CLK1_PORT {1} CONFIG.PCW_FPGA1_PERIPHERAL_FREQMHZ {40}] $ps
foreach p {DDR FIXED_IO} { make_bd_intf_pins_external -name $p [get_bd_intf_pins ps7/$p] }
source $S/wifi_hier.tcl
create_hier_cell_wifi [current_bd_instance .] wifi
connect_bd_intf_net [get_bd_intf_pins ps7/M_AXI_GP0] [get_bd_intf_pins wifi/S_AXI]
connect_bd_intf_net [get_bd_intf_pins wifi/M_AXI] [get_bd_intf_pins ps7/S_AXI_HP0]
connect_bd_net [get_bd_pins ps7/FCLK_CLK0] [get_bd_pins {wifi/clk_100 ps7/M_AXI_GP0_ACLK ps7/S_AXI_HP0_ACLK}]
connect_bd_net [get_bd_pins ps7/FCLK_CLK1] [get_bd_pins wifi/clk_40]
connect_bd_net [get_bd_pins ps7/FCLK_RESET0_N] [get_bd_pins wifi/resetn]

if {$with_aes} {
    # two more AXI-Lite slaves on the WiFi block's register interconnect
    set_property CONFIG.NUM_MI {10} [get_bd_cells wifi/ps7_axi_periph]
    foreach {n p} {M08 M_AXI_AESDMA M09 M_AXI_AES} {
        create_bd_intf_pin -mode Master -vlnv xilinx.com:interface:aximm_rtl:1.0 wifi/$p
        connect_bd_intf_net [get_bd_intf_pins wifi/ps7_axi_periph/${n}_AXI] [get_bd_intf_pins wifi/$p]
        connect_bd_net [get_bd_pins wifi/clk_100] [get_bd_pins wifi/ps7_axi_periph/${n}_ACLK]
        connect_bd_net [get_bd_pins wifi/rst_ps7_100M/peripheral_aresetn] [get_bd_pins wifi/ps7_axi_periph/${n}_ARESETN]
    }
    create_bd_pin -dir O -type rst wifi/aresetn_100
    connect_bd_net [get_bd_pins wifi/rst_ps7_100M/peripheral_aresetn] [get_bd_pins wifi/aresetn_100]

    set aes [create_bd_cell -type hier aes]
    current_bd_instance $aes
    create_bd_intf_pin -mode Slave  -vlnv xilinx.com:interface:aximm_rtl:1.0 S_AXI_DMA
    create_bd_intf_pin -mode Slave  -vlnv xilinx.com:interface:aximm_rtl:1.0 S_AXI_AES
    create_bd_intf_pin -mode Master -vlnv xilinx.com:interface:aximm_rtl:1.0 M_AXI
    create_bd_pin -dir I -type clk clk
    create_bd_pin -dir I -type rst aresetn
    # 64-bit all the way (HP1 is 64-bit); the stream is widened to the core's 128 bits
    set d [create_bd_cell -type ip -vlnv xilinx.com:ip:axi_dma:7.1 axi_dma]
    set_property -dict [list CONFIG.c_include_sg {1} CONFIG.c_sg_include_stscntrl_strm {0} CONFIG.c_m_axi_mm2s_data_width {64} \
        CONFIG.c_m_axis_mm2s_tdata_width {64} CONFIG.c_mm2s_burst_size {16} CONFIG.c_s2mm_burst_size {16}] $d
    create_bd_cell -type module -reference aes_axi_stream core
    foreach {c si mi} {up 8 16 down 16 8} {
        set x [create_bd_cell -type ip -vlnv xilinx.com:ip:axis_dwidth_converter:1.1 $c]
        set_property -dict [list CONFIG.S_TDATA_NUM_BYTES $si CONFIG.M_TDATA_NUM_BYTES $mi CONFIG.HAS_TKEEP {1} CONFIG.HAS_TLAST {1}] $x
    }
    set ic [create_bd_cell -type ip -vlnv xilinx.com:ip:axi_interconnect:2.1 mem_ic]
    set_property -dict [list CONFIG.NUM_SI {3} CONFIG.NUM_MI {1}] $ic
    connect_bd_intf_net [get_bd_intf_pins S_AXI_DMA] [get_bd_intf_pins axi_dma/S_AXI_LITE]
    connect_bd_intf_net [get_bd_intf_pins S_AXI_AES] [get_bd_intf_pins core/s_axi]
    connect_bd_intf_net [get_bd_intf_pins axi_dma/M_AXI_SG]   [get_bd_intf_pins mem_ic/S00_AXI]
    connect_bd_intf_net [get_bd_intf_pins axi_dma/M_AXI_MM2S] [get_bd_intf_pins mem_ic/S01_AXI]
    connect_bd_intf_net [get_bd_intf_pins axi_dma/M_AXI_S2MM] [get_bd_intf_pins mem_ic/S02_AXI]
    connect_bd_intf_net [get_bd_intf_pins mem_ic/M00_AXI] [get_bd_intf_pins M_AXI]
    connect_bd_intf_net [get_bd_intf_pins axi_dma/M_AXIS_MM2S] [get_bd_intf_pins up/S_AXIS]
    connect_bd_intf_net [get_bd_intf_pins up/M_AXIS] [get_bd_intf_pins core/s_axis]
    connect_bd_intf_net [get_bd_intf_pins core/m_axis] [get_bd_intf_pins down/S_AXIS]
    connect_bd_intf_net [get_bd_intf_pins down/M_AXIS] [get_bd_intf_pins axi_dma/S_AXIS_S2MM]
    connect_bd_net [get_bd_pins clk] [get_bd_pins {axi_dma/s_axi_lite_aclk axi_dma/m_axi_sg_aclk axi_dma/m_axi_mm2s_aclk \
        axi_dma/m_axi_s2mm_aclk core/clk up/aclk down/aclk mem_ic/ACLK mem_ic/S00_ACLK mem_ic/S01_ACLK mem_ic/S02_ACLK mem_ic/M00_ACLK}]
    connect_bd_net [get_bd_pins aresetn] [get_bd_pins {axi_dma/axi_resetn core/aresetn up/aresetn down/aresetn \
        mem_ic/ARESETN mem_ic/S00_ARESETN mem_ic/S01_ARESETN mem_ic/S02_ARESETN mem_ic/M00_ARESETN}]
    current_bd_instance /
    connect_bd_intf_net [get_bd_intf_pins wifi/M_AXI_AESDMA] [get_bd_intf_pins aes/S_AXI_DMA]
    connect_bd_intf_net [get_bd_intf_pins wifi/M_AXI_AES] [get_bd_intf_pins aes/S_AXI_AES]
    connect_bd_intf_net [get_bd_intf_pins aes/M_AXI] [get_bd_intf_pins ps7/S_AXI_HP1]
    connect_bd_net [get_bd_pins ps7/FCLK_CLK0] [get_bd_pins {aes/clk ps7/S_AXI_HP1_ACLK}]
    connect_bd_net [get_bd_pins wifi/aresetn_100] [get_bd_pins aes/aresetn]
}

# ---- addresses: exactly those of the two original bitstreams, so the board scripts need no change
source $S/wifi_addr.tcl
set cpu [get_bd_addr_spaces ps7/Data]
foreach a $WIFI_ADDR { lassign $a seg off rng; assign_bd_address -target_address_space $cpu -offset $off -range $rng [get_bd_addr_segs /wifi$seg] }
if {$with_aes} {
    assign_bd_address -target_address_space $cpu -offset 0x41E00000 -range 64K [get_bd_addr_segs aes/axi_dma/S_AXI_LITE/Reg]
    assign_bd_address -target_address_space $cpu -offset 0x43C00000 -range 64K [get_bd_addr_segs aes/core/s_axi/reg0]
}
assign_bd_address
validate_bd_design
save_bd_design
foreach s [get_bd_addr_segs -of $cpu] { note "  [format 0x%08X [get_property OFFSET $s]] [get_property RANGE $s] $s" }
add_files -norecurse [list [make_wrapper -files [get_files system.bd] -top]]
set_property top system_wrapper [get_filesets sources_1]
update_compile_order -fileset sources_1
note "block design valid"
if {$mode eq "project"} { close $fd; exit 0 }

launch_runs synth_1 -jobs 2
wait_on_run synth_1
note "synth: [get_property STATUS [get_runs synth_1]]"
if {[get_property PROGRESS [get_runs synth_1]] ne "100%"} { note "SYNTH FAILED"; exit 1 }
open_run synth_1
report_utilization -file $OUT/util_synth.rpt
report_utilization -hierarchical -hierarchical_depth 4 -file $OUT/util_synth_hier.rpt
foreach l [split [report_utilization -return_string] \n] { if {[regexp {^\| (Slice LUTs|Slice Registers|Block RAM Tile|DSPs) } $l]} { note "synth $l" } }
close_design
if {$mode eq "synth"} { close $fd; exit 0 }

set_property strategy Performance_ExplorePostRoutePhysOpt [get_runs impl_1]
launch_runs impl_1 -to_step write_bitstream -jobs 2
wait_on_run impl_1
note "impl: [get_property STATUS [get_runs impl_1]]"
if {[get_property PROGRESS [get_runs impl_1]] ne "100%"} { note "IMPL FAILED"; exit 1 }
open_run impl_1
report_utilization -file $OUT/utilization.rpt
report_utilization -hierarchical -hierarchical_depth 4 -file $OUT/utilization_hier.rpt
report_timing_summary -max_paths 10 -file $OUT/timing_summary.rpt
report_drc -file $OUT/drc.rpt
foreach l [split [report_utilization -return_string] \n] { if {[regexp {^\| (Slice LUTs|Slice Registers|Block RAM Tile|DSPs|Slice ) } $l]} { note "routed $l" } }
note "WNS [get_property SLACK [get_timing_paths -max_paths 1 -setup]] ns, WHS [get_property SLACK [get_timing_paths -max_paths 1 -hold]] ns"
file copy -force [lindex [glob $here/build/$name/$name.runs/impl_1/*.bit] 0] $OUT/$name.bit
file copy -force [lindex [glob $here/build/$name/$name.gen/sources_1/bd/system/hw_handoff/*.hwh] 0] $OUT/$name.hwh
note "bitstream in $OUT"
note "finished [clock format [clock seconds]]"
close $fd
