"""Listen on a USRP and save IQ only once bursts with the transmitter's timing appear (int16 I,Q, same format as 'record').

    python3 rx_trigger.py /dev/shm/rx_raw.bin --addr <RX USRP IP> --rate 10e6 --freq 2400e6
Then: python3 ow_rx_headless.py cut /dev/shm/rx_raw.bin rx_iq.bin
"""
import argparse
import collections
import signal
import time

import numpy as np


class Gate:
    """Save only when bursts repeat every `period` samples (our transmitter). Power alone does not trigger.
    Feed int16 [n, 2] chunks. Stops `idle` samples after the last burst that matched the period."""
    STEP, GAP, TOL, NEED = 16, 1000, 64, 5      # check 1 in 16; quiet before a new burst; timing slack; bursts needed

    def __init__(self, f, thresh, period, pre, idle, limit):
        self.f, self.thresh, self.period = f, thresh, period
        self.pre, self.idle, self.limit = pre, idle, limit
        self.hist, self.held = collections.deque(), 0
        self.pos, self.last_hit, self.last_match = 0, -10**9, 0
        self.edges = []                          # (start sample, bursts in this periodic chain)
        self.saved, self.done, self.match_saved = 0, False, 0

    def write(self, x):
        x = x[:self.limit - self.saved]
        x.tofile(self.f)
        self.saved += len(x)
        self.done = self.saved >= self.limit

    def trim(self, margin):
        """Drop the quiet tail after the last matching burst, so that 'cut' has less to process."""
        self.saved = min(self.saved, self.match_saved + margin)
        self.f.flush()
        self.f.truncate(self.saved * 4)

    def matched(self, x):
        """True if this chunk holds a burst that completes a long enough periodic chain."""
        off = -self.pos % self.STEP
        s = x[off::self.STEP]
        hits = self.pos + off + self.STEP * np.flatnonzero(((s > self.thresh) | (s < -self.thresh)).any(axis=1))
        found = False
        if len(hits):
            for e in hits[np.diff(hits, prepend=self.last_hit) > self.GAP]:
                n = 1
                for start, count in self.edges:  # one period back, or two if a burst was hidden
                    if any(abs(e - start - k * self.period) <= self.TOL for k in (1, 2)):
                        n = max(n, count + 1)
                self.edges.append((e, n))
                found = found or n >= self.NEED
            self.last_hit = hits[-1]
        self.edges = [v for v in self.edges if self.pos - v[0] < 3 * self.period]
        return found

    def feed(self, x):
        if self.done:
            return
        found = self.matched(x)
        self.pos += len(x)
        if found:
            self.last_match = self.pos
            if not self.saved:
                print("transmitter detected, saving", flush=True)
                for old in self.hist:
                    self.write(old)
        if self.saved or found:
            self.write(x)
            if found:
                self.match_saved = self.saved
            self.done = self.done or self.pos - self.last_match >= self.idle
        else:
            self.hist.append(x.copy())
            self.held += len(x)
            while self.held - len(self.hist[0]) >= self.pre:
                self.held -= len(self.hist.popleft())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--addr", required=True)
    ap.add_argument("--freq", type=float, default=2400e6)
    ap.add_argument("--rate", type=float, default=10e6)
    ap.add_argument("--gain", type=float, default=0.7, help="normalized 0..1")
    ap.add_argument("--thresh", type=int, default=500, help="trigger level in int16 counts (|I| or |Q|)")
    ap.add_argument("--idle", type=float, default=1.0, help="stop this many s after the last matching burst")
    ap.add_argument("--period", type=float, default=1.2, help="ms between bursts: the transmitter's --interval")
    ap.add_argument("--max-samples", type=float, default=60e6, help="4 bytes each")
    ap.add_argument("--timeout", type=float, default=0, help="give up if no signal after this many s (0 = never)")
    ap.add_argument("--otw", default="sc8", choices=("sc8", "sc16"))
    a = ap.parse_args()
    t0 = time.time()

    from gnuradio import gr, uhd

    f = open(a.out, "wb")
    gate = Gate(f, a.thresh, period=int(round(a.period * 1e-3 * a.rate)), pre=100000,
                idle=int(a.idle * a.rate), limit=int(a.max_samples))

    class Sink(gr.sync_block):
        def __init__(self):
            gr.sync_block.__init__(self, name="gate", in_sig=[(np.int16, 2)], out_sig=None)

        def work(self, input_items, output_items):
            gate.feed(input_items[0])
            return len(input_items[0])

    src = uhd.usrp_source("addr=" + a.addr, uhd.stream_args(cpu_format="sc16", otw_format=a.otw, channels=[0]))
    src.set_samp_rate(a.rate)
    src.set_center_freq(a.freq, 0)
    src.set_normalized_gain(a.gain, 0)
    src.set_antenna("TX/RX", 0)
    src.set_min_output_buffer(1 << 18)
    tb = gr.top_block()
    sink = Sink()
    tb.connect(src, sink)
    tb.start()
    signal.signal(signal.SIGTERM, signal.default_int_handler)     # pkill: still stop the USRP stream
    print("listening (Ctrl+C to quit): start the transmitter", flush=True)
    try:
        while not gate.done:
            if a.timeout and not gate.saved and time.time() - t0 > a.timeout:
                break
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    tb.stop()
    tb.wait()
    gate.trim(int(0.02 * a.rate))
    f.close()
    print("saved %d samples to %s" % (gate.saved, a.out))


if __name__ == "__main__":
    main()
