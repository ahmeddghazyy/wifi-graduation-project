#!/bin/bash
# The original system testbench (tb_ctr_system.v: NIST SP 800-38A, Python-model vectors with gaps and backpressure,
# hardware decrypt, registers) on the small AES core. Only its speed check (1 block per clock) becomes 11 clocks per block.
A="/home/ahmed/Graduation Project 2/AES_Military_Demo_New/AES_Military_Demo.srcs"; V=/tools/Xilinx/Vivado/2022.2/bin
cd "$(dirname "$0")" && rm -rf work && mkdir work && cd work && cp "$A"/sim_1/vectors/ctr_stream_*.mem .
sed -e 's/!= MAXB) begin errors/!= (MAXB-1)*11+1) begin errors/; s/not 1 block per clock!/not 11 clocks per block!/' "$A/sim_1/new/tb_ctr_system.v" > tb.v
S="$A/sources_1/new"
$V/xvlog ../../../rtl/*.v "$S"/{henon_keygen,Key_Expansion,MixColumns,SBOX,ShiftRows,SubBytes}.v tb.v > ../sim.log 2>&1 &&
$V/xelab tb_ctr_system -s s -debug off >> ../sim.log 2>&1 && $V/xsim s -R >> ../sim.log 2>&1
grep -E "^(A|B|C|D|E)\.|throughput|TOTAL|BLK|TIMEOUT|ERROR|not 11" ../sim.log
