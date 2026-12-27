"""Inside jammy on the board: can the ARM record the USRP without losing samples, and how long do start/stop take?
    python3 bench_radio.py 192.168.10.100
"""
import os, sys, time
import numpy as np
from gnuradio import blocks, gr, uhd

addr, rate, secs = sys.argv[1], 10e6, 3.0
def T(label, t0, extra=""):
    print("## %-40s %7.3f s  %s" % (label, time.time() - t0, extra), flush=True)

def source(otw):
    src = uhd.usrp_source("addr=" + addr, uhd.stream_args(cpu_format="sc16", otw_format=otw, channels=[0]))
    src.set_samp_rate(rate); src.set_center_freq(2400e6, 0); src.set_normalized_gain(0.7, 0); src.set_antenna("TX/RX", 0)
    return src

for otw in ("sc8", "sc16"):
    t = time.time(); src = source(otw); T("open USRP source (%s)" % otw, t)
    path = "/dev/shm/bench_rx.bin"
    sink = blocks.file_sink(gr.sizeof_short * 2, path, False)
    tb = gr.top_block(); tb.connect(src, sink)
    t = time.time(); tb.start(); T("  C++ record: start", t)
    while os.path.getsize(path) == 0: time.sleep(0.002)
    T("  first samples in the file", t)
    time.sleep(secs)
    t1 = time.time(); tb.stop(); tb.wait(); T("  stop", t1)
    n = os.path.getsize(path) // 4
    x = np.memmap(path, np.int16, mode="r").reshape(-1, 2)
    print("## C++ record %s: got %.2f Msps for %.1f s (asked %.0f); noise rms %.1f, max |x| %d" % (
        otw, n / (time.time() - t) / 1e6, time.time() - t, rate / 1e6, float(np.sqrt(np.mean(x[::64].astype(np.float64) ** 2) * 2)), int(np.abs(x[::16]).max())), flush=True)
    # switch the file while running (no restart)
    sink.close(); tb2 = gr.top_block(); tb2.connect(src, sink)
    t = time.time(); tb2.start(); time.sleep(0.5)
    t1 = time.time(); sink.open(path); 
    while os.path.getsize(path) == 0: time.sleep(0.001)
    T("  open file on a running flowgraph", t1)
    time.sleep(0.5); t1 = time.time(); sink.close(); T("  close file", t1)
    # pause / resume the USRP stream without stopping the flowgraph
    t1 = time.time(); src.stop(); T("  usrp stream stop", t1)
    sink.open(path); time.sleep(0.3); n0 = os.path.getsize(path)
    t1 = time.time(); src.start()
    while os.path.getsize(path) == n0: time.sleep(0.001)
    T("  usrp stream start -> samples", t1, "(while stopped: %d bytes)" % n0)
    tb2.stop(); tb2.wait(); sink.close()
    del tb, tb2, sink, src
    time.sleep(1)

# old way for comparison: every sample passes a Python block
from rx_trigger import Gate
src = source("sc8"); src.set_min_output_buffer(1 << 18)
f = open("/dev/shm/bench_rx.bin", "wb"); gate = Gate(f, 500, 12000, 100000, int(4e6), int(60e6))
class S(gr.sync_block):
    def __init__(self):
        gr.sync_block.__init__(self, name="gate", in_sig=[(np.int16, 2)], out_sig=None); self.n = 0
    def work(self, i, o):
        gate.feed(i[0]); self.n += len(i[0]); return len(i[0])
s = S(); tb = gr.top_block(); tb.connect(src, s)
t = time.time(); tb.start(); time.sleep(secs); tb.stop(); tb.wait()
print("## Python gate (old): got %.2f Msps" % (s.n / (time.time() - t) / 1e6), flush=True)
os.remove("/dev/shm/bench_rx.bin")
