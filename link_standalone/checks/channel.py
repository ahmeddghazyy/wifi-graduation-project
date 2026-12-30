"""A made-up radio channel around the real transmitter / receiver code of link_adaptive.py: distance, gains, clipping, noise, packet loss
that depends on SNR and MCS, interference, breaks. No board, no USRP: it checks the logic, not the real radio performance."""
import argparse, math, queue, sys, threading, time
from pathlib import Path
import numpy as np
sys.dont_write_bytecode = True
H = Path(__file__).resolve().parent
sys.path[:0] = [str(H), str(H / "../board/tests"), str(H / "../board/fpga")]
import link_adaptive as A, pynq_tx


class Channel:
    """level at the receiver = tx gain + rx gain - loss (dBFS). snr = level above noise, at most `best`; clipping spoils it for dense constellations."""
    # the simulated receiver's real needs, NOT the table of class Rate: the program has to find the difference by itself
    NEED = np.array([4., 7., 10.5, 14.5, 18.5, 23., 25., 27.])

    def __init__(s, loss=37.0, seed=1, best=35.0, offset=0.0, burst=0.0, wrong=0.0, script=()):
        s.loss, s.rng, s.best, s.offset, s.burst, s.script, s.sent, s.down, s.lock = loss, np.random.default_rng(seed), best, offset, burst, list(script), 0, False, threading.Lock()
        s.wrong = wrong                                           # share of trains whose SNR reading is nonsense (foreign WiFi)
        s.q, s.sets, s.time, s.pos = dict(tx=queue.Queue(), rx=queue.Queue()), {}, 0.0, 0

    def step(s):
        """script: [(after this many data trains, function(channel))]"""
        s.sent += 1
        while s.script and s.sent > s.script[0][0]: s.script.pop(0)[1](s)


class Seg(tuple): pass


class Fpga:
    fc, mode = 0, None
    def __init__(s, side, ch): s.side, s.ch, s.made = side, ch, 0
    def max_payload(s, mcs): return pynq_tx.max_chunk(mcs) + pynq_tx.HDR - 24
    def make(s, payloads, mcs, folder):
        assert payloads and all(len(p) <= s.max_payload(mcs) for p in payloads), "too long for MCS%d" % mcs
        folder.mkdir(parents=True, exist_ok=True); s.ch.sets[(s.side, str(folder))] = [(mcs, p) for p in payloads]; s.made += len(payloads); s.ch.time += .0026 * len(payloads)
    def decode(s, seg):
        if s.side == "rx": s.broken += seg.broken
        return seg.payloads, seg.seen, seg.seen - len(seg.payloads)
    broken = []


