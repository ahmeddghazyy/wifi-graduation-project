"""Radio half of link.py. Runs inside jammy (GNU Radio + UHD), opens the USRP once, then obeys commands on stdin.

    listen <timeout_s>      start a fresh recording and wait for the next burst train
    more <timeout_s>        keep the same recording and wait for the next burst train
    stop                    stop recording (samples are dropped until the next listen)
    send <dir> <interval_ms> <repeat> <all | i,j,k>     transmit packets of <dir>/tx_iq.bin (+ packets.csv)
    quit
Every command is answered by one line that starts with '## '.
    listen/more ->  ## seg <file> <first sample> <end sample> <level>      (0 0 0 = nothing heard in time)
    send        ->  ## sent <bursts> <seconds on the air>

Why it is built this way (measured on the ZC702, 2026-12-24): the ARM cannot keep up with 10 Msps (it gets 65 %),
and a Python block that touches every sample makes it worse. At 5 Msps with 8-bit samples on the wire it loses
nothing. So the samples go USRP -> file in RAM through C++ blocks only, and Python only peeks at 1 sample in 8 of
the new part of the file to find where a burst train starts and ends.
"""
import argparse
import os
import sys
import time

import numpy as np
from gnuradio import blocks, gr, uhd

import ow_tx_headless as txh

BLK = 256          # samples per activity block
DEC = 8            # look at 1 sample in DEC
PRE = 2048         # samples kept before the first and after the last active block
CAP = 12000000     # samples in one recording file before a new one is started (48 MB)

ap = argparse.ArgumentParser()
ap.add_argument("--addr", required=True)
ap.add_argument("--freq", type=float, default=2400e6)
ap.add_argument("--rate", type=float, default=5e6)
ap.add_argument("--tx-gain", type=float, default=0.9)
ap.add_argument("--rx-gain", type=float, default=0.7)
ap.add_argument("--scale", type=float, default=0.7, help="TX sample scale, as in ow_tx_headless.py")
ap.add_argument("--lead", type=float, default=0.1, help="s from the first samples handed to UHD to the first burst")
ap.add_argument("--quiet-ms", type=float, default=15.0, help="a burst train ends after this much silence")
ap.add_argument("--min-ms", type=float, default=3.0, help="shorter burst trains are ignored (Bluetooth, other WiFi)")
ap.add_argument("--max-ms", type=float, default=1500.0, help="longest burst train returned in one piece")
ap.add_argument("--thresh", type=float, default=0, help="activity level (mean |I|,|Q|); 0 = 2.5 x the noise measured at start")
ap.add_argument("--period-ms", type=float, default=1.2, help="time between our packet starts; other signals are ignored")
ap.add_argument("--otw-rx", default="sc8", choices=("sc8", "sc16"))
ap.add_argument("--work", default="/dev/shm/link")


def say(*words):
    print("## " + " ".join(str(w) for w in words), flush=True)


def ctrl(fn, *args):
    """A UHD control command; its reply can get lost when the board is busy, so try a few times."""
    for attempt in range(5):
        try:
            return fn(*args)
        except RuntimeError as e:
            note("USRP control command failed (%s), try %d" % (str(e).strip().splitlines()[-1][:60], attempt + 1))
            time.sleep(0.05)
    return fn(*args)


def note(*words):
    print("radio:", *words, flush=True)


class Bursts(gr.sync_block):
    """One timed burst per packet: packet_len + tx_time tags (same as ow_tx_headless.py)."""

    def __init__(self, bursts, starts, lead, clock):
        gr.sync_block.__init__(self, name="bursts", in_sig=None, out_sig=[(np.int16, 2)])
        self.clock, self.t_first = clock, None
        self.stream = np.concatenate(bursts)
        self.lens = [len(b) for b in bursts]
        self.offs = np.cumsum([0] + self.lens[:-1])
        self.starts, self.lead, self.i, self.k = starts, lead, 0, 0

    def work(self, input_items, output_items):
        import pmt
        out = output_items[0]
        n = min(len(out), len(self.stream) - self.i)
        if n <= 0:
            return -1
        if self.t_first is None:          # read the USRP clock now, with the flowgraph already running:
            self.t_first = self.clock() + self.lead     # its start-up time is not part of the lead
        while self.k < len(self.lens) and self.offs[self.k] < self.i + n:
            at = self.t_first + self.starts[self.k]
            tag = self.nitems_written(0) + int(self.offs[self.k]) - self.i
            self.add_item_tag(0, tag, pmt.intern("packet_len"), pmt.from_long(self.lens[self.k]))
            self.add_item_tag(0, tag, pmt.intern("tx_time"),
                              pmt.make_tuple(pmt.from_uint64(int(at)), pmt.from_double(at - int(at))))
            self.k += 1
        out[:n] = self.stream[self.i:self.i + n]
        self.i += n
        return n


