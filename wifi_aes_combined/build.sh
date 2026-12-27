#!/bin/bash
# ./build.sh wifi_aes              WiFi + AES in one bitstream (out/wifi_aes/)
# ./build.sh wifi_aes_small aes=small   the same with the small AES core (rtl/)
# ./build.sh wifi_only aes=0       WiFi alone with the same tools, for comparison
# MODE=synth ./build.sh wifi_aes   stop after synthesis (LUT count only);  MODE=project: block design only
# Runs with a memory limit: on 26 Dec 2026 a build with 6 parallel jobs used up the laptop's RAM and froze it.
# Do not run two builds, or a build and big simulations, at the same time.
cd "$(dirname "$0")" || exit 1
[ -d src ] || ./prepare.sh
exec systemd-run --user --scope --quiet -p MemoryMax=${MEM:-8G} -p MemorySwapMax=1G nice -n 10 \
  /tools/Xilinx/Vivado/2022.2/bin/vivado -mode batch -nojournal -log "out/$1.log" -source build.tcl -tclargs "${MODE:-build}" "$@"
