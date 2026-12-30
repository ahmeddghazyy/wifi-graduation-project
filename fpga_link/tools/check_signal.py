#!/usr/bin/env python3
"""How good is the radio signal now? One image, several sends, measured on the RX board.   check_signal.py [--n 3] [options of link_turbo.py: --mcs 1 --rx-gain 0.7 ...]
Boards must be free (./stop.sh first). Last good day (27 Dec 2026): SNR 35 dB, level -11.8 dBFS, noise -49 dBFS."""
import os, sys, time
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_quick

args = sys.argv[1:]; n = 3
if "--n" in args:
    i = args.index("--n"); n = int(args[i + 1]); del args[i:i + 2]
run_quick.Quick.FILES = [os.path.join(run_quick.ROOT, "retina_images", "retina_01_original.png")]
s = run_quick.Quick(args + ["--measure"], True); rows = []
try:
    for i in range(n):
        try:
            r = s.send_groups([0] if 0 in s.items else sorted(s.items)[:1], False)
        except RuntimeError as e:
            rows.append("%d: FAILED %s" % (i + 1, e)); break
        m = s.measure(sorted(s.items)[:1]) or {}
        q = sorted(p[1] for p in m.get("points", [])) or [float("nan")]
        rows.append("%d: same %s, %.2f s, %d round(s), %s of %s packets good, SNR min %.1f / median %.1f / max %.1f dB, %s" % (i + 1, r["same"], r["tx"]["total"], r["tx"]["rounds"],
            m.get("first_got"), m.get("first_sent"), q[0], q[len(q) // 2], q[-1], {k: v for k, v in m.items() if not isinstance(v, (list, dict))}))
finally:
    s.close()
print("\nSIGNAL  " + " ".join(args)); print("\n".join(rows))
