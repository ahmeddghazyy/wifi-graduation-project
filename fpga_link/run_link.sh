#!/bin/bash
# One command: send an image TX board -> RX board and show it.  ./run_link.sh [image] [link.py options]
exec python3 "/home/ahmed/Graduation Project 2/fpga_link/tools/run_link.py" "$@"
