#!/usr/bin/env python3
"""One preparation, many sends.  A: the loop of link_fast.py gets 12 files in a row (5 % loss, some files twice).
B: the background service (own process, its starter is gone) serves 6 sends, one of them wrong, after an idle time."""
import os, subprocess, sys, threading, time
from pathlib import Path
sys.dont_write_bytecode = True
H = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [H, H + "/../tools"]
if len(sys.argv) > 1:                                             # child of B: the service with a fake system
    import demo, run_fast
    demo.SOCK = sys.argv[1]; demo.RESULTS = "/tmp/_rep_results"; run_fast.show = lambda p: None; count = [0]
    class X:
        role = "tx"
        def alive(self): return True
    class Fake:
        setup_time, tx, rx = 1.0, X(), X()
        def __init__(self, *a): self.items = {}
        def load(self, image): self.items[0] = dict(image=image, upload=0., times=dict(bytes=1, encrypt=.001, total=.1)); return 0
        def send(self, slots, fetch=True):
            count[0] += 1; time.sleep(0.1); i = self.items[0]["image"]; p = "/tmp/_rep_out.png"; Path(p).write_bytes(Path(i).read_bytes())
            if count[0] == 5: raise RuntimeError("simulated radio failure")
            return dict(files=[dict(slot=0, image=i, path=p, same=True, bytes=1, repaired=0, decrypt=.001, after=.1)], same=True, rx={}, download=0., tx=dict(total=.2, air=.1, rounds=1, packets=1))
        def measure(self, slots): return None
        def on_air_bytes(self, slot=0): return os.urandom(300)
        def close(self): pass
    demo.serve([], Fake)
import argparse, numpy as np
import test_fast_offline as T, demo
L = T.L
tmp = Path("/tmp/_rep"); subprocess.run(["rm", "-rf", str(tmp)]); tmp.mkdir()
a = argparse.Namespace(mcs=4, fb_mcs=0, fb_copies=4, spare=0.12, interval=1.5, min_bursts=6, rounds=40, fb_timeout=0.5, wait=0.3, out_dir=str(tmp / "out"))
lines, air = [], T.Air(); L.log = lambda *t: lines.append(" ".join(map(str, t)))
threading.Thread(target=L.run_rx, args=(a, T.Radio("rx", air, .05, np.random.default_rng(1)), T.Fpga("rx"), T.Aes()), daemon=True).start()
rng, good = np.random.default_rng(2), 0
tx = T.Radio("tx", air, .05, rng)
for k in range(12):
    f = tmp / ("f%d.bin" % (k - k % 2)); 
    if k % 2 == 0: f.write_bytes(rng.integers(0, 256, int(rng.integers(1, 30000)), dtype=np.uint8).tobytes())
    if k == 6: time.sleep(1.5)                                    # nothing heard for longer than `wait`
    good += L.send_file(a, tx, T.Fpga("tx"), str(f), T.Aes()) and (tmp / "out/received.bin").read_bytes() == f.read_bytes()
print("A: %d of 12 files identical, receiver was started once" % good)
sock = "/tmp/_rep.sock"
subprocess.run(["bash", "-c", "setsid '%s' '%s' %s > /tmp/_rep.log 2>&1 < /dev/null &" % (sys.executable, os.path.abspath(__file__), sock)])   # its starter ends at once
demo.SOCK = sock; time.sleep(2); img = demo.DEFAULT; res = []
for k in range(6):
    r = demo.ask(dict(op="send", images=[img])); res.append("error" not in r)
    if k == 3: time.sleep(17)                                     # one keep-alive check goes by
print("B: sends after one prepare:", ["ok" if x else "failed (simulated)" for x in res], "- still ready:", demo.ask(dict(op="status"))["ready"])
demo.ask(dict(op="stop"))
ok = good == 12 and res == [True, True, False, True, True, True] and demo.ask(dict(op="status")) is None
subprocess.run("rm -rf /tmp/_rep /tmp/_rep.log /tmp/_rep_out*", shell=True)
print("RESULT:", "PASS" if ok else "FAIL"); sys.exit(not ok)
