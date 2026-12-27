#!/bin/bash
# Step 1, quick version of prepare.sh: same options, same result.  Then ./send.sh as usual, ./stop.sh at the end
exec python3 "/home/ahmed/Graduation Project 2/fpga_link/tools/quick.py" prepare "$@"
