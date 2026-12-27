#!/bin/bash
# Common settings for all openwifi_work scripts. Sourced by every numbered script.
# Real folder: "/home/ahmed/Graduation Project 2/openwifi_work". We always use the
# symlink ~/openwifi_work because Vivado/xsim break on paths with spaces.
export W=/home/ahmed/openwifi_work
export ORIG=/home/ahmed/openwifi-hw          # original repo (read-only for us)
export XILINX_DIR=/tools/Xilinx/Vitis_2022_2
export TX_SRC=$W/ip/openofdm_tx/src
export TX_VEC=$W/ip/openofdm_tx/unit_test/test_vec
export RX_DIR=$W/ip/openofdm_rx
export RX_XSIM=$RX_DIR/openofdm_rx/openofdm_rx.sim/sim_1/behav/xsim
export RES=$W/results
# Header line the RX testbench expects as the first line of every IQ file.
# Field 8 = Fc_in_MHz. Without it Fc_in_MHz is X in rot_after_fft.v and decoding fails.
# graduation-fpga (medhatz1/openwifi-hw medhat-work, stage 5): openofdm_rx Fc_in_MHz = xpu channel = xpu slv_reg4[15:0],
# set to 2412 by pynq_tx_image.py init_hw. The USRP carrier must be the same (change both together).
export FC_MHZ=${FC_MHZ:-2412}
export RX_IQ_HEADER="0 0 0 0 0 0 0 $FC_MHZ 1"
if ! command -v vivado >/dev/null 2>&1; then
  source $XILINX_DIR/Vivado/2022.2/settings64.sh
fi
