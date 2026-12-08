#!/bin/bash
# Create the openofdm_rx Vivado project in the WORK copy and compile the dot11_tb simulation once.
# Usage: ./02_rx_project.sh        (batch, no window)
#        ./02_rx_project.sh gui    (opens Vivado GUI, runs the default sim with waveforms)
set -euo pipefail
source /home/ahmed/openwifi_work/scripts/env.sh
mkdir -p $RES/rx_project; cd $RES/rx_project
if [ "${1:-}" = "gui" ]; then
  vivado -log vivado_gui.log -journal vivado_gui.jou -source $W/scripts/tcl/rx_project.tcl -tclargs gui
else
  vivado -mode batch -log vivado.log -journal vivado.jou -source $W/scripts/tcl/rx_project.tcl
  ls $RX_XSIM/elaborate.sh >/dev/null && echo "RX project ready: $RX_DIR/openofdm_rx/openofdm_rx.xpr"
fi
