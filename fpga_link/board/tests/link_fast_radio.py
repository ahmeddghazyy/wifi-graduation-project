"""Radio half of link_fast.py (inside jammy). link_radio.py plus three things that cost time there:
  - load <dir>: scale the packets before the clock starts, not at the first send
  - after 'send' the recording is started at once, so the answer cannot be missed
  - a long burst train is handed over in pieces (cut in the pause between two packets) while the rest is still on
    the air, so the FPGA decodes during the reception
Commands: load <dir> | listen <s> | more <s> | stop | send <dir> <interval_ms> <all|i,j,k> | quit
Answers : ## seg <file> <first> <end> <level> <last>   (last = 1: the train is over; 0 0 0 1 = nothing heard)
          ## sent <n> <s on air> <s from command to first burst>
"""
import os
import sys
import time

import numpy as np
from gnuradio import gr, uhd

import link_radio as base
import ow_tx_headless as txh
from link_radio import BLK, CAP, PRE, ctrl, note, say

base.ap.add_argument("--piece-ms", type=float, default=30.0, help="length of the pieces a train is handed over in")


class StreamRecorder(base.Recorder):
    piece = 0
    inside = False                       # the last piece returned was ours and its train goes on

    def fresh(self):
        self.inside = False
        base.Recorder.fresh(self)

    def wait(self, timeout):
        deadline = time.time() + timeout
        while True:
            if self.keep is not None:
                (lv, first), self.keep = self.keep, None
            else:
                lv, first = self.levels()
            end = first + len(lv) * BLK
            for i in np.flatnonzero(lv > self.thr):
                b = first + int(i) * BLK
                new = self.start is None or b - self.last > BLK
                if self.start is not None and b - self.last > self.quiet:
                    seg = self.close_train()
                    self.begin(b, float(lv[i]))
                    if seg:
                        self.keep = (lv[i + 1:], b + BLK)
                        return seg
                    continue
                if self.start is None:
                    self.begin(b, float(lv[i]))
                    continue
                if new:
                    if b - self.start > self.piece and b - self.last > 4 * BLK and (self.inside or self.ours()):
                        seg = (max(self.start - PRE, 0), b - BLK, self.sum / self.cnt, 0)   # cut in the pause before b
                        self.begin(b, float(lv[i]))
                        self.inside = True
                        self.keep = (lv[i + 1:], b + BLK)
                        return seg
                    if len(self.edges) < 400:
                        self.edges.append(b)
                self.last = b
                self.sum += float(lv[i])
                self.cnt += 1.0
            if self.start is not None and end - self.last > self.quiet:
                seg = self.close_train()
                self.start = self.last = None
                if seg:
                    return seg
            late = time.time() - deadline
            if late > 0 and (self.start is None or late > 1):    # > 1: the samples stopped in the middle of a signal
                self.start = self.last = None
                self.inside = False
                return 0, 0, 0.0, 1
            if self.pos > (CAP if self.start is None else 3 * CAP):
                self.fresh()
            time.sleep(0.002)

    def begin(self, b, level):
        self.start = self.last = b
        self.sum, self.cnt, self.edges = level, 1.0, [b]

    def ours(self):
        e = np.array(self.edges)
        return int((np.abs(e[None, :] - e[:, None] - self.period) <= 2 * BLK).any(axis=1).sum()) >= 2

    def close_train(self):
        ok = self.inside or (self.last + BLK - self.start >= self.min_len and self.ours())
        self.inside = False
        return (max(self.start - PRE, 0), self.last + BLK + PRE, self.sum / self.cnt, 1) if ok else None


def main():
    a = base.ap.parse_args()
    os.makedirs(a.work, exist_ok=True)
    dev = "addr=%s,recv_buff_size=8000000" % a.addr           # never send_buff_size: see link_radio.py
    src = uhd.usrp_source(dev, uhd.stream_args(cpu_format="sc16", otw_format=a.otw_rx, channels=[0]))
    snk = uhd.usrp_sink(dev, uhd.stream_args(cpu_format="sc16", otw_format="sc16", channels=[0]), "packet_len")
    for u, gain in ((src, a.rx_gain), (snk, a.tx_gain)):
        u.set_samp_rate(a.rate)
        u.set_center_freq(a.freq, 0)
        u.set_normalized_gain(gain, 0)
        u.set_antenna("TX/RX", 0)
    if abs(src.get_samp_rate() - a.rate) > 1:
        sys.exit("radio: the USRP cannot do %.3f Msps" % (a.rate / 1e6))
    rec = StreamRecorder(a, src)
    rec.piece = int(a.piece_ms * 1e-3 * a.rate)
    cache = {}

    def load(folder):
        path = os.path.join(folder, "tx_iq.bin")
        stamp = os.stat(path)
        key = (stamp.st_mtime, stamp.st_size, stamp.st_ino)
        if cache.get(folder, (None,))[0] != key:
            cache[folder] = (key, txh.make_bursts(txh.load_packets(path), a.scale, 20, 20))
        return cache[folder][1]

    def clock():
        return ctrl(lambda: snk.get_time_now().get_real_secs())

    say("ready", "%.3f" % (src.get_samp_rate() / 1e6), "%.1f" % src.get_gain(0), "%.1f" % snk.get_gain(0), "%.0f" % rec.noise)
    for line in iter(sys.stdin.readline, ""):
        w = line.split()
        t_cmd = time.time()
        if not w or w[0] == "quit":
            break
        if w[0] in ("listen", "more"):
            if rec.path is None or os.path.getsize(rec.path) > 4 * 3 * CAP:
                rec.fresh()
            s, e, lvl, last = rec.wait(float(w[1]))
            say("seg", rec.path, s, e, "%.0f" % lvl, last)
        elif w[0] == "stop":
            rec.stop()
            say("stopped")
        elif w[0] == "load":
            say("loaded", len(load(w[1])), "%.3f" % (time.time() - t_cmd))
        elif w[0] == "send":
            rec.stop()
            allb, interval = load(w[1]), float(w[2]) * 1e-3
            bursts = allb if w[3] == "all" else [allb[int(x)] for x in w[3].split(",")]
            starts, t = [], 0.0
            for b in bursts:
                starts.append(t)
                t += max(interval, len(b) / a.rate)
            block = base.Bursts(bursts, starts, a.lead, clock)
            tx = gr.top_block()
            tx.connect(block, snk)
            tx.start()
            tx.wait()
            now = clock()
            t_first = time.time() - (now - block.t_first)          # when the first burst left, on this board's clock
            left = block.t_first + starts[-1] + len(bursts[-1]) / a.rate + 0.001 - now
            if left > 0:
                time.sleep(left)
            rec.fresh()                                            # listen at once: the answer may come quickly
            tx.stop()
            tx.wait()
            tx.disconnect_all()
            say("sent", len(bursts), "%.3f" % (starts[-1] + len(bursts[-1]) / a.rate), "%.3f" % (t_first - t_cmd))
        else:
            note("unknown command", w[0])
            say("unknown")
    rec.stop()
    rec.tb.stop()
    rec.tb.wait()


if __name__ == "__main__":
    main()
