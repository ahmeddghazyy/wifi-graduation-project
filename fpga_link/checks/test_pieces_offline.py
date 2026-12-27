#!/usr/bin/env python3
"""link_fast_radio.StreamRecorder on a synthetic recording that grows like a real one (needs GNU Radio on the laptop,
no USRP): every packet of ours must lie completely inside exactly one piece; Bluetooth-like bursts must be ignored."""
import argparse, os, sys, threading, time
from pathlib import Path
import numpy as np
sys.dont_write_bytecode = True
H = Path(__file__).resolve().parent
sys.path[:0] = [str(H / "../board/tests"), str(H / "../board/fpga")]
import link_fast_radio as R
PIECE = 30e-3
FS, rng = 5e6, np.random.default_rng(5)
P, ours = "/dev/shm/_pieces_test.bin", []
x = rng.normal(0, 25, (int(1.0 * FS), 2)).astype(np.int16)
def burst(s, n, amp): x[s:s + n] += rng.normal(0, amp, (n, 2)).astype(np.int16)
for t0, n in ((0.10, 94), (0.45, 6), (0.60, 4)):                  # trains of ours: data, short round, answer
    for k in range(n):
        s = int((t0 + 1.5e-3 * k) * FS); L = 3944 if n != 4 else 1500
        burst(s, L, 2500); ours.append((s, s + L))
for s in rng.integers(0, len(x) - 2000, 60): burst(int(s), int(rng.integers(300, 1900)), 1500)     # other signals
r = R.StreamRecorder.__new__(R.StreamRecorder)
r.a = argparse.Namespace(rate=FS); r.path, r.pos, r.thr = P, 0, 300.0
r.quiet, r.min_len, r.period, r.piece = int(8e-3 * FS), int(3e-3 * FS), int(1.5e-3 * FS), int(PIECE * FS)
r.edges, r.start, r.last, r.keep, r.sum, r.cnt = [], None, None, None, 0.0, 0.0
open(P, "wb").close()
def writer():
    with open(P, "ab", buffering=0) as f:
        for i in range(0, len(x), 25000): f.write(x[i:i + 25000].tobytes()); time.sleep(25000 / FS)
threading.Thread(target=writer, daemon=True).start()
t0, segs = time.time(), []
while True:
    s, e, lvl, last = r.wait(0.4)
    if e == 0: break
    segs.append((s, e, last)); print("  %.3f s: piece %7d .. %7d (%5.1f ms) level %4.0f last %d" % (time.time() - t0, s, e, (e - s) / FS * 1e3, lvl, last))
os.remove(P)
inside = [sum(s <= a and b <= e for s, e, _ in segs) for a, b in ours]
ok = all(i >= 1 for i in inside) and sum(l for *_, l in segs) == 3
print("packets completely inside a piece: %d of %d; trains ended: %d (3 expected)" % (sum(i >= 1 for i in inside), len(ours), sum(l for *_, l in segs)))
print("RESULT:", "PASS" if ok else "FAIL"); sys.exit(not ok)
