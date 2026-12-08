# Creates the openofdm_rx project with the repo's own script (args: board, clock MHz),
# then runs the default behavioral simulation once so the xsim compile/elab scripts exist.
set mode [lindex $argv 0]
set rx_dir /home/ahmed/openwifi_work/ip/openofdm_rx
cd $rx_dir
if {[file exists $rx_dir/openofdm_rx/openofdm_rx.xpr]} {
  open_project $rx_dir/openofdm_rx/openofdm_rx.xpr
} else {
  set argv [list zc702_fmcs2 100]
  set argc 2
  source ./openofdm_rx.tcl
}
set sim [get_filesets sim_1]
set_property top dot11_tb $sim
set_property -name {xsim.simulate.runtime} -value {0ns} -objects $sim
set_property -name {xsim.simulate.log_all_signals} -value {true} -objects $sim
launch_simulation -simset sim_1 -mode behavioral
if {$mode eq "gui"} {
  set d /dot11_tb/dot11_inst
  add_wave_divider "Detection"
  add_wave $d/power_trigger $d/short_preamble_detected $d/long_preamble_detected $d/state
  add_wave_divider "L-SIG / HT-SIG"
  add_wave $d/legacy_sig_stb $d/legacy_rate $d/legacy_len $d/ht_sig_stb $d/ht_mcs $d/ht_len $d/ht_sgi $d/ht_sig_crc_ok
  add_wave_divider "Decoded bytes"
  add_wave $d/byte_out_strobe $d/byte_out $d/byte_count
  add_wave_divider "Result"
  add_wave $d/fcs_out_strobe $d/fcs_ok
}
run all
puts "RX_PROJECT_DONE"
if {$mode ne "gui"} { close_sim; close_project }
