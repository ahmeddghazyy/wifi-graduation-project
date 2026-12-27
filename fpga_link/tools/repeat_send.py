#!/usr/bin/env python3
"""After prepare.sh: send N times without opening pictures; prints every time and the summary.
  repeat_send.py [N] [files]"""
import os, statistics, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import demo
n = int(sys.argv[1]) if len(sys.argv) > 1 else 10
files = [os.path.abspath(x) for x in sys.argv[2:]]                # none = everything that is prepared, in one transmission
good, total = 0, []
print(" #  result     rounds  lost+repaired | on the air | transmission incl. ACK")
for i in range(n):
    r = demo.ask(dict(op="send", images=files, no_picture=True))
    if r is None:
        sys.exit("nothing is prepared: run ./prepare.sh first")
    if "error" in r:
        print("%2d  FAILED: %s" % (i + 1, r["error"]), flush=True); continue
    t = r["tx"]; good += r["same"]; total.append(t["total"])
    print("%2d  %-9s  %4d       %4d      |  %4.0f ms   |   %.3f s" % (i + 1, "identical" if r["same"] else "DIFFERENT", t["rounds"], sum(f["repaired"] for f in r["files"]), t["air"] * 1e3, t["total"]), flush=True)
    for f in r["files"]:
        os.remove(f["path"])
if total:
    print("\nRESULT: %d of %d identical, %s per transmission: median %.3f s, best %.3f, worst %.3f" % (good, n, demo.what(r), statistics.median(total), min(total), max(total)))
sys.exit(good != n)
