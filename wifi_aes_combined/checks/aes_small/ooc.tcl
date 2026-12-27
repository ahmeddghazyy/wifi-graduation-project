set_param general.maxThreads 2
set A "/home/ahmed/Graduation Project 2/AES_Military_Demo_New/AES_Military_Demo.srcs/sources_1/new"
foreach f {aes_axi_stream aes_iter} { read_verilog [list ../../rtl/$f.v] }
foreach f {henon_keygen Key_Expansion MixColumns SBOX ShiftRows SubBytes} { read_verilog [list "$A/$f.v"] }
synth_design -top aes_axi_stream -part xc7z020clg484-1 -mode out_of_context
create_clock -period 10 [get_ports clk]
foreach l [split [report_utilization -return_string] \n] { if {[regexp {^\| (Slice LUTs|Slice Registers|Block RAM|DSPs)} $l]} { puts "### $l" } }
report_utilization -hierarchical -file ooc_hier.rpt
puts "### WNS [get_property SLACK [get_timing_paths -setup]]"
