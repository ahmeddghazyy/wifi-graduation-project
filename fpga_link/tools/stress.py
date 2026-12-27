#!/usr/bin/env python3
"""Many sends with the measurement after each one, as the demonstration does it: stress.py [cycles] files..."""
import os, sys, time
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_turbo
n, files = int(sys.argv[1]), sys.argv[2:]
s = run_turbo.Turbo(["--measure"], True); good = 0
try:
    slots = [s.load(f) for f in files]
    for i in range(n):
        use = slots if i % 2 == 0 else slots[:1]
        r = s.send(use, fetch=False); t = time.time(); m = s.measure(use) or {}; good += r["same"] and "first_got" in m
        p = sorted(q[1] for q in m.get("points", [[0, 0]])); print("%2d: %2d files, same %s, %.3f s, rounds %d; measured in %.1f s: %s of %s packets, median SNR %.1f dB, BER %s" % (i + 1, len(use), r["same"],
              r["tx"]["total"], r["tx"]["rounds"], time.time() - t, m.get("first_got"), m.get("first_sent"), p[len(p) // 2], m.get("ber_received")), flush=True)
    print("RESULT: %s (%d of %d)" % ("PASS" if good == n else "FAIL", good, n))
finally:
    s.close()
