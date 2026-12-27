#!/bin/bash
# The openwifi transmitter in the ZC702 FPGA (PYNQ overlay ow_tx.bit), then GNU Radio, then the Verilog RX.
#   1. copy overlay + program + image to the board over the UART, run it, bring the IQ samples back
#   2. compare every sample with the Verilog TX simulation (must be identical)
#   3. FPGA samples -> ow_loop_sim.grc (simulated channel) -> openofdm_rx simulation -> image MD5
# Usage: ./14_fpga_tx_board.sh [--skip-copy]        needs the board on /dev/ttyUSB0, results in results/fpga_tx_board
set -euo pipefail
source /home/ahmed/openwifi_work/scripts/env.sh
D=$RES/fpga_tx_board; rm -rf $D; mkdir -p $D
IMG="/home/ahmed/Graduation Project 2/input.png"
[ -f $RES/fpga_tx_build/ow_tx.bit ] || { echo "ERROR: run ./13_fpga_tx_build.sh first"; exit 1; }
python3 $W/fpga_tx/board_run.py --file "$IMG" --out $D ${1:-}
echo "expected  $(python3 $W/fpga_tx/fpga_iq_to_txt.py --ref-sha ${REF:-$RES/image_mcs7_sgi_snr30/tx}/iq)"
python3 $W/fpga_tx/fpga_iq_to_txt.py --iq $D/iq.bin --info $D/iq_info.json --out $D/iq --ref ${REF:-$RES/image_mcs7_sgi_snr30/tx}/iq
FILES="$D/iq/tx_*.txt" RUN_NAME=fpga_tx_board_chain $W/scripts/11_gnuradio_sim.sh 30 20000
