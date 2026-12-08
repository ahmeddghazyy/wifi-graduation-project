#!/bin/bash
# Convert openofdm_tx output (dot11_tx.txt) into an openofdm_rx input file:
#   RX header line, 100 zero samples, the TX samples, 200 zero samples (same as repo "pre100_post200" vectors).
# Usage: ./tx_to_rx_iq.sh in_dot11_tx.txt out_rx_iq.txt
set -euo pipefail
source /home/ahmed/openwifi_work/scripts/env.sh
{ echo "$RX_IQ_HEADER"; for i in $(seq 100); do echo "0 0"; done
  awk '{print $1, $2}' "$1"
  for i in $(seq 200); do echo "0 0"; done; } > "$2"
echo "    $2: $(wc -l < "$2") lines"
