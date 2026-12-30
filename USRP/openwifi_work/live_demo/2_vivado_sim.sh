#!/bin/bash
# Live simulation of the Verilog WiFi receiver on one real packet recorded from the air (21 Dec, MCS7).
source /home/ahmed/openwifi_work/scripts/env.sh
[ -d $RX_XSIM/xsim.dir/snap_live_demo ] || $W/scripts/03_rx_sim.sh $W/live_demo/air_packet.txt live_demo || exit 1
cd $RX_XSIM && exec systemd-run --user --scope -q -p MemoryMax=4G xsim snap_live_demo -gui -wdb $W/live_demo/live.wdb -view $W/live_demo/live.wcfg -tclbatch $W/live_demo/live.tcl -log $W/live_demo/sim.log
