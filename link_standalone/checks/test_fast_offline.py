#!/usr/bin/env python3
"""link_fast.py's protocol on the laptop: real TX and RX code, faked radio + FPGA that lose packets. About 20 s."""
import argparse, hashlib, os, queue, shutil, sys, threading, time
from pathlib import Path
import numpy as np
H = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(H / "../board/tests"), str(H / "../board/fpga")]
import link, link_fast as L
import pynq_tx
STORE, LOCK = {}, threading.Lock()

class Air:
    def __init__(s): s.q = {"tx": queue.Queue(), "rx": queue.Queue()}
class Fpga:
    def __init__(s, side): s.side = side
    def max_payload(s, mcs): return pynq_tx.max_chunk(mcs) + pynq_tx.HDR - 24
    def make(s, payloads, mcs, out):
        assert all(len(p) <= s.max_payload(mcs) for p in payloads), "payload too long for MCS%d" % mcs
        STORE[(s.side, str(out))] = list(payloads)
    def decode(s, seg): return seg[0], len(seg[0]), 0
class Radio:
    def __init__(s, side, air, loss, rng): s.side, s.air, s.loss, s.rng, s.other = side, air, loss, rng, "rx" if side == "tx" else "tx"
    def call(s, *w): return w
    def send(s, folder, interval, which):
        p = STORE[(s.side, str(folder))]; p = p if which is None else [p[i] for i in which]
        k = [x for x in p if s.rng.random() >= s.loss]
        for i in range(0, len(k), 20): s.air.q[s.other].put((k[i:i + 20], 0, 1, 1.0, i + 20 >= len(k)))
        return len(p), 0.0, 0.0
    def listen(s, timeout, more=True):
        try: return s.air.q[s.side].get(timeout=timeout)
        except queue.Empty: return None

sys.path.insert(0, "/home/ahmed/Graduation Project 2/AES_Military_Demo_New/image_test")
import aes_ctr_model as M
class Aes:                                           # software model with link_fast.Aes's seal/open
    limit = 2 << 20
    class e:
        @staticmethod
        def crypt(d, iv): return M.ctr_crypt(d, iv, M.session_key()), 0.0
    m = M
    seal, open = L.Aes.seal, L.Aes.open
def run(size, loss, seed, mcs=4, aes=None):
    rng = np.random.default_rng(seed); air = Air(); tmp = Path("/tmp/link_fast_%d" % os.getpid()); shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir()
    f = tmp / "in.bin"; f.write_bytes(rng.integers(0, 256, size, dtype=np.uint8).tobytes()); STORE.clear()
    a = argparse.Namespace(mcs=mcs, fb_mcs=0, fb_copies=4, spare=0.12, interval=1.5, min_bursts=6, rounds=40, fb_timeout=0.4, wait=1.0, out_dir=str(tmp / "out"))
    lines = []; L.log = lambda *t: lines.append(" ".join(map(str, t)))
    r = threading.Thread(target=L.run_rx, args=(a, Radio("rx", air, loss, np.random.default_rng(seed + 1)), Fpga("rx"), aes, True)); r.start()
    ok = L.send_file(a, Radio("tx", air, loss, rng), Fpga("tx"), str(f), aes); r.join()
    got = tmp / "out/received.bin"
    if aes: assert (tmp / "out/over_the_air.bin").read_bytes()[32:] != f.read_bytes() and any("decrypted" in x for x in lines)
    same = got.exists() and got.read_bytes() == f.read_bytes(); shutil.rmtree(tmp)
    return ok and same, max([int(l.split("round ")[1].split(":")[0]) for l in lines if "round " in l and "packets," in l] or [0])

def main():
    bad = 0
    for size, loss, mcs in ((67476, 0, 4), (67476, .03, 4), (67476, .05, 4), (67476, .3, 4), (67476, .6, 4), (1, .3, 4), (900000, .04, 7), (900000, .3, 7)):
        res = [run(size, loss, 10 * s, mcs) for s in range(4 if size < 100000 else 1)]
        good = all(x[0] for x in res); bad += not good
        print("%-5s %7d bytes, MCS%d, %2.0f %% loss: file identical %d/%d, rounds %s" % ("PASS" if good else "FAIL", size, mcs, loss * 100, sum(x[0] for x in res), len(res), [x[1] for x in res]), flush=True)
    for size, loss in ((20000, 0.03), (20000, 0.3)):
        good = run(size, loss, 77, 4, Aes())[0]; bad += not good
        print("%-5s %7d bytes encrypted (AES-CTR software model), %2.0f %% loss" % ("PASS" if good else "FAIL", size, loss * 100))
    print("RESULT:", "PASS" if not bad else "FAIL"); sys.exit(bool(bad))


if __name__ == "__main__":
    main()
