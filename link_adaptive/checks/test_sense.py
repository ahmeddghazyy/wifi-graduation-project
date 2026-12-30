#!/usr/bin/env python3
"""Radio.sense (SNR, clipping) and dbfs() of link_adaptive.py on made-up samples in a ring, at any place of a piece. 5 s."""
import os, sys, tempfile
from pathlib import Path
sys.dont_write_bytecode = True
H = Path(__file__).resolve().parent; sys.path[:0] = [str(H), str(H / "../board/tests"), str(H / "../board/fpga")]
import numpy as np, link_adaptive as A, measure as M
rng, ref, bad = np.random.default_rng(3), M.reference(), 0
F = np.zeros(64, complex); F[np.array([-24, -20, -16, -12, -8, -4, 4, 8, 12, 16, 20, 24]) % 64] = (13 / 6) ** .5 * (1 + 1j) * np.array([1, -1, 1, -1, -1, 1, -1, -1, 1, 1, 1, 1]); STF = (np.fft.ifft(F) * 64 / 52 ** .5)[:16]      # 802.11 short training symbol
with tempfile.TemporaryDirectory() as d:
    A.WORK = Path(d)
    for snr, rms, shift, foreign in ((35, 28, 0, 0), (20, 28, 130, 0), (12, 28, 255, 0), (30, 8, 60, 0), (25, 90, 10, 0), (8, 28, 200, 0), (30, 28, 40, 1), (20, 28, 90, 2), (30, 14, 0, 3)):
        n = 1 << 17; x = np.zeros(n, complex); first = 9000 + shift; block = first // 256 * 256
        for i in range(4):
            b = (rng.normal(size=3888) + 1j * rng.normal(size=3888)) / 2 ** .5; b[160:192], b[192:256], b[256:320] = ref[32:], ref, ref; b[:160] = np.tile(STF, 10); x[first + i * 5000:first + i * 5000 + 3888] += b
        x *= rms * np.exp(2j * np.pi * 800 / 5e6 * np.arange(n)); s = rms * (64 / 52) ** .5 / 10 ** (snr / 20); x += s * (rng.normal(size=n) + 1j * rng.normal(size=n)) / 2 ** .5
        if foreign:                                               # as loud as ours, between our bursts: noise-like data, some with the 0.8 us repetition of a 20 MHz preamble
            for i in range(-1, 4):
                g = first + i * 5000 + 3888 + 30; w = (rng.normal(size=1050) + 1j * rng.normal(size=1050)) / 2 ** .5; w[:40] = np.tile(w[:4], 10); x[g:g + 1050] += rms * w * (1, .7, 1.5)[foreign - 1]
            block -= 256 * 6                                      # the piece starts in the foreign signal
        q = np.empty(2 * n, np.int8); q[0::2], q[1::2] = np.clip(np.round(x.real), -127, 127), np.clip(np.round(x.imag), -127, 127); q.tofile(d + "/ring.bin")
        r = A.Radio.__new__(A.Radio); r.ring, r.ref, r.rate, r.interval = None, ref.astype(np.complex64), 5e6, 1.0
        got, clip = r.sense(("ring", block - r.PRE, block + 19000, 0, 1, 0), 3)
        level = A.dbfs(np.abs(q[2 * first:2 * first + 2 * 3888].astype(int)).mean() * 256); noise = rms ** 2 / 10 ** (snr / 10); true = 10 * np.log10((rms ** 2 + noise) / 127 ** 2)
        want = 10 * np.log10(rms ** 2 / (noise + (1 / 6.) * 52 / 64.))      # + rounding to 8 bits: 1/12 for I and for Q, in the 52 used of 64 bins
        for i in range(4):                                        # the C version against measure.snr(), also across the end of the ring
            at = first + i * 5000 - 7 * i; z = q.astype(np.float32); py = M.snr((z[0::2] + 1j * z[1::2])[:], at, ref); rolled = np.roll(q, 2 * (n - at - 200)); c, w = A.fastops.ltf(q, at, 5e6, r.ref), A.fastops.ltf(rolled, n - 200, 5e6, r.ref)
            same = abs(c[0] - py[0]) < .02 and abs(c[1] - py[1]) < 2 and c[2] == py[2] and c[:2] == w[:2]; bad += not same
            if not same: print("FAIL C / numpy differ:", c, py, w)
        ok = len(got) == 3 and abs(np.median(got) - want) < 1.6 and abs(level - true) < (.6 if rms < 60 else 1.5) and (clip > A.Agc.CLIPPED) == (rms > 60); bad += not ok
        print("%-5s SNR %.1f dB (true %.1f), level %.1f dBFS (true %.1f), clipped %.4f" % ("PASS" if ok else "FAIL", np.median(got) if got else -99, want, level, true, clip))
    n = 1 << 18; x = np.zeros(n, complex); calls = [0]; real = A.fastops.sense
    def counted(*a): calls[0] += 1; return real(*a)
    A.fastops.sense = counted; starts = [9000 + i * 5000 for i in range(20)] + [128300 + i * 5000 for i in range(20)]      # two trains, the second one out of step
    for p in starts:
        b = (rng.normal(size=3888) + 1j * rng.normal(size=3888)) / 2 ** .5; b[160:192], b[192:256], b[256:320] = ref[32:], ref, ref; b[:160] = np.tile(STF, 10); x[p:p + 3888] += b
    for p in rng.integers(0, n - 1000, 40): x[p:p + 300] += (rng.normal(size=300) + 1j * rng.normal(size=300)) * .7
    x = 28 * x * np.exp(2j * np.pi * 900 / 5e6 * np.arange(n)) + (rng.normal(size=n) + 1j * rng.normal(size=n)) * .7
    q = np.empty(2 * n, np.int8); q[0::2], q[1::2] = np.clip(np.round(x.real), -127, 127), np.clip(np.round(x.imag), -127, 127); q.tofile(d + "/ring.bin")
    r = A.Radio.__new__(A.Radio); r.ring, r.ref, r.rate, r.interval = None, ref.astype(np.complex64), 5e6, 1.0; all_ = []
    for a0 in (starts[0], starts[20]): all_ += [r.sense(("ring", a0 - r.PRE - 700 + i * 40000, min(a0 + 104000, a0 - r.PRE - 700 + (i + 1) * 40000), 0, i == 2, 0))[0] for i in range(3)]
    flat = sorted(v for v in sum(all_, [])); up = flat[len(flat) * 3 // 4]; ok = len(flat) == 12 and up > 25 and calls[0] <= 5; bad += not ok
    print("%-5s two trains with foreign bursts: %d values, upper quarter %.1f dB, lowest %.1f, whole searches %d of 6 pieces" % ("PASS" if ok else "FAIL", len(flat), up, flat[0], calls[0]))
print("RESULT:", "FAIL" if bad else "PASS"); sys.exit(bad)
