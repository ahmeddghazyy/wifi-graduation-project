#!/bin/bash
# Full check from scratch: RX project, RX on a repo vector, TX sims, TX->RX loopback.
set -euo pipefail
S=/home/ahmed/openwifi_work/scripts; source $S/env.sh
mkdir -p $RES; exec > >(tee $RES/run_all.log) 2>&1
echo "##### $(date)  run_all start"
[ -f $RX_XSIM/elaborate.sh ] || $S/02_rx_project.sh
$S/03_rx_sim.sh $RX_DIR/testing_inputs/simulated/ht_mcs7_gi1_aggr0_len14_pre100_post200_openwifi.txt repo_ht_mcs7_len14
$S/03_rx_sim.sh $RX_DIR/testing_inputs/simulated/ht_mcs0_gi1_aggr0_len14_pre100_post200_openwifi.txt repo_ht_mcs0_sgi_len14
$S/01_tx_sim.sh
$S/04_loopback.sh
echo "##### $(date)  run_all: ALL PASS"
