#!/bin/bash
# Run the openofdm_tx testbench (dot11_tx_tb) in xsim for one or more TX test vectors.
# Usage: ./01_tx_sim.sh                 (runs all 3 vectors)
#        ./01_tx_sim.sh tx_intf         (one vector, name without .mem)
# Output: results/tx/<vector>/dot11_tx.txt  (one "I Q" line per 20 MSPS sample)
set -euo pipefail
source /home/ahmed/openwifi_work/scripts/env.sh
VECS=("$@"); [ ${#VECS[@]} -eq 0 ] && VECS=(tx_intf ht_tx_intf_mem_mcs7_gi1_aggr0_byte100 ht_tx_intf_mem_mcs7_gi1_aggr0_byte8176)
mkdir -p $RES/tx
# Testbench copy without $dumpfile/$dumpvars (VCD would be >20 GB) and with the vector path as a macro.
sed -e '/\$dumpfile/d' -e '/\$dumpvars/d' \
    -e 's#^\s*\$readmemh("../../../../../unit_test/test_vec/ht_tx_intf_mem_mcs7_gi1_aggr0_byte8176.mem", Memory);#    $readmemh(`TV, Memory);#' \
    $TX_SRC/dot11_tx_tb.v > $RES/tx/tb_novcd.v
grep -q 'readmemh(`TV' $RES/tx/tb_novcd.v || { echo "ERROR: could not patch dot11_tx_tb.v"; exit 1; }
for v in "${VECS[@]}"; do
  D=$RES/tx/$v; rm -rf $D; mkdir -p $D; cd $D
  cp $TX_SRC/*.mem . 2>/dev/null || true
  echo "=== TX sim: $v"
  # --relax: dot11_tx.v uses bits_enc_fifo_iready before declaring it (same option as the project tcl)
  xvlog --relax -d TV=\"$TX_VEC/$v.mem\" -i $TX_SRC $(ls $TX_SRC/*.v | grep -v _tb.v) $RES/tx/tb_novcd.v > xvlog.log 2>&1
  xelab --relax -debug off dot11_tx_tb -s tb > xelab.log 2>&1
  xsim tb -R > xsim.log 2>&1
  echo "    samples: $(wc -l < dot11_tx.txt)  ->  $D/dot11_tx.txt"
done
