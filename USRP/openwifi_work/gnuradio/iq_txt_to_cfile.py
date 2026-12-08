#!/usr/bin/env python3
"""Turn openofdm_tx outputs (dot11_tx.txt, "I Q" int16 per line, 20 MSPS) into one
GNU Radio complex64 file (.cfile) that a File Source -> USRP Sink can transmit.

Each packet is followed by --gap zero samples. The int16 values are divided by
--full-scale (default 16384) so the peak stays below 1.0 (no clipping in the USRP).

Example:
  python3 iq_txt_to_cfile.py --out tx.cfile --gap 2000 \
      ~/openwifi_work/results/tx/tx_intf/dot11_tx.txt
"""
import argparse
import numpy as np

p = argparse.ArgumentParser()
p.add_argument("inputs", nargs="+", help="dot11_tx.txt files, sent in this order")
p.add_argument("--out", required=True)
p.add_argument("--gap", type=int, default=2000, help="zero samples after every packet (2000 = 100 us at 20 MS/s)")
p.add_argument("--quiet", action="store_true", help="no line per packet")
p.add_argument("--full-scale", type=float, default=16384.0)
a = p.parse_args()

parts = []
for f in a.inputs:
    iq = np.loadtxt(f, dtype=np.float64, ndmin=2)
    x = (iq[:, 0] + 1j * iq[:, 1]) / a.full_scale
    parts += [x, np.zeros(a.gap)]
    if not a.quiet: print(f"{f}: {len(x)} samples, peak {np.abs(x).max():.3f}")
y = np.concatenate(parts).astype(np.complex64)
y.tofile(a.out)
print(f"wrote {a.out}: {len(y)} samples ({len(y)/20e6*1e3:.2f} ms at 20 MS/s), peak {np.abs(y).max():.3f}")
