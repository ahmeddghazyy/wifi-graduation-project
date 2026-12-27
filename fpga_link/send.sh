#!/bin/bash
# Step 2: encrypt, send, receive, decrypt, show.  ./send.sh [image]
exec python3 "/home/ahmed/Graduation Project 2/fpga_link/tools/demo.py" send "$@"
