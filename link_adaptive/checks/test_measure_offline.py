#!/usr/bin/env python3
"""measure_adaptive.py against made-up receptions: blocks with different MCS, SNR, frequency offset, lost packets, bit errors, a repeated
round and a train of which nothing was readable are known exactly. Also: a prepared file comes back unchanged from the cache. 15 s."""
import pickle, shutil, sys, tempfile, time
from pathlib import Path
import numpy as np
sys.dont_write_bytecode = True
H = Path(__file__).resolve().parent; sys.path[:0] = [str(H), str(H / "../board/tests"), str(H / "../board/fpga")]
import channel as C, link_adaptive as A, measure as M, measure_adaptive as MA, pynq_tx
PAYS = [pynq_tx.max_chunk(m) + pynq_tx.HDR - 24 - A.H_DATA.size for m in range(8)]; bad = 0


def samples(rng, count, mcs, snr_db, cfo, shift, pre=2048):
    """a train as the receiver cuts it out: PRE samples, then a block of 256 in which the first packet begins"""
    ref, n = M.reference(), pre + 256 + (count - 1) * 5000 + 4200 + pre; x = np.zeros(n, complex); ln = M.samples_of(24 + A.H_DATA.size + PAYS[mcs], mcs)
    for i in range(count):
        b = (rng.normal(size=ln) + 1j * rng.normal(size=ln)) / 2 ** .5; b[160:192], b[192:256], b[256:320] = ref[32:], ref, ref; at = pre + shift + i * 5000; x[at:at + ln] += b
    x *= 30 * np.exp(2j * np.pi * cfo / 5e6 * np.arange(n)); s = 30 * (64 / 52) ** .5 / 10 ** (snr_db / 20); x += s * (rng.normal(size=n) + 1j * rng.normal(size=n)) / 2 ** .5
    r = np.empty(2 * n, np.int8); r[0::2], r[1::2] = np.clip(np.round(x.real), -127, 127), np.clip(np.round(x.imag), -127, 127); return r