class Recorder:
    """USRP -> file (C++ only). Python reads the new part of the file, decimated, to find burst trains."""

    def __init__(self, a, src):
        self.a, self.src = a, src
        self.paths = [os.path.join(a.work, "raw%d.bin" % i) for i in (0, 1)]
        self.which, self.path, self.pos = 0, None, 0
        self.sink = blocks.file_sink(gr.sizeof_short * 2, self.paths[1], False)
        self.sink.set_unbuffered(True)
        self.sink.close()
        self.tb = gr.top_block()
        self.tb.connect(src, self.sink)
        self.tb.start()                       # runs for the whole life of the program
        self.src.stop()                       # the USRP streams only while we record (see fresh/stop)
        self.streaming = False
        self.quiet = int(a.quiet_ms * 1e-3 * a.rate)
        self.min_len = int(a.min_ms * 1e-3 * a.rate)
        self.max_len = int(a.max_ms * 1e-3 * a.rate)
        self.period = int(round(a.period_ms * 1e-3 * a.rate))
        self.edges = []
        self.start = self.last = self.keep = None
        self.sum = self.cnt = 0.0
        self.thr = a.thresh
        self.noise = 0.0
        if not self.thr:
            self.calibrate()

    def levels(self):
        """Activity level of every new complete block of the recording -> (float array, first sample of it)."""
        try:
            with open(self.path, "rb") as f:
                f.seek(self.pos * 4)
                buf = f.read(8 << 20)                     # at most 2 M samples per step
        except OSError:
            return np.zeros(0, np.float32), self.pos
        n = len(buf) // (BLK * 4)
        if not n:
            return np.zeros(0, np.float32), self.pos
        x = np.frombuffer(buf, np.int16, n * BLK * 2).reshape(n, BLK, 2)[:, ::DEC, :]
        first, self.pos = self.pos, self.pos + n * BLK
        return np.abs(x).reshape(n, -1).mean(axis=1, dtype=np.float32), first

    def fresh(self):
        """Start recording into the other file (the old one may still get a few samples: it is not read again)."""
        self.which ^= 1
        self.path = self.paths[self.which]
        self.sink.open(self.path)
        if not self.streaming:
            ctrl(self.src.start)
            self.streaming = True
        self.pos, self.start, self.last, self.sum, self.cnt, self.keep = 0, None, None, 0.0, 0.0, None
        self.edges = []

    def stop(self):
        """Stop the USRP stream too: receiving while sending is more than the ARM can do (late bursts), and
        samples that queue up would be recorded later as if they were new."""
        if self.streaming:
            ctrl(self.src.stop)               # also throws away what is still on its way
            self.streaming = False
        self.sink.close()
        self.path = None

    def calibrate(self):
        self.fresh()
        t0, parts, n = time.time(), [], 0
        while n < 0.2 * self.a.rate / BLK and time.time() - t0 < 5:      # 0.2 s of samples
            time.sleep(0.02)
            lv, _ = self.levels()
            parts.append(lv)
            n += len(lv)
        note("first samples %.2f s after the stream start" % (time.time() - t0 - 0.2))
        self.stop()
        lv = np.concatenate(parts)
        if len(lv) < 50:
            sys.exit("radio: no samples from the USRP in 5 s")
        self.noise = float(np.percentile(lv, 20))
        self.thr = max(2.5 * self.noise, 300.0)   # sc8: one step is 256, noise alone gives levels under ~250
        note("noise level %.0f, activity threshold %.0f (max seen %.0f)" % (self.noise, self.thr, float(lv.max())))

    def wait(self, timeout):
        """-> (first sample, end sample, mean level) of the next burst train, or (0, 0, 0) after `timeout` s of silence."""
        deadline = time.time() + timeout
        while True:
            if self.keep is not None:                     # the rest of the blocks read by the call before
                (lv, first), self.keep = self.keep, None
            else:
                lv, first = self.levels()
            end = first + len(lv) * BLK
            for i in np.flatnonzero(lv > self.thr):
                b = first + int(i) * BLK
                if self.start is not None and b - self.last > self.quiet:
                    seg = self.finish()
                    self.start = self.last = b            # this block starts the next train
                    self.sum, self.cnt, self.edges = float(lv[i]), 1.0, [b]
                    if seg:
                        self.keep = (lv[i + 1:], b + BLK)
                        return seg
                    continue
                if self.start is None:
                    self.start, self.sum, self.cnt, self.edges = b, 0.0, 0.0, [b]
                elif b - self.last > BLK and len(self.edges) < 400:
                    self.edges.append(b)                  # a new burst starts here
                self.last = b
                self.sum += float(lv[i])
                self.cnt += 1.0
            if self.start is not None and (end - self.last > self.quiet or self.last - self.start > self.max_len):
                seg = self.finish()
                self.start = self.last = None
                if seg:
                    return seg
            if self.start is None and time.time() > deadline:
                return 0, 0, 0.0
            if self.pos > (CAP if self.start is None else 3 * CAP):
                self.fresh()                              # a hole of about 0.1 s, normally only while nothing is heard
            time.sleep(0.004)

    def finish(self):
        if self.last + BLK - self.start < self.min_len:
            return None
        # ours = bursts that start exactly one period apart (timed by the USRP); Bluetooth and other WiFi are not
        e = np.array(self.edges)
        pairs = int((np.abs(e[None, :] - e[:, None] - self.period) <= 2 * BLK).any(axis=1).sum())
        if pairs < 2:
            return None
        return max(self.start - PRE, 0), self.last + BLK + PRE, self.sum / max(self.cnt, 1.0)


