#!/bin/bash
# Bring the repository up to date with the laptop, commit, and push (if GitHub is set up).
#   USRP/ : chat titled "USRP"  + scripts/tools of ~/openwifi_work (no copied IP cores, no big results)
#   fpga_link/         : the link between the two ZC702 boards (prepare.sh, send.sh), without bitstreams and old recordings
#   wifi_aes_combined/ : build scripts and reports of the WiFi + AES bitstream, without the copied IP cores
#   link_adaptive/     : the link that chooses MCS, gain and parity by itself (Block ACK every 64 packets), with two example results
#   link_standalone/   : the adaptive link without a laptop: SD card to SD card, buttons on the TX board
#   wifi_report/       : the technical report (English, Arabic) and its sources
#   FPGA/ : chat titled "FPGA"  + ~/Graduation Project 2/wifi_examples
# Usage: ./tools/sync.sh [--check] [--chats]   (from anywhere; --check: only show what would be published; --chats: also publish the newest chats,
#        otherwise the published ones stay as they are: read them first, they contain more than the project)
set -euo pipefail
R="/home/ahmed/Graduation Project 2/wifi_usrp_chat"; G="/home/ahmed/Graduation Project 2"
cd "$R"
EXAMPLES="20261227_135422 20261227_135159 20261227_153358 20261227_154854"      # folders of fpga_link/results that are published
ADAPTIVE="20261230_142243 20261230_142912"                                   # folders of fpga_link/results_updated that are published: 1 m and 8 m
mkdir -p USRP FPGA fpga_link wifi_aes_combined link_adaptive link_standalone wifi_report
if [[ " $* " == *" --chats "* ]]; then
python3 -I tools/export_chat.py USRP USRP/CHAT.md "Chat USRP: openwifi on ZC702, Verilog TX/RX simulation, GNU Radio + USRP N210"
python3 -I tools/export_chat.py FPGA FPGA/CHAT.md "Chat FPGA: WiFi image link with 2 USRP N210 (GNU Radio), 16-QAM, openwifi GNU Radio part"
else git checkout -q HEAD -- USRP/CHAT.md FPGA/CHAT.md; fi
# Secrets never go to the public repo: encryption key blobs, keys, licenses.
EXCL=(--exclude '__pycache__/' --exclude '*.pyc' --exclude 'keyblob/' --exclude '*keyblob*' --exclude '*.key' --exclude '*.pem'
      --exclude '*.lic' --exclude '.env')
rsync -a --delete --delete-excluded "${EXCL[@]}" --exclude 'recordings/' --exclude 'rf_tx_[!l]*' --exclude 'RF_TEST_REPORT*.pdf' --exclude 'PROMPT_RF_TEST*' --exclude 'rf_*.zip' \
      "$G/wifi_examples/" FPGA/wifi_examples/
rsync -a --delete --delete-excluded "${EXCL[@]}" --exclude '*.bit' --exclude '*.hwh' --exclude '/received/' --exclude '/snapshots/' --exclude '/results/' --exclude '/results_updated' \
      "$G/fpga_link/" fpga_link/
for r in $EXAMPLES; do                                            # a few example results, without the videos
  [ -d "$G/fpga_link/results/$r" ] || { git checkout -q HEAD -- "fpga_link/results/$r"; continue; }      # deleted on the laptop: the published copy stays
  mkdir -p "fpga_link/results/$r"; rsync -a --delete --exclude '*.mp4' "$G/fpga_link/results/$r/" "fpga_link/results/$r/"
done
rsync -a --delete --delete-excluded "${EXCL[@]}" --exclude '*.bit' --exclude '*.hwh' --exclude '/medhat_src/' --exclude '/src/' --exclude '/build/' --exclude '*console.txt' \
      --exclude '*.log' --exclude 'work/' --exclude '/checks/rot_lut/v[01]/' --exclude '/checks/rot_lut/iq.txt' --exclude 'drc.rpt' --exclude 'timing_summary.rpt' --exclude 'aes_axi_stream.v' \
      "$G/wifi_aes_combined/" wifi_aes_combined/
rsync -a --delete --delete-excluded "${EXCL[@]}" --exclude '*.bit' --exclude '*.hwh' --exclude '*.log' --exclude '/received/' --exclude '/results' --exclude '/example_results/' --exclude '/previous_version*/' \
      /home/ahmed/link_adaptive/ link_adaptive/
for r in $ADAPTIVE; do
  [ -d "$G/fpga_link/results_updated/$r" ] || { git checkout -q HEAD -- "link_adaptive/example_results/$r"; continue; }
  mkdir -p "link_adaptive/example_results/$r"; rsync -a --delete --exclude '*.mp4' "$G/fpga_link/results_updated/$r/" "link_adaptive/example_results/$r/"
done
rsync -a --delete --delete-excluded "${EXCL[@]}" --exclude '*.bit' --exclude '*.hwh' --exclude '*.log' /home/ahmed/link_standalone/ link_standalone/
rsync -a --delete --delete-excluded "${EXCL[@]}" --exclude '/previous/' "$G/wifi_report/" wifi_report/
# no names of teammates and no university network names in the public copy (the originals stay as they are)
find FPGA USRP fpga_link wifi_aes_combined link_adaptive link_standalone wifi_report \( -name '*.md' -o -name '*.txt' -o -name '*.sh' -o -name '*.csv' \) ! -name CHAT.md -print0 | xargs -0 python3 -I tools/export_chat.py --mask
mkdir -p USRP/openwifi_work
rsync -a --delete "${EXCL[@]}" --exclude '/ip/*/' --exclude '/ref_graduation_fpga/' --exclude '/results/' --exclude '*.cfile' --exclude '*.wdb' --exclude '/live_demo/*.log' \
      --exclude '.Xil/' --exclude 'xsim.dir/' --exclude '*.jou' --exclude '*.backup.log' \
      --exclude '/fpga_tx/board/*.bit' "$G/openwifi_work/" USRP/openwifi_work/
# small results only: logs, received images, scan tables
( cd "$G/openwifi_work" && find results \( -name '*.log' -o -name 'received.png' -o -name 'channel_scan_*.txt' -o -name 'info.json' \) -size -300k \
    -not -path '*/rx_project/*' -not -path '*/rx_fast_build/*' -not -path '*/fpga_tx_build/*' -print0 ) |
  rsync -a --delete --from0 --files-from=- "$G/openwifi_work/" USRP/openwifi_work/
BIG=$(find USRP FPGA fpga_link wifi_aes_combined link_adaptive link_standalone wifi_report -type f -size +50M); [ -z "$BIG" ] || { echo "ERROR: files over 50 MB:"; echo "$BIG"; exit 1; }
git add -A
[[ " $* " != *" --check "* ]] || { git diff --cached --stat | tail -60; echo "check only: nothing committed, nothing pushed"; exit 0; }
if git diff --cached --quiet; then echo "nothing changed"; else
  git commit -q -m "${MESSAGE:-Sync project files} $(date '+%Y-%m-%d %H:%M')" -m "Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>"
  git log -1 --stat --format='%h %s' | tail -3
fi
if git remote get-url origin >/dev/null 2>&1; then git push -q origin main && echo "pushed: $(git remote get-url origin | sed 's/\.git$//')"; else echo "no GitHub remote yet (local commit only)"; fi