for seed in (1, 2, 3):
    rng = np.random.default_rng(seed); d = Path(tempfile.mkdtemp(prefix="measure_")); blobs, trains, tape, at, want = {}, [], [], 0, dict(sent=0, got=0, damaged=0, flips=0, bits=0, points=0, lost=0)
    for slot, size in enumerate((67476, 150000, 40)):
        data = rng.integers(0, 256, size, dtype=np.uint8).tobytes(); (d / ("received_%d.png" % slot)).write_bytes(data); blobs[slot] = A.L.SEALED + bytes(12) + rng.integers(0, 256, 32 + size, dtype=np.uint8).tobytes()
        off, no = 0, 0
        while off < len(blobs[slot]):
            mcs = (7, 4, 5)[(no + slot) % 3]; pay = PAYS[mcs]; k = min(58, -(-(len(blobs[slot]) - off) // pay)); first = k + (6 if k > 40 else 3)
            t = dict(slot=slot, no=no, k=k, first=first, off=off, pay=pay); true = MA.true_packets(blobs[slot], t, list(range(first))); want["sent"] += first
            def add(info, numbers, drop, broken=()):
                global at
                x = samples(rng, len(numbers), mcs, 24, 2500, int(rng.integers(0, 256))); n = len(x) // 2; tape.append(x); start = 7_000_000 + len(trains) * 700_000
                trains.append(dict(info, got=[q for i, q in enumerate(numbers) if i not in drop], broken=list(broken), start=start, end=start + n, at=at, level=-13.)); at += n; want["points"] += len(numbers); want["lost"] += len(drop)
            numbers = list(range(first)) * max(1, -(-6 // first))
            if slot == 1 and no == 1:                            # nothing readable, then the same block again
                add({}, numbers, set(range(first))); add(t, numbers, set())
            else:
                lose = [int(q) for q in rng.choice(first, 8 if slot == 1 and no == 0 else 3 if first > 20 else 0, replace=False)]; broken = [b"short"]
                for q in lose[:2]:
                    b = np.unpackbits(true[q]); f = rng.choice(len(b), 50, replace=False); b[f] ^= 1; broken.append(bytes(rng.integers(0, 256, A.H_DATA.size, dtype=np.uint8)) + np.packbits(b).tobytes()); want["flips"] += 50; want["damaged"] += 1
                want["bits"] += 8 * pay * (first - len(lose) + len(lose[:2]))
                want["got"] += first - len(lose); add(t, numbers, set(lose), broken)
                if slot == 1 and no == 0: add(t, list(range(first, first + 7)), {2})      # second round: more parity
            off += k * pay; no += 1
    job = dict(trains=trains, calls=2, blobs=blobs, pays=PAYS, header=A.H_DATA.size, interval=1.0, rate=5e6, freq=2437e6, min_bursts=6, out_dir=str(d), pre=2048)
    t0 = time.time(); r = MA.measure(pickle.loads(pickle.dumps(job)), [0, 1, 2], np.concatenate(tape)); t0 = time.time() - t0; p = r["points"]; s = [q[1] for q in p]
    ok = (abs(np.median(s) - 24) < .7 and min(s) > 19 and abs(r["cfo"] - 2500) < 100 and len(p) == want["points"] and sum(q[2] == 0 for q in p) == want["lost"] and r["first_sent"] == want["sent"] and r["first_got"] == want["got"]
          and r["first_damaged"] == want["damaged"] and abs(r["ber_received"] / (want["flips"] / want["bits"]) - 1) < 1e-9 and set(r["used"]) == {"4", "5", "7"} and r["freq"] == 2437e6 and 0 < r["ber_first"] < .3
          and all(f["entropy_file"] > (7.9 if f["blob"] > 1000 else 3) and abs(f["changed"] - .5) < .15 and 0 < f["got_data"] <= f["data"] for f in r["files"]))
    bad += not ok; shutil.rmtree(str(d))
    print("%-5s SNR %.1f dB (true 24), lowest %.1f, offset %.0f Hz (true 2500), %d points, first round %d sent %d good %d damaged (true %d %d %d), blocks per MCS %s, %.1f s" % ("PASS" if ok else "FAIL", np.median(s), min(s), r["cfo"], len(p),
          r["first_sent"], r["first_got"], r["first_damaged"], want["sent"], want["got"], want["damaged"], r["used"], t0))

d = Path(tempfile.mkdtemp(prefix="cache_"))                       # cache: same packets, not made again; another MCS or another file: made again
try:
    l = C.Link(d, C.Channel(loss=63.4)); l.tx.command("probe"); (d / "a.bin").write_bytes(np.random.default_rng(1).integers(0, 256, 200000, dtype=np.uint8).tobytes()); f = d / "a.bin"
    def load(slot=0): n = l.tx.fpga.made; l.tx.command("load %d %s" % (slot, f)); return l.tx.fpga.made - n, l.json("LOADED")[-1]["cached"], list(l.tr.loaded[str(A.WORK / ("set%d" % slot))])
    a, b = load(), load(); l.tx.command("mode 4"); c = load(); f.write_bytes(b"x" * 5000); e = load(); again = load(1); l.tx.command("send 0,1"); time.sleep(.2)
    ok = a[0] > 100 and not a[1] and b == (0, True, a[2]) and c[0] > 100 and not c[1] and e[0] > 0 and not e[1] and not again[1] and len(l.json("TIMES")) == 1 and (d / "out/received_1.bin").read_bytes() == b"x" * 5000
    bad += not ok; print("%-5s cache: %d packets made, second time %d; other MCS %d, other file %d" % ("PASS" if ok else "FAIL", a[0], b[0], c[0], e[0])); l.close()
finally: shutil.rmtree(str(d), ignore_errors=True)
print("RESULT:", "FAIL" if bad else "PASS"); sys.exit(bool(bad))
