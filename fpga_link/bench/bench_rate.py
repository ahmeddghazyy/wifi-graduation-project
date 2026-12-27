"""Inside jammy: which sample rate can the board record without losing samples?  python3 bench_rate.py <usrp addr>"""
import os, sys, time
import numpy as np
from gnuradio import blocks, gr, uhd
addr, secs, path = sys.argv[1], 3.0, "/dev/shm/bench_rx.bin"
for rate, otw, kind in ((5e6, "sc8", "file"), (5e6, "sc16", "file"), (5e6, "sc8", "null"), (4e6, "sc8", "file"), (4e6, "sc16", "file"),
                        (2.5e6, "sc16", "file"), (10e6, "sc8", "null")):
    src = uhd.usrp_source("addr=%s,recv_buff_size=40000000" % addr, uhd.stream_args(cpu_format="sc16", otw_format=otw, channels=[0]))
    src.set_samp_rate(rate); src.set_center_freq(2400e6, 0); src.set_normalized_gain(0.7, 0); src.set_antenna("TX/RX", 0)
    got = src.get_samp_rate()
    probe = blocks.probe_rate(gr.sizeof_short * 2)
    sink = blocks.file_sink(gr.sizeof_short * 2, path, False) if kind == "file" else blocks.null_sink(gr.sizeof_short * 2)
    cnt = blocks.head(gr.sizeof_short * 2, int(rate * 1000))
    tb = gr.top_block(); tb.connect(src, cnt, sink)
    t = time.time(); tb.start(); time.sleep(secs); n = cnt.nitems_written(0); dt = time.time() - t; tb.stop(); tb.wait()
    print("## rate %.2f Msps (USRP %.3f) %s -> %s: received %.3f Msps = %.1f %%" % (rate / 1e6, got / 1e6, otw, kind, n / dt / 1e6, 100 * n / dt / got), flush=True)
    del tb, src, sink, cnt; time.sleep(0.5)
