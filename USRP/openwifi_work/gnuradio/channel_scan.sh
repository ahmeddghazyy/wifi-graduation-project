#!/bin/bash
# Scan Wi-Fi channels with the RX USRP (192.168.10.100) to pick the quietest one.
# Uses the existing rf_probe.py from the old GNU Radio project (not modified).
# Prints, for every channel: noise floor, strongest 16us block, number of bursts (other Wi-Fi traffic).
# Usage: ./channel_scan.sh            (RX gain 0.8, 0.5 s per channel, 20 MS/s)
set -uo pipefail
PROBE="/home/ahmed/Graduation Project 2/wifi_examples/diag/rf_probe.py"
OUT=/home/ahmed/openwifi_work/results/channel_scan_$(date +%Y%m%d_%H%M%S).txt
mkdir -p /home/ahmed/openwifi_work/results
CH=("1 2412" "6 2437" "11 2462" "36 5180" "40 5200" "44 5220" "48 5240" "149 5745" "153 5765" "157 5785" "161 5805" "165 5825")
printf "%-5s %-9s %-60s\n" "ch" "MHz" "result" | tee $OUT
for c in "${CH[@]}"; do
  set -- $c
  R=$(python3 "$PROBE" --addr 192.168.10.100 --freq ${2}e6 --rate 20e6 --gain 0.8 --ant TX/RX --secs 0.5 --max-bursts 0 2>&1)
  L1=$(echo "$R" | grep -o "noise floor.*" | head -1); L2=$(echo "$R" | grep -o "bursts > floor.*" | head -1)
  printf "%-5s %-9s %s | %s\n" "$1" "$2" "$L1" "$L2" | tee -a $OUT
done
echo "saved: $OUT"
