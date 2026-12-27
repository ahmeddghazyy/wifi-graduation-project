#!/bin/bash
# Whole image through the Verilog TX and RX with a simulated channel (no USRP), then MD5 check.
# Usage: ./10_image_offline.sh [MCS] [SNR_dB] [MAX_PACKETS]      example: ./10_image_offline.sh 7 30
# Default = graduation-fpga spec (HT MCS7 short GI, 1024-byte chunks). The old MCS4 run: SGI=0 CHUNK=512 ./10_image_offline.sh 4 25
set -euo pipefail
source /home/ahmed/openwifi_work/scripts/env.sh
MCS=${1:-7}; SNR=${2:-30}; SGI=${SGI:-1}; MAXP=${3:-0}; IMG=${IMG:-"/home/ahmed/Graduation Project 2/input.png"}
NAME=image_mcs${MCS}$([ $SGI -eq 1 ] && echo _sgi)_snr${SNR}; [ $MAXP -gt 0 ] && NAME=${NAME}_first$MAXP
D=$RES/$NAME; rm -rf $D; mkdir -p $D; T0=$(date +%s)
IMG="$IMG" SGI=$SGI $W/scripts/08_image_tx.sh $NAME $MCS $MAXP
python3 $W/gnuradio/fake_air.py $D/tx.cfile $D/capture.cfile --snr $SNR --cfo 3000
python3 $W/gnuradio/cfile_to_rx_iq.py $D/capture.cfile --outdir $D/pkts --post 600 --quiet
$W/scripts/09_rx_batch.sh $D/pkts $D/rx
python3 $W/image/rx_to_image.py --rx $D/rx --info $D/tx/mem/info.json --out $D/received.png --ref "$IMG" && R=0 || R=1
echo "time: $(( $(date +%s)-T0 )) s   results: $D"; exit $R
