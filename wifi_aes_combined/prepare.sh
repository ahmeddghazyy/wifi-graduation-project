#!/bin/bash
# Collect the sources of the combined design (WiFi stage5 + AES) for Vivado 2022.2 into src/. Originals are only read.
#  WiFi block design : medhat_src (github.com/medhatz1/openwifi-hw, branch medhat-work, ip/system_test/wifi_block, Vivado 2025.1)
#  WiFi IPs          : our Vivado 2022.2 packages of the same openwifi IPs (same ports and parameters), plus
#                      the teammate's fixes: side_ch_control.v (skipped samples) and tx_intf.v (3-bit queue index)
# Differences to the teammate's sys_stage5.bit, on purpose:
#  - openofdm_rx without HAS_OLD_SOFT_BITS_METHOD: selected only by slv_reg4[4], which our scripts keep 0
#  - rot_lut port B without the extra output register, as in upstream openwifi
set -e
cd "$(dirname "$0")"
WB=medhat_src/ip/system_test/wifi_block; O=/home/ahmed/openwifi-hw/boards/zc702_fmcs2/ip_repo
rm -rf src; mkdir -p src/ip_repo
for ip in openofdm_rx openofdm_tx rx_intf side_ch tx_intf xpu; do cp -r $O/$ip src/ip_repo/; cp -rn $WB/ip_repo/$ip/xgui src/ip_repo/$ip/; done
cp $WB/ip_repo/side_ch/src/side_ch_control.v src/ip_repo/side_ch/src/
cp $WB/ip_repo/tx_intf/src/tx_intf.v src/ip_repo/tx_intf/src/
cp $WB/rx_iq_dma_in.v $WB/wifi_clocks.xdc $WB/wifi_addr.tcl src/
sed -e 's/scripts_vivado_version 2025.1/scripts_vivado_version 2022.2/' -e 's/openwifi\.local:user:/user.org:user:/g' $WB/wifi_hier.tcl > src/wifi_hier.tcl
echo "sources ready in src/"
