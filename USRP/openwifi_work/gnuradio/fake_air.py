#!/usr/bin/env python3
"""Pretend to send a .cfile over the air (for testing without USRPs):
silence before/after, attenuation, carrier frequency offset and AWGN at a given SNR.

Example:
  python3 fake_air.py tx.cfile fake_capture.cfile --snr 25 --cfo 3000
"""
import argparse
import numpy as np

p = argparse.ArgumentParser()
p.add_argument("inp"); p.add_argument("out")
p.add_argument("--snr", type=float, default=25.0, help="dB, over the packet power")
p.add_argument("--cfo", type=float, default=3000.0, help="Hz")
p.add_argument("--gain", type=float, default=0.05)
p.add_argument("--rate", type=float, default=20e6)
p.add_argument("--seed", type=int, default=1)
a = p.parse_args()
x = np.fromfile(a.inp, dtype=np.complex64)
y = np.concatenate([np.zeros(3000), x, np.zeros(3000)]) * a.gain
y = y * np.exp(2j * np.pi * a.cfo * np.arange(len(y)) / a.rate)
sig = np.mean(np.abs(x[np.abs(x) > 0] * a.gain) ** 2)
nv = sig / 10 ** (a.snr / 10)
rng = np.random.default_rng(a.seed)
y = y + np.sqrt(nv / 2) * (rng.standard_normal(len(y)) + 1j * rng.standard_normal(len(y)))
y.astype(np.complex64).tofile(a.out)
print(f"wrote {a.out}: {len(y)} samples, SNR {a.snr} dB, CFO {a.cfo} Hz")
