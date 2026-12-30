#!/usr/bin/env python3
"""The real protocol code of link_adaptive.py over the made-up channel of channel.py. About 40 s, only the CPU of this laptop."""
import os, shutil, sys, tempfile, time, traceback
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import channel as C, numpy as np
A = C.A


def run(name, sizes=(67476,), repeat=1, mode="auto", probe=True, aes=False, corrupt=False, expect=None, show=False, rx_gain=18.9, **ch):
    real_pack = A.link.pack_file; tmp = Path(tempfile.mkdtemp(prefix="adaptive_")); rng = np.random.default_rng(5); why = []
    try:
        if aes:
            import test_fast_offline as F
        c = C.Channel(**ch); l = C.Link(tmp, c, F.Aes() if aes else None, rx_gain, print if show else None, mode=mode)
        if probe: l.tx.command("probe")
        if corrupt:                                              # one bit changed after the MD5: nothing wrong may be reported complete
            def bad_pack(p): b, d = real_pack(p); return b[:500] + bytes([b[500] ^ 1]) + b[501:], d
            A.link.pack_file = bad_pack
        for i, n in enumerate(sizes):
            (tmp / ("in%d.bin" % i)).write_bytes(rng.integers(0, 256, n, dtype=np.uint8).tobytes()); l.tx.command("load %d %s" % (i, tmp / ("in%d.bin" % i)))
        for r in range(repeat):
            for f in (tmp / "out").glob("received*"): f.unlink()
            t, real = c.time, time.time(); l.tx.command("send " + ",".join(map(str, range(len(sizes))))); l.took = c.time - t
            if not corrupt:
                for i in range(len(sizes)):
                    p = tmp / ("out/received_%d.bin" % i)
                    if not p.exists() or p.read_bytes() != (tmp / ("in%d.bin" % i)).read_bytes(): why.append("send %d: file %d not identical" % (r + 1, i))
        time.sleep(.15); l.close(); ts = l.json("TIMES"); bad = [x for x in l.lines if "FAILED" in x]
        if corrupt: why += [] if bad and not ts else ["damage not noticed"]
        elif bad or len(ts) != repeat: why.append("%s %d of %d" % (bad, len(ts), repeat))
        rx = l.json("TIMES", "RX")
        if not corrupt and (len(rx) != repeat or any(len(x["files"]) != len(sizes) for x in rx)): why.append("RX reported %d sends" % len(rx))
        for t in ts:
            if any(x["k"] > 64 or x["sent"] > 64 for x in t["trace"]): why.append("more than 64 packets before a Block ACK")
        info = "%d BA %s" % (sum(t["rounds"] for t in ts), ts[-1]["use"]) + ", %.1f s estimated" % l.took if ts else str(bad)[:90]
        if expect and ts:
            r = expect(ts, l)
            if r: why.append(r)
        return name, why, info
    except Exception:
        return name, [traceback.format_exc()[-600:]], ""
    finally:
        A.link.pack_file = real_pack
        shutil.rmtree(tmp, ignore_errors=True)


def setloss(v): return lambda c: setattr(c, "loss", v)
def setbest(v): return lambda c: setattr(c, "best", float(v))
def down(v): return lambda c: setattr(c, "down", v)
def back_after(sec):
    import threading
    def f(c): c.down = True; threading.Timer(sec, down(False), (c,)).start()
    return f
def last(ts, l, n=5): return [x["mcs"] for x in ts[-1]["trace"][-n:]]


