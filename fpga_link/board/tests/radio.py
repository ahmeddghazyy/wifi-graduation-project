"""Runs inside jammy for arq_fast.py: opens the USRP once, then obeys commands on stdin.

    send <dir> <repeat> <interval_ms>    transmit <dir>/tx_iq.bin + packets.csv
    listen <file> <timeout_s>            record once the transmitter's timing is seen
Every command ends with a line '## done <number>'.
"""
import argparse
import signal
import sys
import time
from pathlib import Path

import numpy as np
from gnuradio import gr, uhd

import ow_tx_headless as txh
from rx_trigger import Gate

ap = argparse.ArgumentParser()
ap.add_argument("--addr", required=True)
ap.add_argument("--freq", type=float, default=2400e6)
ap.add_argument("--rate", type=float, default=10e6)
ap.add_argument("--tx-gain", type=float, default=0.9)
ap.add_argument("--rx-gain", type=float, default=0.7)
ap.add_argument("--thresh", type=int, default=500)


def done(n):
    print("\n## done %d" % n, flush=True)


class Bursts(gr.sync_block):
    """One timed burst per packet (same tags as ow_tx_headless.py)."""

    def __init__(self, bursts, order, starts, lead):
        gr.sync_block.__init__(self, name="bursts", in_sig=None, out_sig=[(np.int16, 2)])
        self.stream = np.concatenate([bursts[k] for k in order])
        self.lens = [len(bursts[k]) for k in order]
        self.offs = np.cumsum([0] + self.lens[:-1])
        self.starts, self.lead, self.i, self.k = starts, lead, 0, 0

    def work(self, input_items, output_items):
        import pmt
        out = output_items[0]
        n = min(len(out), len(self.stream) - self.i)
        if n <= 0:
            return -1
        while self.k < len(self.lens) and self.offs[self.k] < self.i + n:
            at = self.lead + self.starts[self.k]
            tag = self.nitems_written(0) + int(self.offs[self.k]) - self.i
            self.add_item_tag(0, tag, pmt.intern("packet_len"), pmt.from_long(self.lens[self.k]))
            self.add_item_tag(0, tag, pmt.intern("tx_time"),
                              pmt.make_tuple(pmt.from_uint64(int(at)), pmt.from_double(at - int(at))))
            self.k += 1
        out[:n] = self.stream[self.i:self.i + n]
        self.i += n
        return n


class GateSink(gr.sync_block):
    def __init__(self):
        gr.sync_block.__init__(self, name="gate", in_sig=[(np.int16, 2)], out_sig=None)
        self.gate = None

    def work(self, input_items, output_items):
        if self.gate:
            self.gate.feed(input_items[0])
        return len(input_items[0])


def main():
    a = ap.parse_args()
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    args = lambda: uhd.stream_args(cpu_format="sc16", otw_format="sc8", channels=[0])
    src = uhd.usrp_source("addr=" + a.addr, args())
    snk = uhd.usrp_sink("addr=" + a.addr, uhd.stream_args(cpu_format="sc16", otw_format="sc16", channels=[0]),
                        "packet_len")
    for u, gain in ((src, a.rx_gain), (snk, a.tx_gain)):
        u.set_samp_rate(a.rate)
        u.set_center_freq(a.freq, 0)
        u.set_normalized_gain(gain, 0)
        u.set_antenna("TX/RX", 0)
    src.set_min_output_buffer(1 << 18)
    sink, rx = GateSink(), gr.top_block()
    rx.connect(src, sink)                  # this flowgraph is started and stopped for every 'listen'
    done(0)
    for line in iter(sys.stdin.readline, ""):
        word = line.split()
        if not word or word[0] == "quit":
            break
        if word[0] == "listen":
            path, timeout = word[1], float(word[2])
            with open(path, "wb") as f:
                gate = Gate(f, a.thresh, period=int(round(1.2e-3 * a.rate)), pre=100000,
                            idle=int(0.4 * a.rate), limit=int(15e6))
                sink.gate, t0 = gate, time.time()
                rx.start()
                try:
                    print("listening", flush=True)
                    while not gate.done and (gate.saved or time.time() - t0 < timeout):
                        time.sleep(0.05)
                finally:
                    rx.stop()
                    rx.wait()
                sink.gate = None
                gate.trim(int(0.02 * a.rate))
            done(gate.saved)
        elif word[0] == "send":
            folder, repeat, interval = Path(word[1]), int(word[2]), float(word[3]) * 1e-3
            bursts = txh.make_bursts(txh.load_packets(folder / "tx_iq.bin"), 0.7, 20, 20)
            order, starts = txh.schedule(bursts, interval, a.rate, repeat)
            src_block = Bursts(bursts, order, starts, lead=0.3)
            tx = gr.top_block()
            tx.connect(src_block, snk)
            snk.set_time_now(uhd.time_spec(0.0))
            t0 = time.time()
            tx.start()
            tx.wait()
            left = t0 + 0.3 + starts[-1] + src_block.lens[-1] / a.rate + 0.2 - time.time()
            if left > 0:
                time.sleep(left)
            tx.stop()
            tx.wait()
            tx.disconnect_all()
            done(len(order))


if __name__ == "__main__":
    main()
