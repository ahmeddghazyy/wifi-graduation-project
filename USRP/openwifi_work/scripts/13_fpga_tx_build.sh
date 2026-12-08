#!/bin/bash
# Builds the PYNQ overlay of the openwifi transmitter (fpga_tx/build.tcl): results/fpga_tx_build/ow_tx.bit + .hwh
# Usage: ./13_fpga_tx_build.sh        (about 15 minutes)
set -euo pipefail
source /home/ahmed/openwifi_work/scripts/env.sh
O=$RES/fpga_tx_build; mkdir -p $O; cd $O
vivado -mode batch -nojournal -log $O/build.log -source $W/fpga_tx/build.tcl > /dev/null 2>&1 || true
grep -E "^ADDRESS|^WNS|BUILD DONE|^ERROR|CRITICAL WARNING" $O/build.log | grep -v "^CRITICAL WARNING: \[Vivado 12-1790\]" | head -40
grep -q "BUILD DONE" $O/build.log && ls -la $O/ow_tx.bit $O/ow_tx.hwh
