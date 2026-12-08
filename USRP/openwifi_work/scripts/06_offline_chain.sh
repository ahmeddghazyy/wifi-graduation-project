#!/bin/bash
# Test the whole GNU Radio file chain WITHOUT USRPs:
#   TX sim output -> .cfile (what GNU Radio transmits) -> fake air (CFO + noise)
#   -> cut packets (what we do with a real capture) -> RX sim -> FCS check
# Usage: ./06_offline_chain.sh [snr_dB]     (default 25)
set -euo pipefail
source /home/ahmed/openwifi_work/scripts/env.sh
SNR=${1:-25}; G=$W/gnuradio; R=$RES/offline_chain_snr$SNR; rm -rf $R; mkdir -p $R
[ -f $RES/tx/tx_intf/dot11_tx.txt ] || $W/scripts/01_tx_sim.sh tx_intf ht_tx_intf_mem_mcs7_gi1_aggr0_byte100
python3 $G/iq_txt_to_cfile.py --out $R/tx.cfile --gap 2000 $RES/tx/tx_intf/dot11_tx.txt $RES/tx/ht_tx_intf_mem_mcs7_gi1_aggr0_byte100/dot11_tx.txt
python3 $G/fake_air.py $R/tx.cfile $R/capture.cfile --snr $SNR --cfo 3000
python3 $G/cfile_to_rx_iq.py $R/capture.cfile --outdir $R/pkts
RESULT=0
for f in $R/pkts/pkt_*.txt; do
  $W/scripts/03_rx_sim.sh $f offline_snr${SNR}_$(basename $f .txt) || RESULT=1
done
[ $RESULT -eq 0 ] && echo "OFFLINE CHAIN (SNR $SNR dB): ALL PASS" || { echo "OFFLINE CHAIN (SNR $SNR dB): FAIL"; exit 1; }
