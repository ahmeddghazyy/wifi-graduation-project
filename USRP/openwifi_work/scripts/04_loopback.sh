#!/bin/bash
# TX -> RX loopback in simulation: run TX sim, convert its IQ, decode it with the RX, check FCS.
# Usage: ./04_loopback.sh   (uses tx_intf and the MCS7 100-byte vector)
set -euo pipefail
S=/home/ahmed/openwifi_work/scripts; source $S/env.sh
VECS=(tx_intf ht_tx_intf_mem_mcs7_gi1_aggr0_byte100)
$S/01_tx_sim.sh "${VECS[@]}"
mkdir -p $RES/loopback; RESULT=0
for v in "${VECS[@]}"; do
  $S/tx_to_rx_iq.sh $RES/tx/$v/dot11_tx.txt $RES/loopback/rx_in_$v.txt
  $S/03_rx_sim.sh $RES/loopback/rx_in_$v.txt loopback_$v || RESULT=1
done
[ $RESULT -eq 0 ] && echo "LOOPBACK: ALL PASS" || { echo "LOOPBACK: FAIL"; exit 1; }
