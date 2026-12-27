#!/usr/bin/env python3
"""Laptop -> ZC702 over the UART (uart_link.py, used as it is): copy the overlay and the program, run the FPGA
transmitter on a file, bring iq.bin + iq_info.json back.
  python3 board_run.py --file "/home/ahmed/Graduation Project 2/input.png" --out DIR [--skip-copy]
"""
import argparse
import os
import re
import sys

sys.path.insert(0, "/home/ahmed/Graduation Project 2/wifi_examples/grc_secure")
sys.dont_write_bytecode = True
import uart_link  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = "/home/ahmed/openwifi_work/results/fpga_tx_build"
DEST = "/home/xilinx/jupyter_notebooks/ow_tx"

ap = argparse.ArgumentParser()
ap.add_argument("--file", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--mcs", type=int, default=7)
ap.add_argument("--skip-copy", action="store_true", help="the overlay and program are already on the board")
ap.add_argument("--port", default="/dev/ttyUSB0")
a = ap.parse_args()

b = uart_link.Board(a.port, 115200, "xilinx", "xilinx").ensure_shell()
b.command("mkdir -p %s" % DEST)
files = [a.file] + ([] if a.skip_copy else [BUILD + "/ow_tx.bit", BUILD + "/ow_tx.hwh", HERE + "/board/ow_tx_fpga.py"])
for f in files:
    if not b.push_one(f, DEST, False):
        sys.exit("copy to the board failed: " + f)
cmd = "python3 %s/ow_tx_fpga.py --file %s/%s --mcs %d --out %s" % (DEST, DEST, os.path.basename(a.file), a.mcs, DEST)
rc, out = b.run_capture(uart_link.as_root(cmd, "xilinx", login_shell=True), 600)
if rc != 0 or "RESULT: PASS" not in out:
    sys.exit("the board run failed (exit code %d)" % rc)
os.makedirs(a.out, exist_ok=True)
b.resync()
for f in ("iq_info.json", "iq.bin", "tx_iq.bin"):
    if not b.pull_one("%s/%s" % (DEST, f), a.out):
        sys.exit("could not bring back " + f)
sha = re.findall(r"SHA-256 of all samples: ([0-9a-f]{64})", out)
print("BOARD SHA-256: %s" % (sha[-1] if sha else "?"))
