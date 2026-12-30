#!/bin/bash
# The complete WiFi chain in GNU Radio without USRP. Press F6 (Run) in the window.
cd /home/ahmed/openwifi_work/live_demo && python3 build_grc.py && exec gnuradio-companion live_loopback.grc
