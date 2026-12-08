#!/bin/bash
# Run openofdm_rx on a folder of pkt_*.txt files, several simulations in parallel (no waveforms, so it is fast).
# Usage: ./09_rx_batch.sh PKT_FOLDER OUT_FOLDER [JOBS]     (JOBS default 8)
# Needs 02_rx_project.sh to have been run once. Uses its own build folder: pre_def.v of the RX copy is not touched.
set -euo pipefail
source /home/ahmed/openwifi_work/scripts/env.sh
PK=$1; OUT=$2; JOBS=${3:-8}; B=$RES/rx_fast_build
[ -f $RX_XSIM/elaborate.sh ] || { echo "ERROR: run 02_rx_project.sh first"; exit 1; }
STAMP=$(cat $RX_DIR/verilog/*.v | grep -v 'define SAMPLE_FILE' | md5sum | cut -c1-32)
if [ "$(cat $B/stamp 2>/dev/null || true)" != "$STAMP" ]; then
  echo "=== building the RX simulation (once)"
  rm -rf $B; mkdir -p $B; cp -r $RX_DIR/verilog $B/verilog; cd $B
  sed -i 's#^`define SAMPLE_FILE .*#`define SAMPLE_FILE "iq.txt"#' verilog/openofdm_rx_pre_def.v
  cp $RX_XSIM/{glbl.v,xsim.ini} . ; cp $RX_XSIM/*.mif $RX_XSIM/*.coe .
  for p in vlog vhdl; do sed "s#\"../../../../../verilog/#\"$B/verilog/#; s#\"../../../../../ip_repo/#\"$RX_DIR/ip_repo/#" $RX_XSIM/dot11_tb_$p.prj > $p.prj; done
  xvlog --relax -prj vlog.prj > xvlog.log 2>&1 && xvhdl --relax -prj vhdl.prj > xvhdl.log 2>&1
  E=$(grep "^xelab" $RX_XSIM/elaborate.sh | sed 's#--incr --debug typical#--debug off#; s#--snapshot dot11_tb_behav#--snapshot rx_fast#')
  eval "$E" > elab.out 2>&1 || { tail -5 elab.out; exit 1; }
  echo $STAMP > stamp
fi
FILES=($(ls $PK/pkt_*.txt)); N=${#FILES[@]}; [ $JOBS -gt $N ] && JOBS=$N
rm -rf $OUT; mkdir -p $OUT; echo "=== RX simulation: $N packets in $JOBS parallel jobs"
PIDS=()
for ((j=0; j<JOBS; j++)); do
  d=$OUT/job_$j; mkdir -p $d/xsim.dir; cp -r $B/xsim.dir/rx_fast $d/xsim.dir/; cp $B/xsim.ini $B/*.mif $B/*.coe $d/
  { echo "$RX_IQ_HEADER"; for ((i=j*N/JOBS; i<(j+1)*N/JOBS; i++)); do tail -n +2 ${FILES[$i]}; done; for i in $(seq 1000); do echo "0 0"; done; } > $d/iq.txt
  ( cd $d && xsim rx_fast -R > xsim.out 2>&1 ) & PIDS+=($!)
done
trap 'kill ${PIDS[@]} 2>/dev/null || true' INT TERM HUP
T0=$(date +%s)
while :; do
  A=0; for p in ${PIDS[@]}; do kill -0 $p 2>/dev/null && A=$((A+1)); done
  echo "    $(( $(date +%s)-T0 )) s: $(cat $OUT/job_*/fcs_out.txt 2>/dev/null | wc -l)/$N packets decoded, $(cat $OUT/job_*/fcs_out.txt 2>/dev/null | awk '$2==1' | wc -l) FCS ok"
  [ $A -eq 0 ] && break; sleep 10
done
for ((j=0; j<JOBS; j++)); do grep -q 'finish called' $OUT/job_$j/xsim.out || { echo "ERROR: job $j did not finish, see $OUT/job_$j/xsim.out"; exit 1; }
  rm -rf $OUT/job_$j/xsim.dir $OUT/job_$j/*.mif $OUT/job_$j/*.coe; done
