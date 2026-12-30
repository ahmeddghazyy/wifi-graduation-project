#!/bin/bash
# The WiFi + AES project (the one on the boards) in Vivado, read only, block design open.
source /home/ahmed/openwifi_work/scripts/env.sh
export XPR=/home/ahmed/wifi_aes_combined/build/wifi_aes_small/wifi_aes_small.xpr
cd $W/live_demo && exec systemd-run --user --scope -q -p MemoryMax=5G vivado -nojournal -log project.log -source open_project.tcl
