#!/bin/bash
# Measure the signal, choose the receiver gain, then prepare everything in retina_images.  Then ./send_all.sh, at the end ./stop.sh
exec python3 "/home/ahmed/Graduation Project 2/fpga_link/tools/auto_gain.py" "$@"
