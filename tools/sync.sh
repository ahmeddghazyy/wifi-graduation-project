#!/bin/bash
# Bring the repository up to date with the laptop, commit, and push (if GitHub is set up).
#   USRP/ : chat titled "USRP"  + scripts/tools of ~/openwifi_work (no copied IP cores, no big results)
#   FPGA/ : chat titled "FPGA"  + ~/Graduation Project 2/wifi_examples
# Usage: ./tools/sync.sh            (from anywhere)
set -euo pipefail
R="/home/ahmed/Graduation Project 2/wifi_usrp_chat"; G="/home/ahmed/Graduation Project 2"
cd "$R"
mkdir -p USRP FPGA
python3 -I tools/export_chat.py USRP USRP/CHAT.md "Chat USRP: openwifi on ZC702, Verilog TX/RX simulation, GNU Radio + USRP N210"
python3 -I tools/export_chat.py FPGA FPGA/CHAT.md "Chat FPGA: WiFi image link with 2 USRP N210 (GNU Radio), 16-QAM, openwifi GNU Radio part"
# Secrets never go to the public repo: encryption key blobs, keys, licenses.
EXCL=(--exclude '__pycache__/' --exclude '*.pyc' --exclude 'keyblob/' --exclude '*keyblob*' --exclude '*.key' --exclude '*.pem'
      --exclude '*.lic' --exclude '.env')
rsync -a --delete "${EXCL[@]}" "$G/wifi_examples/" FPGA/wifi_examples/
mkdir -p USRP/openwifi_work
rsync -a --delete "${EXCL[@]}" --exclude '/ip/*/' --exclude '/results/' --exclude '*.cfile' --exclude '*.wdb' \
      --exclude '.Xil/' --exclude 'xsim.dir/' --exclude '*.jou' --exclude '*.backup.log' \
      --exclude '/fpga_tx/board/*.bit' "$G/openwifi_work/" USRP/openwifi_work/
# small results only: logs, received images, scan tables
( cd "$G/openwifi_work" && find results \( -name '*.log' -o -name 'received.png' -o -name 'channel_scan_*.txt' -o -name 'info.json' \) -size -300k \
    -not -path '*/rx_project/*' -not -path '*/rx_fast_build/*' -not -path '*/fpga_tx_build/*' -print0 ) |
  rsync -a --delete --from0 --files-from=- "$G/openwifi_work/" USRP/openwifi_work/
BIG=$(find USRP FPGA -type f -size +50M); [ -z "$BIG" ] || { echo "ERROR: files over 50 MB:"; echo "$BIG"; exit 1; }
git add -A
if git diff --cached --quiet; then echo "nothing changed"; else
  git commit -q -m "Sync chats and project files $(date '+%Y-%m-%d %H:%M')" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
  git log -1 --stat --format='%h %s' | tail -3
fi
if git remote get-url origin >/dev/null 2>&1; then git push -q origin main && echo "pushed: $(git remote get-url origin | sed 's/\.git$//')"; else echo "no GitHub remote yet (local commit only)"; fi
