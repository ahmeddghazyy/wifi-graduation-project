#!/bin/bash
# Run the openofdm_rx testbench (dot11_tb) on any IQ file, in batch, and report the decode.
# Usage: ./03_rx_sim.sh /full/path/iq_file.txt result_name
# The IQ file must start with the RX header line (see env.sh) then "I Q" lines at 20 MSPS.
# Output: results/rx/<result_name>/ (byte_out, fcs_out, ht_sig_out, signal_out, phy_len, status_code, wave.wdb)
# Needs 02_rx_project.sh to have been run once.
set -euo pipefail
source /home/ahmed/openwifi_work/scripts/env.sh
IQ=$(realpath -s "$1"); NAME=$2
[ -f "$IQ" ] || { echo "ERROR: $IQ not found"; exit 1; }
[ -f $RX_XSIM/elaborate.sh ] || { echo "ERROR: run 02_rx_project.sh first"; exit 1; }
O=$RES/rx/$NAME; rm -rf $O; mkdir -p $O
# Some repo vectors have no header line. Without it Fc_in_MHz is X and decoding fails,
# so prepend the standard header into a copy (the input file itself is never changed).
if [ "$(head -1 "$IQ" | awk '{print NF}')" -lt 8 ]; then
  echo "    note: no RX header in input, using a copy with header: $O/iq_with_header.txt"
  { echo "$RX_IQ_HEADER"; cat "$IQ"; } > $O/iq_with_header.txt
  IQ=$O/iq_with_header.txt
fi
P=$RX_DIR/verilog/openofdm_rx_pre_def.v
cp $P $P.keep
trap 'cp $P.keep $P; rm -f $P.keep' EXIT          # always restore the default SAMPLE_FILE
sed -i "s#^\`define SAMPLE_FILE .*#\`define SAMPLE_FILE \"$IQ\"#" $P
cd $RX_XSIM
SNAP=snap_$(echo $NAME | tr -c 'A-Za-z0-9_\n' '_')
ELAB=$(grep "^xelab" elaborate.sh | sed "s#--snapshot dot11_tb_behav#--snapshot $SNAP#; s#-log elaborate.log#-log $O/elaborate.log#")
echo "=== RX sim: $NAME"
xvlog --incr --relax -prj dot11_tb_vlog.prj > $O/xvlog.log 2>&1
eval "$ELAB" > /dev/null 2>&1
printf 'log_wave -r /dot11_tb/dot11_inst\nrun all\nquit\n' > $O/run.tcl
xsim $SNAP -wdb $O/wave.wdb -tclbatch $O/run.tcl -log $O/xsim.log > /dev/null 2>&1
cp byte_out.txt fcs_out.txt ht_sig_out.txt signal_out.txt phy_len.txt status_code.txt $O/
FCS=$(awk '{print $2}' $O/fcs_out.txt | tr '\n' ' ')
echo "    fcs_ok: [${FCS}]  bytes: $(wc -l < $O/byte_out.txt)  ht_sig: [$(tr -s ' ' < $O/ht_sig_out.txt)]"
if [ -n "$FCS" ] && ! echo "$FCS" | grep -q 0; then echo "    PASS"; else echo "    FAIL"; exit 2; fi
