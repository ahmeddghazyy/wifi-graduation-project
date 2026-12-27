#!/bin/bash
# RX laptop: record from the USRP at one frequency, then decode the FPGA's 802.11n packets (no WiFi blocks in GNU Radio).
#   ./rx_test.sh 5220          frequency in MHz (default 2400, chosen 21-12-2026). Start this first, then the transmitter.
# Optional: ADDR=192.168.10.100 GAIN=0.7 SECS=6 ./rx_test.sh 5890
F=${1:-2400}
ADDR=${ADDR:-192.168.10.100}
GAIN=${GAIN:-0.7}
SECS=${SECS:-6}
cd "$(dirname "$0")" || exit 1
OUT="results/rx_${F}MHz_gain${GAIN}_$(date +%Y%m%d_%H%M%S).txt"
mkdir -p results
python3 ow_rx_headless.py record /dev/shm/rx_raw.bin --addr "$ADDR" --freq "${F}e6" --gain "$GAIN" --seconds "$SECS" \
  && python3 rf_check.py decode /dev/shm/rx_raw.bin --lens 3888,1943 > "$OUT" \
  && tail -5 "$OUT" && echo "full report: $PWD/$OUT"
