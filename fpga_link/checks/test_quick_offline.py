#!/usr/bin/env python3
"""Without boards: the prepared-file cache of link_turbo_quick.py (faked FPGA and radio) and the slot / copy logic of run_quick.py. 2 s."""
import argparse, hashlib, json, os, shutil, sys, tempfile
from pathlib import Path
sys.dont_write_bytecode = True
H = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [H, H + "/../tools", H + "/../board/tests", H + "/../board/fpga"]
import link_turbo_quick as Q, test_fast_offline as F, run_quick as R
D = Path(tempfile.mkdtemp()); Q.T.WORK = D / "work"; Q.CACHE = D / "cache"; Q.T.WORK.mkdir(); made = []
class Fpga:
    def max_payload(s, mcs): return 1409
    def make(s, p, mcs, d): d.mkdir(parents=True, exist_ok=True); made.append(len(p)); (d / "tx_iq.bin").write_bytes(b"".join(p)); (d / "packets.csv").write_text("%d" % len(p))
class Radio:
    sets = {}
    def call(s, w, d): s.sets[str(d)] = ((d / "tx_iq.bin").read_bytes(), int((d / "packets.csv").read_text())); return ["loaded", str(s.sets[str(d)][1]), "0.01"]
a = argparse.Namespace(cache="k1", mcs=7, spare=.3, reserve=.12); aes = F.Aes(); f = D / "x.png"; f.write_bytes(os.urandom(50000))
one = Q.make_item(a, Radio(), Fpga(), 3, str(f), aes); iq = Radio.sets.pop(str(one.dir)); assert not list(one.dir.iterdir())
two = Q.make_item(a, Radio(), Fpga(), 3, str(f), aes); assert len(made) == 1 and two.times["cached"] and Radio.sets[str(two.dir)] == iq and two.pk == one.pk and two.key == one.key and not list(two.dir.iterdir())
Q.make_item(a, Radio(), Fpga(), 4, str(f), aes); assert len(made) == 2, "another slot needs other packets"
e = next((Q.CACHE / "k1").glob("*.3.png")); (e / "packets.csv").write_text("5")
try: Q.cached_item(Radio(), 3, e); raise AssertionError
except ValueError as x: print("damaged entry noticed:", x)
(e / "item").unlink(); Q.make_item(a, Radio(), Fpga(), 3, str(f), aes); assert len(made) == 3, "an incomplete entry is made again"
Q.LIMIT = 1; Q.make_item(a, Radio(), Fpga(), 5, str(f), aes); assert len(list((Q.CACHE / "k1").iterdir())) == 1, "limit"
a.cache = ""; Q.make_item(a, Radio(), Fpga(), 6, str(f), aes); assert len(made) == 5
# ---------- laptop
class Tx:
    role = "tx"; puts = []
    def put_big(s, path, data, part): s.puts.append(path)
    def alive(s): return True
class Log:
    out = ["  0.1 READY tx"]
    def lines(s, t=0): r, s.out = s.out, []; return r
files = []
for i in range(4): p = D / ("f%d.png" % i); p.write_bytes(os.urandom(2000 + i)); files.append(str(p))
md = [hashlib.md5(open(x, "rb").read()).hexdigest() for x in files]
q = R.Quick.__new__(R.Quick); q.items, q.tx, q.logs, cmds = {}, Tx(), dict(tx=Log()), []; q.cached, q.here = {md[2] + ".0.png"}, {(md[1], md[1][:8] + ".png")}
def command(text): cmds.append(text); q.logs["tx"].out.append("0.2 LOADED " + json.dumps(dict(slot=int(text.split()[1]), bytes=1, total=.1)))
q.command = command
s = q.load_many(files[:3], start=True); assert len(set(s)) == 3 and s[2] == 0, s
assert [c.split()[0] for c in cmds] == ["load", "load", "cached"] and Tx.puts == ["/dev/shm/link_in/%s.png" % md[0][:8]], (cmds, Tx.puts)
assert q.load_many([files[1], files[3]])[0] == s[1] and len(cmds) == 4 and len(q.items) == 4
q.command = lambda t: q.logs["tx"].out.append("0.3 FAILED load: no"); p = D / "g.png"; p.write_bytes(b"g" * 99)
try: q.load(str(p)); raise AssertionError
except RuntimeError as x: print("failure is reported:", x)
assert len(q.items) == 4; shutil.rmtree(str(D)); print("RESULT: PASS")
