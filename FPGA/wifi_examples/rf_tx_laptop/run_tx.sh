#!/bin/bash
# TX laptop ([teammate]): sends the FPGA's tx_iq.bin through the USRP at 192.168.10.101, about 1 minute, 20 Msps (unchanged).
#   ./run_tx.sh            2462 MHz (2.4 GHz band, channel 11)
#   ./run_tx.sh 5220       any other frequency in MHz
F=${1:-2462}
cd "$(dirname "$0")" || exit 1
python3 ow_tx_headless.py tx_iq.bin --addr 192.168.10.101 --freq "${F}e6" --rate 20e6 --gain 0.9 --repeat 600
