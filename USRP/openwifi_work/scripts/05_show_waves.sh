#!/bin/bash
# Open a saved RX simulation waveform in the xsim GUI with the main signals added.
# Usage: ./05_show_waves.sh loopback_tx_intf      (a folder name under results/rx/)
set -euo pipefail
source /home/ahmed/openwifi_work/scripts/env.sh
cd $RES/rx/$1
xsim -gui wave.wdb -tclbatch $W/scripts/tcl/show_waves.tcl -log show_waves.log