FOLDER = (67476, 69651, 70276, 52700, 68011, 55764, 43914, 79902, 73477, 72412, 1025087)
CASES = [  # loss: 63.4 dB = today's level (-13 dBFS with gains 18.9 + 31.5)
    dict(name="today's signal, 1 picture", loss=63.4), dict(name="today's signal, whole folder", loss=63.4, sizes=FOLDER, expect=lambda t, l: None if min(last(t, l)) >= 5 else "MCS too low: %s" % last(t, l)),
    dict(name="whole folder encrypted", loss=63.4, sizes=(67476, 200000), aes=True), dict(name="1 byte", loss=63.4, sizes=(1,)), dict(name="40 small files", loss=63.4, sizes=(900,) * 40),
    dict(name="same picture 5 times", loss=63.4, repeat=5),
    dict(name="8 dB too strong (30 Dec, morning)", loss=55.4, rx_gain=26.8, sizes=(200000,), expect=lambda t, l: None if min(last(t, l)) >= 5 else "stays slow %s" % last(t, l)),
    dict(name="35 dB too strong: power goes down", loss=28., sizes=(200000,), expect=lambda t, l: None if l.tr.g["tx"] < 25 and min(last(t, l)) >= 5 else "tx %.0f %s" % (l.tr.g["tx"], last(t, l))),
    dict(name="far: 25 dB weaker", loss=88., sizes=(200000,)), dict(name="very far: 36 dB weaker", loss=96.5, sizes=(20000,)),
    dict(name="low SNR 21 dB", best=21., loss=63.4, sizes=(200000,), expect=lambda t, l: None if 3 <= np.median(last(t, l)) <= 4 else "%s" % last(t, l)),
    dict(name="low SNR 6 dB", best=6., loss=63.4, sizes=(20000,)), dict(name="receiver 6 dB worse than the table", offset=9., loss=63.4, sizes=(400000,)),
    dict(name="interference hits 25 %", burst=.25, loss=63.4, sizes=(400000,)), dict(name="interference hits 60 %", burst=.6, loss=63.4, sizes=(67476,)),
    dict(name="walking away during the send", loss=63.4, sizes=(600000,), script=[(2, setloss(75)), (4, setloss(85)), (6, setloss(92))]),
    dict(name="walking away, SNR falls to 12 dB", loss=63.4, sizes=(600000,), script=[(2, setbest(27)), (4, setbest(22)), (6, setbest(17)), (8, setbest(12))], expect=lambda t, l: None if len(t[-1]["use"]) >= 4 else str(t[-1]["use"])),
    dict(name="SNR rises from 10 to 35 dB", loss=63.4, best=10., sizes=(600000,), script=[(3, setbest(18)), (6, setbest(25)), (9, setbest(35))], expect=lambda t, l: None if min(last(t, l, 3)) >= 5 else str(t[-1]["use"])),
    dict(name="coming close during the send", loss=92, sizes=(600000,), script=[(4, setloss(80)), (6, setloss(63)), (8, setloss(50))], expect=lambda t, l: None if min(last(t, l, 3)) >= 5 else "%s" % last(t, l)),
    dict(name="sudden 25 dB more loss", loss=63.4, sizes=(400000,), script=[(3, setloss(88))]), dict(name="break of 2 s", loss=63.4, sizes=(400000,), script=[(3, back_after(2.))]),
    dict(name="receiver gain completely wrong", loss=80., rx_gain=0.), dict(name="16-QAM mode", mode="16qam", loss=63.4, sizes=(300000,), expect=lambda t, l: None if set(t[-1]["use"]) <= {"MCS3", "MCS4"} else str(t[-1]["use"])),
    dict(name="16-QAM mode, SNR 15 dB: rate 1/2", mode="16qam", best=16., loss=63.4, sizes=(200000,), expect=lambda t, l: None if t[-1]["use"].get("MCS3", 0) > 2 else str(t[-1]["use"])),
    dict(name="16-QAM mode, 40 % hit", mode="16qam", burst=.4, loss=63.4, sizes=(200000,)), dict(name="fixed MCS5", mode="5", loss=63.4), dict(name="without probe", loss=63.4, probe=False, sizes=(200000,)),
    dict(name="40 % wrong SNR readings (30 Dec, 14:03)", loss=63.4, wrong=.4, sizes=(600000,), expect=lambda t, l: None if min(x["mcs"] for x in t[-1]["trace"]) >= 5 else str(t[-1]["use"])),
    dict(name="moved away and back during the send", loss=63.4, sizes=(900000,), script=[(4, lambda c: (setloss(76)(c), setbest(18)(c))), (12, lambda c: (setloss(63.4)(c), setbest(35)(c)))], expect=lambda t, l: None if min(last(t, l, 3)) >= 5 and min(x["mcs"] for x in t[-1]["trace"]) <= 4 else str(t[-1]["use"])),
    dict(name="damaged copy at the transmitter", loss=63.4, sizes=(20000,), corrupt=True)]


def one(i):
    k = dict(CASES[i[0]]); k["seed"] = i[1]; return run(**k)


if __name__ == "__main__":
    os.nice(15); pick = sys.argv[1] if len(sys.argv) > 1 else ""; bad = 0
    if pick: print(run(**dict(CASES[int(pick)], show=True))); sys.exit()
    with ProcessPoolExecutor(6) as ex:                            # 6 of 16 cores: the laptop stays usable
        jobs = [(i, s) for i in range(len(CASES)) for s in (1, 2, 3)]
        for j, (name, why, info) in zip(jobs, ex.map(one, jobs)):
            bad += bool(why); print("%-5s %2d.%d %-36s %s %s" % ("FAIL" if why else "PASS", j[0], j[1], name, info, why or ""), flush=True)
    print("RESULT:", "PASS" if not bad else "FAIL (%d)" % bad); sys.exit(bool(bad))
