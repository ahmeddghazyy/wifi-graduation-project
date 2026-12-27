#!/bin/bash
# Image -> TX .mem files -> openofdm_tx simulation (all packets in one run) -> tx.cfile for GNU Radio
# Usage: ./08_image_tx.sh RUN_NAME [MCS] [MAX_PACKETS]      example: ./08_image_tx.sh image_mcs7 7
# Defaults = graduation-fpga spec: HT MCS7, short GI, 1024-byte chunks. Old runs: SGI=0 CHUNK=512 ./08_image_tx.sh ... 4
# Image: /home/ahmed/Graduation Project 2/input.png   (override with: IMG=/path/file ./08_image_tx.sh ...)
set -euo pipefail
source /home/ahmed/openwifi_work/scripts/env.sh
NAME=$1; MCS=${2:-7}; MAXP=${3:-0}; SGI=${SGI:-1}; CHUNK=${CHUNK:-1024}; IMG=${IMG:-"/home/ahmed/Graduation Project 2/input.png"}
D=$RES/$NAME; T=$D/tx; rm -rf $T; mkdir -p $T/mem $T/iq $T/regress/mem $T/regress/iq
python3 $W/image/image_to_mem.py --selftest
python3 $W/image/image_to_mem.py --file "$IMG" --outdir $T/mem --mcs $MCS --sgi $SGI --chunk $CHUNK --max-chunks $MAXP
N=$(ls $T/mem/pkt_*.mem | wc -l)
cd $T; cp $TX_SRC/*.mem . 2>/dev/null || true
echo "=== compiling TX"
xvlog --relax -i $TX_SRC $(ls $TX_SRC/*.v | grep -v _tb.v) > xvlog.log 2>&1
xvlog -sv $W/tb/dot11_tx_multi_tb.sv > xvlog_tb.log 2>&1
xelab --relax -debug off -mt 8 dot11_tx_multi_tb -s tb > xelab.log 2>&1
# Regression: our testbench must give exactly the same samples as the repo's dot11_tx_tb.v
cp $TX_VEC/tx_intf.mem regress/mem/pkt_0000.mem; cp $TX_VEC/ht_tx_intf_mem_mcs7_gi1_aggr0_byte100.mem regress/mem/pkt_0001.mem
cp -r xsim.dir $TX_SRC/*.mem regress/ ; ( cd regress; xsim tb -testplusarg NPKT=2 -R > xsim.log 2>&1 )
REF=$RES/tx; [ -f $REF/tx_intf/dot11_tx.txt ] && [ -f $REF/ht_tx_intf_mem_mcs7_gi1_aggr0_byte100/dot11_tx.txt ] || $W/scripts/01_tx_sim.sh tx_intf ht_tx_intf_mem_mcs7_gi1_aggr0_byte100
for p in "0000 tx_intf" "0001 ht_tx_intf_mem_mcs7_gi1_aggr0_byte100"; do set -- $p
  cmp <(awk '{print $1,$2}' $REF/$2/dot11_tx.txt) <(awk '{print $1,$2}' regress/iq/tx_$1.txt) && echo "    regression $2: identical to repo testbench"
done
echo "=== TX simulation of $N packets"
xsim tb -testplusarg NPKT=$N -R > xsim.log 2>&1
grep -E "TX_MULTI_DONE|ERROR" xsim.log
python3 - <<PY
import json,sys
info=json.load(open("$T/mem/info.json")); bad=0
for k,s in enumerate(info["samples"]):
    n=sum(1 for _ in open("$T/iq/tx_%04d.txt"%k)); bad+= n!=s
    if n!=s: print("packet",k,"has",n,"samples, expected",s)
print("    sample counts:", "all %d match 802.11n"%len(info["samples"]) if not bad else "%d WRONG"%bad); sys.exit(bad>0)
PY
python3 $W/gnuradio/iq_txt_to_cfile.py --quiet --out $D/tx.cfile --gap 2000 iq/tx_*.txt
