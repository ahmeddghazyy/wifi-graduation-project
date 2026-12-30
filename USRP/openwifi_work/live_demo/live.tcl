# Runs the receiver in 2 us steps so that the waves grow on the screen (about 1 minute).
# To see it again close the window and run 2_vivado_sim.sh again: the "restart" command hangs xsim 2022.2 here.
after 5000
for {set t 2} {$t <= 234} {incr t 2} {
  run 2 us
  puts "t = $t us   receiver state [get_value -radix unsigned /dot11_tb/dot11_inst/state]   bytes decoded [get_value -radix unsigned /dot11_tb/dot11_inst/byte_count]"
}
puts "=== finished, result in fcs_out.txt: [string trim [read [open fcs_out.txt]]]  (time, 1 = CRC OK) ==="
