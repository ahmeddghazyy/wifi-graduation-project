#!/bin/bash
# Does the extra output register on rot_lut port B (teammate's 2025.1 package) change the receiver? One image packet
# (MCS4), noise + 20 kHz CFO with the matching clock offset, decoded by openofdm_rx with port B latency 1 and 2.
# The two elaborations run one after the other (memory); then both simulations run together (200 MB each).
# Use: systemd-run --user --scope -p MemoryMax=2G ./run.sh
source /home/ahmed/openwifi_work/scripts/env.sh
C=/home/ahmed/wifi_aes_combined/checks/rot_lut; B=$RES/rx_fast_build; cd $C
python3 make_iq.py $RES/image_mcs4_snr25/tx/iq/tx_0000.txt iq.txt ${1:-25}
for v in 0 1; do ( [ -f v$v/xsim.dir/s/xsimk ] && exit; rm -rf v$v; mkdir -p v$v; cd v$v
  cp $B/{glbl.v,xsim.ini} $B/*.mif $B/*.coe .
  sed "s/C_HAS_MEM_OUTPUT_REGS_B(0)/C_HAS_MEM_OUTPUT_REGS_B($v)/" $RX_DIR/ip_repo/rot_lut/sim/rot_lut.v > rot_lut.v
  sed "s#\"[^\"]*rot_lut/sim/rot_lut.v\"#\"$C/v$v/rot_lut.v\"#" $B/vlog.prj > vlog.prj
  xvlog --relax -prj vlog.prj > xvlog.log 2>&1 && xvhdl --relax -prj $B/vhdl.prj > xvhdl.log 2>&1
  E=$(grep "^xelab" $RX_XSIM/elaborate.sh | sed 's#--incr --debug typical#--debug off#; s#--mt 8#--mt 2#; s#--snapshot dot11_tb_behav#--snapshot s#')
  eval "$E" > elab.out 2>&1 ); done
for v in 0 1; do ( cd v$v; cp ../iq.txt .; xsim s -R > xsim.out 2>&1 ) & done; wait
python3 evm.py v0 v1
