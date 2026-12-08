#!/usr/bin/env python3
"""Laptop side of the FPGA transmitter: iq.bin + iq_info.json (from ow_tx_fpga.py on the board)
-> one dot11_tx.txt-style file per packet (tx_0000.txt ...), the input of ow_tx.grc / ow_loop_sim.grc.

  python3 fpga_iq_to_txt.py --iq iq.bin --info iq_info.json --out DIR [--ref REF_DIR]
  python3 fpga_iq_to_txt.py --ref-sha REF_DIR          (SHA-256 the board should print for these packets)
--ref compares every packet with the Verilog simulation output (REF_DIR/tx_NNNN.txt), sample by sample.
"""
import argparse
import glob
import hashlib
import json
import os
import sys

import numpy as np


def load_txt(f):
    return np.loadtxt(f, dtype=np.int64, ndmin=2, usecols=(0, 1)).astype(np.int16)


p = argparse.ArgumentParser()
p.add_argument("--iq"), p.add_argument("--info"), p.add_argument("--out"), p.add_argument("--ref"), p.add_argument("--ref-sha")
a = p.parse_args()
if a.ref_sha:
    sha = hashlib.sha256()
    files = sorted(glob.glob(os.path.join(a.ref_sha, "tx_*.txt")))
    for f in files:
        sha.update(load_txt(f).tobytes())
    print("%d packets, SHA-256 of all samples: %s" % (len(files), sha.hexdigest()))
    sys.exit(0)
info = json.load(open(a.info))
iq = np.fromfile(a.iq, dtype=np.int16).reshape(-1, 2)
if len(iq) != sum(info["samples"]):
    sys.exit("iq.bin has %d samples, iq_info.json says %d" % (len(iq), sum(info["samples"])))
if hashlib.sha256(iq.tobytes()).hexdigest() != info["sha256"]:
    sys.exit("iq.bin does not match the SHA-256 written by the board (damaged copy?)")
os.makedirs(a.out, exist_ok=True)
pos, same, diff = 0, 0, []
for k, n in enumerate(info["samples"]):
    pk = iq[pos:pos + n]
    pos += n
    np.savetxt(os.path.join(a.out, "tx_%04d.txt" % k), pk, fmt="%d")
    if a.ref:
        r = load_txt(os.path.join(a.ref, "tx_%04d.txt" % k))
        if r.shape == pk.shape and np.array_equal(r, pk):
            same += 1
        else:
            diff.append(k)
print("%d packets (%d samples) written to %s" % (len(info["samples"]), len(iq), a.out))
if a.ref:
    print("compared with %s: %d identical, %d different %s" % (a.ref, same, len(diff), diff[:20]))
    sys.exit(1 if diff else 0)