class Radio:
    LOW, HIGH = 0.0, 31.5
    def __init__(s, side, ch, rx_gain=18.9, tx_gain=31.5): s.side, s.ch, s.g, s.loaded, s.cmd = side, ch, dict(rx=rx_gain, tx=tx_gain), {}, []
    def agc(s): return A.Agc(s.g["rx"], s.LOW, s.HIGH, s.g["tx"], s.LOW, s.HIGH)
    def gain(s, side, db): assert s.LOW <= db <= s.HIGH, db; s.g[side] = db; return db
    def noise(s, ms): return dict(quiet=14., mean=20., busy=.0)
    def freq(s, hz): s.hz = hz; return hz
    def scan(s, ms, channels): return [dict(mhz=s.freq(f) / 1e6, **s.noise(ms)) for f in channels]
    def receiving(s, on): s.on = on
    rate, hz, PRE, on = 5e6, 2.4e9, 2048, True
    def call(s, w, folder): s.loaded[str(folder)] = p = s.ch.sets[(s.side, str(folder))]; return "loaded", str(len(p))
    def send(s, interval, copies, what):
        ch, other = s.ch, s.peer; assert s.on, "sending while the receiver is switched off"
        p = [x for d, i in what for x in (s.loaded[str(d)] if i is None else [s.loaded[str(d)][j] for j in i])] * copies
        if s.side == "tx" and p[0][1][:2] == A.DATA: ch.step()
        ch.time += len(p) * 1e-3 + (.080 / 2)
        level = s.g["tx"] + other.g["rx"] - ch.loss; true = level
        snr = min(ch.best, level + 70)                            # noise floor -70 dBFS + receiver noise that does not follow the gain
        level = -3.2 + (level + 3.2) * .3 if level > -3.2 else level; clip = max(0., (true + 8) * .01)
        if ch.down or true < -35: return len(p), len(p) * 1e-3, 0.  # below the detector's threshold: nothing is noticed
        eff = snr - ch.offset - max(0., true + 9) * 2.2             # clipping: distortion
        hit = (ch.rng.random(len(p)) < ch.burst)
        good = [not h and ch.rng.random() > 1 / (1 + math.exp((eff - ch.NEED[m]) * 1.6)) for (m, q), h in zip(p, hit)]
        ok = [q for (m, q), g in zip(p, good) if g]; lost = [q for (m, q), g in zip(p, good) if not g][:3]      # some lost ones arrive damaged
        lost = [q[:60] + bytes([q[60] ^ 7]) + q[61:] for q in lost if len(q) > 100]
        s.last = snr; nonsense = ch.rng.random() < ch.wrong
        n = max(1, len(p) // 15 + (len(p) % 15 > 0)); rate = len(ok) / len(p); at = 0
        for i in range(n):
            part, p0 = p[i * 15:(i + 1) * 15], ch.pos; ch.pos = p1 = p0 + len(part) * 5000 + (4096 if i == n - 1 else 0); seg = Seg(("ring", p0, p1, 10 ** (level / 20) * 127 * 256 / 1.77, i == n - 1, time.time()))
            e = int(round(len(ok) * (i + 1) / n)); seg.payloads, at, seg.seen = ok[at:e], e, len(part); seg.snr = [-8. if nonsense else snr + ch.rng.normal(0, .7)] * 2; seg.clip = clip
            seg.payloads, seg.broken = seg.payloads[:], lost if i == 0 else []; seg.seen = max(seg.seen, len(seg.payloads)); ch.q[other.side].put(seg)
        return len(p), len(p) * 1e-3, 0.
    def sense(s, seg, bursts=2): return list(seg.snr), seg.clip
    def listen(s, timeout, piece):
        try: return s.ch.q[s.side].get(timeout=min(timeout, .06 if s.side == "tx" else .05))
        except queue.Empty: return None


def args(**k): return argparse.Namespace(**dict(dict(mode="auto", interval=1.0, min_bursts=6, fb_copies=6, fb_timeout=.06, patience=6.0, piece_ms=8, measure=0, out_dir="", freq=2.4e9, rate=5e6), **k))


class Link:
    """Both sides running, the receiver in its own thread."""
    def __init__(s, tmp, ch, aes=None, rx_gain=18.9, log=None, **k):
        s.lines, s.ch, s.stop = [], ch, False; s.tmp = tmp; A.WORK = tmp / "work"; A.WORK.mkdir(parents=True, exist_ok=True); A.CACHE = tmp / "cache"; s.t0 = time.time()
        def add(*t):
            x = " ".join(map(str, t)); s.lines.append(("RX " if threading.current_thread().name == "rx" else "TX ") + x)
            if log: log(s.lines[-1])
        A.log = add; s.a = args(out_dir=str(tmp / "out"), **k)
        s.tr, s.rr = Radio("tx", ch), Radio("rx", ch, rx_gain); s.tr.peer, s.rr.peer = s.rr, s.tr
        s.rx = A.Receiver(s.a, s.rr, Fpga("rx", ch), aes); s.th = threading.Thread(target=lambda: s.rx.run(lambda: s.stop), name="rx", daemon=True); s.th.start()
        s.tx = A.Transmitter(s.a, s.tr, Fpga("tx", ch), aes)
    def json(s, word, side="TX"):
        import json
        return [json.loads(x.split(word + " ", 1)[1]) for x in s.lines if x.startswith(side) and (" " + word + " ") in x]
    def close(s): s.stop = True; s.th.join(5)
