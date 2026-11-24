#!/usr/bin/env python3
"""Record raw IQ from the RX USRP (receive only) to study lost frames offline.

Same radio settings as link_rx.py (5.18 GHz, 10 MS/s, TX/RX, LO 6 MHz below centre, gain 0.8).
File format: 16-bit I, 16-bit Q (sc16), 40 MB per second. A .json next to it keeps the settings.

  python3 record_iq.py --secs 100 --out /tmp/sweep.sc16
"""
import argparse
import json
import os
import shutil
import signal
import sys
import threading
import time

from gnuradio import blocks, gr, uhd

p = argparse.ArgumentParser(formatter_class=argparse.ArgumentDefaultsHelpFormatter)
p.add_argument("--addr", default="192.168.10.100")
p.add_argument("--freq", type=float, default=5.18e9)
p.add_argument("--rate", type=float, default=10e6)
p.add_argument("--gain", type=float, default=0.8)
p.add_argument("--lo-offset", type=float, default=-6e6)
p.add_argument("--ant", default="TX/RX")
p.add_argument("--secs", type=float, default=100)
p.add_argument("--out", required=True)
a = p.parse_args()

need = a.secs * a.rate * 4
free = shutil.disk_usage(os.path.dirname(os.path.abspath(a.out))).free
if free < need * 1.2:
    sys.exit(f"not enough disk space: need {need/1e9:.1f} GB, free {free/1e9:.1f} GB")
if os.path.exists(a.out):
    sys.exit(f"{a.out} already exists, choose another name")
tb = gr.top_block()
src = uhd.usrp_source(f"addr={a.addr}", uhd.stream_args(cpu_format="sc16", otw_format="sc16", args="", channels=[0]))
src.set_samp_rate(a.rate)
src.set_center_freq(uhd.tune_request(a.freq, a.lo_offset), 0)
src.set_antenna(a.ant, 0)
src.set_normalized_gain(a.gain, 0)
time.sleep(0.3)
head = blocks.head(4, int(a.secs * a.rate))
sink = blocks.file_sink(4, a.out, False)
tb.connect(src, head, sink)
print(f"recording {a.secs:g} s at {src.get_center_freq(0)/1e6:.3f} MHz, gain {src.get_gain(0):.1f} dB, ant {src.get_antenna(0)}", flush=True)
t0 = time.time()
stop = threading.Event()
signal.signal(signal.SIGINT, lambda *_: stop.set())
signal.signal(signal.SIGTERM, lambda *_: stop.set())
tb.start()
done = threading.Event()
threading.Thread(target=lambda: (tb.wait(), done.set()), daemon=True).start()
while not done.is_set() and not stop.is_set():
    time.sleep(0.1)
tb.stop()
done.wait(5)
n = os.path.getsize(a.out) // 4
json.dump(dict(vars(a), start_unix=t0, samples=n), open(a.out + ".json", "w"), indent=2)
print(f"saved {n} samples = {n/a.rate:.2f} s in {time.time()-t0:.1f} s wall")
