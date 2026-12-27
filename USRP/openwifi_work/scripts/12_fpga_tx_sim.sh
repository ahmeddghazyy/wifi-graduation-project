#!/bin/bash
# Simulates fpga_tx/ow_tx_core.v (openofdm_tx + packet RAM + IQ capture RAM + start/status, the PYNQ overlay core)
# the way the board program will drive it, and compares every sample with the reference TX simulations.
# Usage: ./12_fpga_tx_sim.sh
set -euo pipefail
source /home/ahmed/openwifi_work/scripts/env.sh
F=$W/fpga_tx; R=$RES/fpga_tx_sim; rm -rf $R; mkdir -p $R; cd $R
IMG=${REF:-$RES/image_mcs7_sgi_snr30/tx}; LAST=$(ls $IMG/mem/pkt_*.mem 2>/dev/null | tail -1 | grep -o '[0-9]\{4\}' | tail -1)
[ -n "$LAST" ] || { echo "ERROR: run ./10_image_offline.sh 7 30 once first"; exit 1; }
[ -f $RES/tx/tx_intf/dot11_tx.txt ] || $W/scripts/01_tx_sim.sh tx_intf ht_tx_intf_mem_mcs7_gi1_aggr0_byte100
# packets and their reference outputs: 2 repo vectors + image packets 0, 1, 2 and the last (shorter) one
REFS=($RES/tx/tx_intf/dot11_tx.txt $RES/tx/ht_tx_intf_mem_mcs7_gi1_aggr0_byte100/dot11_tx.txt
      $IMG/iq/tx_0000.txt $IMG/iq/tx_0001.txt $IMG/iq/tx_0002.txt $IMG/iq/tx_$LAST.txt)
printf "%s\n" $TX_VEC/tx_intf.mem $TX_VEC/ht_tx_intf_mem_mcs7_gi1_aggr0_byte100.mem \
  $IMG/mem/pkt_0000.mem $IMG/mem/pkt_0001.mem $IMG/mem/pkt_0002.mem $IMG/mem/pkt_$LAST.mem > list.txt
cp $TX_SRC/*.mem .
xvlog --relax -i $TX_SRC $(ls $TX_SRC/*.v | grep -v _tb.v) $F/ow_tx_core.v > xvlog.log 2>&1 || { tail xvlog.log; exit 1; }
xvlog -sv $F/tb_ow_tx_core.sv > xvlog_tb.log 2>&1 || { tail xvlog_tb.log; exit 1; }
xelab --relax -debug off -mt 8 tb_ow_tx_core -s tb > xelab.log 2>&1 || { tail xelab.log; exit 1; }
xsim tb -R > xsim.log 2>&1
grep -E "^PKT|TB_DONE|ERROR|Fatal" xsim.log
BAD=0
for k in ${!REFS[@]}; do
  o=$(printf "out_%04d.txt" $k)
  if cmp -s <(awk '{print $1, $2}' ${REFS[$k]}) <(awk '{print $1, $2}' $o); then
    echo "  $o: $(wc -l < $o) samples, IDENTICAL to $(basename $(dirname ${REFS[$k]}))/$(basename ${REFS[$k]})"
  else
    echo "  $o: DIFFERENT from ${REFS[$k]} ($(wc -l < $o) vs $(wc -l < ${REFS[$k]}) lines)"; BAD=1
  fi
done
[ $BAD -eq 0 ] && echo "FPGA TX CORE: ALL IDENTICAL" || { echo "FPGA TX CORE: FAIL"; exit 1; }
