#!/bin/bash
# Send everything in retina_images (or in another folder: ./send_all.sh /path/of/folder)
exec python3 "/home/ahmed/Graduation Project 2/fpga_link/tools/folder.py" send "$@"