def main():
    a = ap.parse_args()
    os.makedirs(a.work, exist_ok=True)
    # no send_buff_size here: for an N210 UHD takes it as the size of the USRP's own TX buffer (1 MB) and stops
    # holding the host back, so everything after the first 262144 samples of a train was lost (2026-12-24)
    dev = "addr=%s,recv_buff_size=8000000" % a.addr
    src = uhd.usrp_source(dev, uhd.stream_args(cpu_format="sc16", otw_format=a.otw_rx, channels=[0]))
    snk = uhd.usrp_sink(dev, uhd.stream_args(cpu_format="sc16", otw_format="sc16", channels=[0]), "packet_len")
    for u, gain in ((src, a.rx_gain), (snk, a.tx_gain)):
        u.set_samp_rate(a.rate)
        u.set_center_freq(a.freq, 0)
        u.set_normalized_gain(gain, 0)
        u.set_antenna("TX/RX", 0)
    if abs(src.get_samp_rate() - a.rate) > 1:
        sys.exit("radio: the USRP cannot do %.3f Msps (it offers %.3f)" % (a.rate / 1e6, src.get_samp_rate() / 1e6))
    rec = Recorder(a, src)

    cache = {}
    say("ready", "%.3f" % (src.get_samp_rate() / 1e6), "%.1f" % src.get_gain(0), "%.1f" % snk.get_gain(0), "%.0f" % rec.noise)
    for line in iter(sys.stdin.readline, ""):
        w = line.split()
        if not w or w[0] == "quit":
            break
        if w[0] in ("listen", "more"):
            if w[0] == "listen" or rec.path is None or os.path.getsize(rec.path) > 4 * 3 * CAP:
                rec.fresh()
            s, e, lvl = rec.wait(float(w[1]))
            say("seg", rec.path, s, e, "%.0f" % lvl)
        elif w[0] == "stop":
            rec.stop()
            say("stopped")
        elif w[0] == "send":
            folder, interval, repeat, which = w[1], float(w[2]) * 1e-3, int(w[3]), w[4]
            rec.stop()
            key = (folder, os.path.getmtime(os.path.join(folder, "tx_iq.bin")))
            if key not in cache:
                cache.clear()
                cache[key] = txh.make_bursts(txh.load_packets(os.path.join(folder, "tx_iq.bin")), a.scale, 20, 20)
            allb = cache[key]
            idx = list(range(len(allb))) if which == "all" else [int(x) for x in which.split(",")]
            bursts = [allb[i] for i in idx] * repeat
            starts, t = [], 0.0
            for b in bursts:
                starts.append(t)
                t += max(interval, len(b) / a.rate)
            # no clock reset: a lost command cannot make all bursts late
            block = Bursts(bursts, starts, a.lead, lambda: ctrl(lambda: snk.get_time_now().get_real_secs()))
            tx = gr.top_block()
            tx.connect(block, snk)
            tx.start()
            tx.wait()
            end = block.t_first + starts[-1] + len(bursts[-1]) / a.rate + 0.01
            while ctrl(lambda: snk.get_time_now().get_real_secs()) < end:
                time.sleep(0.005)
            tx.stop()
            tx.wait()
            tx.disconnect_all()
            say("sent", len(bursts), "%.3f" % (starts[-1] + len(bursts[-1]) / a.rate))
        else:
            say("unknown", w[0])
    rec.stop()
    rec.tb.stop()
    rec.tb.wait()


if __name__ == "__main__":
    main()
