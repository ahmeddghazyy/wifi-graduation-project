#!/bin/bash
# Checks that our chain has the same spec as graduation-fpga (medhatz1/openwifi-hw, branch medhat-work, stage 5),
# with the reference files copied in ref_graduation_fpga/:
#   1. our openofdm_tx (fpga_tx core simulation) on Medhat's 1052-byte packet (HT MCS7 short GI), times the tx_intf
#      gain ((x * 250) >> 7), must equal his tx_intf output ref_txintf_1052.txt sample by sample
#   2. that tx_intf output as tx_iq.bin (3 packets, 400 zeros apart, like pynq_tx_image.py) -> ow_loop_sim.grc
#      (SNR 30 dB, CFO 20 kHz) -> openofdm_rx simulation: FCS ok and the decoded bytes = the PSDU
# Usage: ./15_graduation_fpga_check.sh
set -euo pipefail
source /home/ahmed/openwifi_work/scripts/env.sh
R=$W/ref_graduation_fpga; D=$RES/graduation_fpga_check; rm -rf $D; mkdir -p $D; cd $D
python3 - <<PY
import sys; sys.path.insert(0, "$W/fpga_tx/board"); import ow_tx_fpga as B
psdu = open("$R/pkt1052.psdu", "rb").read(); L = len(psdu) + 4
w = [B.l_sig(7, L, 1), B.ht_sig(7, L, 1, 0x07)]; pad = psdu + bytes(-len(psdu) % 8)
w += [int.from_bytes(pad[i:i + 8], "little") for i in range(0, len(pad), 8)] + [0]
open("pkt1052.mem", "w").write("\n".join("%016x" % x for x in w) + "\n")
PY
echo "$D/pkt1052.mem" > list.txt; cp $TX_SRC/*.mem .
xvlog --relax -i $TX_SRC $(ls $TX_SRC/*.v | grep -v _tb.v) $W/fpga_tx/ow_tx_core.v > xvlog.log 2>&1
xvlog -sv $W/fpga_tx/tb_ow_tx_core.sv > xvlog_tb.log 2>&1
xelab --relax -debug off tb_ow_tx_core -s tb > xelab.log 2>&1
xsim tb -R > xsim.log 2>&1
python3 - <<PY
import numpy as np, sys
a = np.loadtxt("out_0000.txt", dtype=np.int64); g = np.right_shift(a * 250, 7)
w = np.array([int(x, 16) for x in open("$R/ref_txintf_1052.txt").read().split()], dtype=np.uint32)
ref = np.c_[(w & 0xFFFF).astype(np.uint16).view(np.int16), (w >> 16).astype(np.uint16).view(np.int16)]
nz = np.flatnonzero(ref.any(1)); ref = ref[nz[0]:nz[-1] + 1]
same = len(g) == len(ref) and np.array_equal(g, ref)
print("1. TX: %d samples, %s Medhat's tx_intf output (%d samples)" % (len(g), "IDENTICAL to" if same else "DIFFERENT from", len(ref)))
np.concatenate([ref, np.zeros((400, 2), np.int16)] * 3).astype("<i2").tofile("tx_iq.bin")
sys.exit(0 if same else 1)
PY
cd $W/gnuradio && python3 build_ow_grc.py > /dev/null && grcc -o . ow_loop_sim.grc > /dev/null 2>&1
python3 ow_loop_sim.py --files $D/tx_iq.bin --snr-db 30 --cfo-hz 20000 --outdir $D/sink 2>&1 | grep -E "OW IQ (SOURCE|SINK): [0-9]+ packets"
$W/scripts/09_rx_batch.sh $(ls -d $D/sink/*/ | tail -1) $D/rx 3 | tail -1
python3 - <<PY
import glob, sys
ref = open("$R/pkt1052.psdu", "rb").read(); ok = 0
for d in sorted(glob.glob("$D/rx/job_*")):
    by = bytes(int(l.split()[1], 16) for l in open(d + "/byte_out.txt") if len(l.split()) > 1)
    ok += ref in by and "1" in [l.split()[1] for l in open(d + "/fcs_out.txt") if len(l.split()) > 1]
print("2. GNU Radio + openofdm_rx: %d of 3 packets FCS ok with the right bytes" % ok)
print("GRADUATION-FPGA SPEC CHECK:", "PASS" if ok == 3 else "FAIL"); sys.exit(0 if ok == 3 else 1)
PY
