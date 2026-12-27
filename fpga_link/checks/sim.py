#!/usr/bin/env python3
"""SIMULATION of prepare / send / stop on the laptop: the real link_turbo.py protocol code (packets, parity, ACK, repair,
MD5) and demo.py, but a software radio that loses 5 % of the packets, 30 x slower than real, and AES in software.
No board, no USRP, no FPGA: it says nothing about the real speed.   sim.py prepare [images] | send [images] | stop"""
import argparse, os, sys, threading, time
from pathlib import Path
sys.dont_write_bytecode = True
H = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [H, H + "/../tools"]
import demo
RUN = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
DIR = Path("/tmp/fpga_link_sim"); LIVE = DIR / "live.log"
demo.SOCK, demo.LOG, demo.__file__ = os.path.join(RUN, "fpga_link_sim.sock"), str(DIR / "service.log"), os.path.abspath(__file__)
LOSS, SLOW = 0.05, 30
RED, GREEN, BLUE, YELLOW, BOLD, END = ("\033[%sm" % c for c in ("1;31", "1;32", "1;36", "1;33", "1", "0"))


def serve(args):
    import json, numpy as np, test_turbo_offline as T, test_fast_offline as F
    U = T.U; live = open(LIVE, "a", buffering=1, encoding="utf8"); t0 = [time.time()]; times, ev = {}, threading.Condition(); U.WORK = DIR / "work"; U.WORK.mkdir(exist_ok=True)
    def write(side, text):
        live.write("%6.2f s  %s[%s]%s %s\n" % (time.time() - t0[0], BLUE if side == "TX" else YELLOW, side, END, text))
    def log(*t):
        s = " ".join(map(str, t)); side = "RX" if threading.current_thread().name == "rx" else "TX"
        if s.startswith("TIMES"):
            with ev: times[side] = json.loads(s[6:]); ev.notify_all()
            return
        write(side, (GREEN + s + END) if s.startswith(("DONE", "COMPLETE", "READY")) else s)
    U.log = log
    class Radio(T.Radio):
        def send(s, interval, copies, what):
            p = [x for d, i in what for x in (s.sets[str(d)] if i is None else [s.sets[str(d)][j] for j in i])] * copies; me = s.side.upper(); t = time.time()
            for i in range(0, len(p), 20):
                part = p[i:i + 20]; keep = [s.rng.random() >= s.loss for _ in part]
                time.sleep(len(part) * interval * 1e-3 * SLOW)
                write(me, "~~~> packets %3d-%3d  %s" % (i + 1, i + len(part), "".join(GREEN + "#" if k else RED + "x" for k in keep) + END + (RED + "   lost: %d" % keep.count(False) + END if not all(keep) else "")))
                s.air["rx" if s.side == "tx" else "tx"].put(([x for x, k in zip(part, keep) if k], 0, 1, 1.0, i + 20 >= len(p), t))
            return len(p), time.time() - t, 0.0
    class Board:
        def __init__(s, role): s.role = role
        def alive(s): return True
    class Sim:
        def __init__(s, extra, aes):
            t = time.time(); s.tx, s.rx, s.items, s.made = Board("tx"), Board("rx"), {}, {}; air = dict(tx=T.queue.Queue(), rx=T.queue.Queue())
            s.a = argparse.Namespace(mcs=7, fb_mcs=0, fb_copies=4, spare=.3, reserve=.12, interval=1.0, min_bursts=6, rounds=20, fb_timeout=6., wait=600., piece_ms=15, debug=False, measure=False, out_dir=str(DIR / "rx_out"))
            print("  SIMULATED TX and RX boards, %d %% of the packets get lost, %d x slow motion" % (LOSS * 100, SLOW), flush=True)
            s.radio = Radio("tx", air, LOSS, np.random.default_rng()); s.fpga, s.aes = T.Fpga("tx"), F.Aes()
            s.job = 0; U.make_calls(s.a, s.radio, s.fpga)
            threading.Thread(target=U.run_rx, args=(s.a, Radio("rx", air, LOSS, np.random.default_rng()), T.Fpga("rx"), F.Aes()), name="rx", daemon=True).start()
            time.sleep(0.5); s.setup_time = time.time() - t
        def load(s, image):
            for k, x in s.items.items():
                if x["image"] == image: return k
            k = len(s.items); s.made[k] = x = U.Item(s.a, s.radio, s.fpga, k, image, s.aes); s.items[k] = dict(image=image, times=x.times, upload=0.); return k
        def send(s, slots, fetch=True):
            times.clear(); s.job = (s.job + 1) % U.JOBS; t0[0] = time.time(); live.write("\n" + BOLD + "=== %s ===" % ", ".join(os.path.basename(s.items[k]["image"]) for k in slots) + END + "\n")
            if not U.send_items(s.a, s.radio, s.fpga, [s.made[k] for k in slots], s.job): raise RuntimeError("not delivered")
            with ev: ev.wait_for(lambda: len(times) == 2, 10)
            fs, by = [], {f["slot"]: f for f in times["RX"]["files"]}
            for k in slots:
                i = s.items[k]["image"]; got = Path(by[k]["path"]).read_bytes(); path = DIR / ("received_%s_%d%s" % (time.strftime("%H%M%S"), k, os.path.splitext(i)[1].lower() or ".bin")); path.write_bytes(got)
                fs.append(dict(by[k], image=i, path=str(path), same=got == Path(i).read_bytes()))
            return dict(files=fs, same=all(f["same"] for f in fs), tx=times["TX"], rx=times["RX"], download=0., confirm=0.)
        def measure(s, slots): return None
        def on_air_bytes(s, slot=0): return (DIR / ("rx_out/over_the_air_%d.bin" % slot)).read_bytes()[:12000]
        def close(s): write("TX", "stopped")
    demo.NOTE = "SIMULATION on the laptop, %d x slow motion: no boards, times are not real" % SLOW
    demo.RESULTS = str(DIR / "results")
    demo.serve(args, Sim)


if __name__ == "__main__":
    cmd, rest = sys.argv[1], sys.argv[2:]
    if cmd == "serve":
        serve(rest)
    DIR.mkdir(exist_ok=True); LIVE.touch()
    print(RED + "SIMULATION: no boards, the times are not real" + END)
    if cmd == "stop":
        print("stopped" if demo.ask(dict(op="stop"), 40) else "nothing was running")
    else:
        sys.exit(dict(prepare=demo.prepare, send=demo.send)[cmd](rest))
