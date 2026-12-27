#!/bin/bash
# Prepare everything in retina_images (or in another folder: ./prepare_all.sh /path/of/folder)     weak or changing signal: --mcs 5
exec python3 "/home/ahmed/Graduation Project 2/fpga_link/tools/folder.py" prepare "$@"
