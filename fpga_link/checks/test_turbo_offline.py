#!/usr/bin/env python3
"""link_turbo.py on the laptop: C helpers against fec.py, and the real TX / RX code over a faked radio + FPGA that lose
packets and answers. About 15 s."""
import argparse, json, queue, shutil, sys, threading, time
from pathlib import Path
import numpy as np
sys.dont_write_bytecode = True
H = Path(__file__).resolve().parent
sys.path[:0] = [str(H), str(H / "../board/tests"), str(H / "../board/fpga")]
import fec, fastops, link_turbo as U, pynq_tx
import test_fast_offline as F                                    # its software AES
STORE = {}


class Fpga:
    def __init__(s, side): s.side = side
    def max_payload(s, mcs): return pynq_tx.max_chunk(mcs) + pynq_tx.HDR - 24
    def make(s, payloads, mcs, out):
        assert all(len(p) <= s.max_payload(mcs) for p in payloads), "payload too long for MCS%d" % mcs
        Path(out).mkdir(parents=True, exist_ok=True); STORE[(s.side, str(out))] = list(payloads)
    def decode(s, seg): return seg[0], len(seg[0]) or seg[1], 0 if seg[0] else seg[1]


class Radio:
    def __init__(s, side, air, loss, rng, mute=0, dead=(), garble=(), no_hello=()):
        s.side, s.air, s.loss, s.rng, s.mute, s.sets, s.sent, s.dead, s.garble, s.no_hello = side, air, loss, rng, mute, {}, 0, dead, garble, no_hello
    def call(s, *w):
        if w[0] == "load": s.sets[str(w[1])] = STORE[(s.side, str(w[1]))]
    def send(s, interval, copies, what):
        p = [x for d, i in what for x in (s.sets[str(d)] if i is None else [s.sets[str(d)][j] for j in i])] * copies
        s.sent += 1
        if s.sent <= s.mute or s.sent in s.dead: return len(p), 0.0, 0.0       # lost completely: nothing arrives
        if s.sent in s.garble:                                   # heard, but every checksum is wrong
            s.air["rx"].put(([], len(p), 1, 1.0, True, time.time())); return len(p), 0.0, 0.0
        if s.sent in s.no_hello: p = [x for x in p if x[:2] != U.HELLO]
        k = [x for x in p if s.rng.random() >= s.loss]; q = s.air["rx" if s.side == "tx" else "tx"]
        for i in range(0, max(len(k), 1), 10): q.put((k[i:i + 10], 0, 1, 1.0, i + 10 >= len(k), time.time()))
        return len(p), 0.0, 0.0
    def listen(s, timeout, piece):
        try: return s.air[s.side].get(timeout=timeout)
        except queue.Empty: return None


def job(sizes, loss, seed, mcs=7, aes=None, repeat=1, mute_rx=0, **tx_kw):
    rng = np.random.default_rng(seed); air = dict(tx=queue.Queue(), rx=queue.Queue()); STORE.clear()
    U.WORK = tmp = Path("/tmp/_turbo"); shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir()
    a = argparse.Namespace(mcs=mcs, fb_mcs=0, fb_copies=4, spare=.15, reserve=.12, interval=1.5, min_bursts=6, rounds=40, fb_timeout=.15, wait=.8, piece_ms=15, out_dir=str(tmp / "out"), debug=False, measure=False)
    lines = []; U.log = lambda *t: lines.append(" ".join(map(str, t)))
    r = threading.Thread(target=U.run_rx, args=(a, Radio("rx", air, loss, np.random.default_rng(seed + 1), mute_rx), Fpga("rx"), aes, True)); r.start()
    tx, fp, items = Radio("tx", air, loss, rng, **tx_kw), Fpga("tx"), []
    U.make_calls(a, tx, fp)
    for i, n in enumerate(sizes):
        f = tmp / ("in%d.bin" % i); f.write_bytes(rng.integers(0, 256, n, dtype=np.uint8).tobytes()); items.append(U.Item(a, tx, fp, i, str(f), aes))
    ok = True
    for no in range(repeat):
        for x in (tmp / "out").glob("received*"): x.unlink()
        ok = U.send_items(a, tx, fp, items, no % U.JOBS) and ok
        ok = ok and all((tmp / ("out/received_%d.bin" % i)).read_bytes() == (tmp / ("in%d.bin" % i)).read_bytes() for i in range(len(sizes)))
    r.join(); shutil.rmtree(tmp)
    times = [json.loads(x[6:]) for x in lines if x.startswith("TIMES") and "rounds" in x]
    done = [json.loads(x[6:]) for x in lines if x.startswith("TIMES") and "files" in x and "rounds" not in x]
    return ok and len(times) == repeat and all(len(d["files"]) == len(sizes) for d in done) and len(done) >= repeat, [t["rounds"] for t in times]


def main():
    bad, rng = 0, np.random.default_rng(3)
    for k, m, n in ((1, 3, 9), (54, 12, 1395), (200, 55, 813)):
        d = rng.integers(0, 256, (k, n), dtype=np.uint8); p = fastops.parity(d, m); same = (p == fec.parity(d, m)).all()
        keep = sorted(rng.choice(k + m, k, replace=False)); got = {int(i): (d[i] if i < k else p[i - k]) for i in keep}
        good = same and (fastops.recover(got, k, n) == d).all(); bad += not good
        print("%-5s C erasure code = fec.py, K %d, M %d, %d packets lost" % ("PASS" if good else "FAIL", k, m, sum(i >= k for i in keep)))
    S = F.Aes()
    for name, kw in (("1 image, no loss", dict(sizes=[67476], loss=0)), ("1 image, 5 %", dict(sizes=[67476], loss=.05)), ("1 image, 30 %", dict(sizes=[67476], loss=.3)),
                     ("1 image, 60 %", dict(sizes=[67476], loss=.6)), ("1 byte, 30 %", dict(sizes=[1], loss=.3)), ("same image 5 times, 10 %", dict(sizes=[67476], loss=.1, repeat=5)),
                     ("8 images, 5 %", dict(sizes=[67476, 3517, 20000, 1, 40000, 67476, 9999, 30000], loss=.05)), ("8 images, 30 %, twice", dict(sizes=[67476] * 8, loss=.3, repeat=2)),
                     ("40 small files, 10 %", dict(sizes=[900] * 40, loss=.1)), ("900 kB, 10 %", dict(sizes=[900000], loss=.1)), ("first answer lost", dict(sizes=[67476], loss=0, mute_rx=1)),
                     ("first 4 answers lost", dict(sizes=[67476, 5000], loss=.05, mute_rx=4)), ("2nd send of the image lost", dict(sizes=[67476], loss=0, repeat=3, dead=(2,))),
                     ("2nd send unreadable", dict(sizes=[67476], loss=0, repeat=3, garble=(2,))), ("hellos lost, same image", dict(sizes=[67476], loss=0, repeat=3, no_hello=(2,))),
                     ("lost + no hello + 10 %", dict(sizes=[67476, 5000], loss=.1, repeat=6, dead=(3,), garble=(5, 6), no_hello=(2, 8))),
                     ("encrypted, 2 images, 10 %", dict(sizes=[20000, 3000], loss=.1, aes=S))):
        res = [job(seed=100 * s + 1, **kw) for s in range(2)]; good = all(x[0] for x in res); bad += not good
        print("%-5s %-26s rounds %s" % ("PASS" if good else "FAIL", name, [x[1] for x in res]), flush=True)
    print("RESULT:", "PASS" if not bad else "FAIL"); sys.exit(bool(bad))


if __name__ == "__main__":
    main()
