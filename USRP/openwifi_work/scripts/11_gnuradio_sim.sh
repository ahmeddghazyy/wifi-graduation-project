#!/bin/bash
# The GNU Radio part (ow_loop_sim.grc = the same IQ Source and IQ Sink as ow_tx.grc / ow_rx.grc, with a simulated
# channel instead of the two USRPs) between the Verilog TX output and the Verilog RX, then FCS and image MD5.
# Usage: ./11_gnuradio_sim.sh [SNR_dB] [CFO_Hz] [MAX_PACKETS]       example: ./11_gnuradio_sim.sh 30 3000
# Uses the TX simulation output of 10_image_offline.sh (results/image_mcs7_sgi_snr30/tx/iq), run that once first.
# FILES=<pattern> RUN_NAME=<run name> use other openofdm_tx IQ files (for example the FPGA output, see 14_fpga_tx_board.sh).
set -euo pipefail
source /home/ahmed/openwifi_work/scripts/env.sh
SNR=${1:-30}; CFO=${2:-3000}; MAXP=${3:-0}; G=$W/gnuradio; TXD=${REF:-$RES/image_mcs7_sgi_snr30/tx}
NAME=gnuradio_sim_snr${SNR}_cfo${CFO}; [ $MAXP -gt 0 ] && NAME=${NAME}_first$MAXP; NAME=${RUN_NAME:-$NAME}; FILES=${FILES:-$TXD/iq/tx_*.txt}
D=$RES/$NAME; rm -rf $D; mkdir -p $D; T0=$(date +%s)
[ -f $TXD/mem/info.json ] || { echo "ERROR: run ./10_image_offline.sh 7 30 once first (TX simulation)"; exit 1; }
cd $G && python3 build_ow_grc.py > /dev/null && grcc -o . ow_loop_sim.grc > /dev/null 2>&1
python3 $G/ow_loop_sim.py --snr-db $SNR --cfo-hz $CFO --max-packets $MAXP --files "$FILES" --outdir $D/sink 2>&1 | grep -E "OW IQ (SOURCE|SINK): [0-9]+ packets|no packet|done"
PK=$(ls -d $D/sink/*/ | tail -1)
$W/scripts/09_rx_batch.sh $PK $D/rx
if [ $MAXP -eq 0 ]; then
  python3 $W/image/rx_to_image.py --rx $D/rx --info $TXD/mem/info.json --out $D/received.png --ref "/home/ahmed/Graduation Project 2/input.png" && R=0 || R=1
else
  OK=$(cat $D/rx/job_*/fcs_out.txt | awk '$2==1' | wc -l); echo "FCS ok: $OK of $MAXP packets"; [ $OK -eq $MAXP ] && R=0 || R=1
fi
echo "time: $(( $(date +%s)-T0 )) s   results: $D"; exit $R
