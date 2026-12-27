#!/usr/bin/env python3
"""Cut packets out of a USRP capture (.cfile, complex64) and write one openofdm_rx
input file per packet (header line + "I Q" int16 lines), ready for 03_rx_sim.sh.

Steps per packet:
  1. burst detection: 16-sample moving power > noise floor + --thresh dB
  2. keep 100 samples before and --post after (default 200, like the repo "pre100_post200" vectors)
  3. scale so the burst RMS = --rms (repo vectors have RMS ~3500), round to int16
  4. first line = RX header "0 0 0 0 0 0 0 5220 1" (Fc_in_MHz, see env.sh)

Example:
  python3 cfile_to_rx_iq.py capture.cfile --outdir ~/openwifi_work/results/air/run1
"""
import argparse
import os
import numpy as np

HEADER = "0 0 0 0 0 0 0 %s 1" % os.environ.get("FC_MHZ", "2412")   # Fc_in_MHz, see env.sh
p = argparse.ArgumentParser()
p.add_argument("cfile")
p.add_argument("--outdir", required=True)
p.add_argument("--thresh", type=float, default=10.0, help="dB above noise floor")
p.add_argument("--min-len", type=int, default=400, help="shortest burst in samples (preamble alone is 320)")
p.add_argument("--rms", type=float, default=3500.0)
p.add_argument("--post", type=int, default=200, help="samples kept after the burst")
p.add_argument("--quiet", action="store_true")
p.add_argument("--max-packets", type=int, default=1000)
a = p.parse_args()

x = np.fromfile(a.cfile, dtype=np.complex64)
pw = np.convolve(np.abs(x) ** 2, np.ones(16) / 16, mode="same")
# Noise floor: mean of the samples close to the quietest 10%. (The median is wrong when packets
# fill more than half of the capture.)
floor = np.mean(pw[pw < 4 * np.percentile(pw, 10)])
on = pw > floor * 10 ** (a.thresh / 10)
edges = np.flatnonzero(np.diff(on.astype(np.int8)))
starts, ends = edges[on[edges + 1]] + 1, edges[~on[edges + 1]] + 1
if len(ends) and len(starts) and ends[0] < starts[0]:
    ends = ends[1:]                       # capture began in the middle of a burst
starts = starts[:len(ends)]               # capture stopped in the middle of a burst
if len(starts):                           # a dip shorter than 100 samples is still the same packet
    keep = starts[1:] - ends[:-1] >= 100
    starts, ends = np.r_[starts[0], starts[1:][keep]], np.r_[ends[:-1][keep], ends[-1]]
os.makedirs(a.outdir, exist_ok=True)
n = 0
snrs = []
print(f"{a.cfile}: {len(x)} samples, noise floor {10*np.log10(floor+1e-20):.1f} dBFS")
for s, e in zip(starts, ends):
    if e - s < a.min_len or n >= a.max_packets:
        continue
    seg = x[max(0, s - 100): e + a.post]
    burst = x[s:e]
    snr = 10 * np.log10(max(np.mean(np.abs(burst) ** 2) - floor, 1e-20) / floor)
    seg = seg * (a.rms / np.sqrt(np.mean(np.abs(burst) ** 2)))
    iq = np.clip(np.round(np.c_[seg.real, seg.imag]), -32768, 32767).astype(int)
    name = os.path.join(a.outdir, f"pkt_{n:04d}.txt")
    with open(name, "w") as f:
        f.write(HEADER + "\n")
        np.savetxt(f, iq, fmt="%d")
    snrs.append(snr)
    if not a.quiet: print(f"  pkt_{n:04d}: start {s}  len {e-s}  SNR {snr:.1f} dB -> {name}")
    n += 1
print(f"{n} packets written to {a.outdir}")
if snrs: print(f"SNR: median {np.median(snrs):.1f} dB, min {min(snrs):.1f}, max {max(snrs):.1f}")
