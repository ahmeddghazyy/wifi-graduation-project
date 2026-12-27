"""TRANSMITTER, RF side: pynq_tx.py's IQ -> GNU Radio -> USRP N210, one timed burst per packet. No window (runs on the board).

On the ZC702 (GNU Radio + UHD installed, USRP on the board's Ethernet, port set to 192.168.10.1/24):
    sudo python3 pynq_tx.py photo.png tx_out            (FPGA -> tx_out/tx_iq.bin + packets.csv)
    python3 ow_tx_headless.py tx_out/tx_iq.bin           (GNU Radio -> USRP -> air)
Check the samples without a USRP or GNU Radio (any PC with numpy):
    python3 ow_tx_headless.py tx_out/tx_iq.bin --out tx.cfile

Based on Ahmed's ow_tx (USRP/openwifi_work/gnuradio in his repo): every packet is one burst with a packet_len tag and a
tx_time tag a little in the future, so the USRP holds the whole packet before it plays it (no underflow inside a packet).
The PS only has to keep up with the AVERAGE rate, (pad + packet) samples per interval, not 20 Msps.
Samples stay int16 all the way (UHD cpu_format sc16): no float conversion on the ARM, which is the bottleneck
(board 2026-12-13, fc32: clean at 2 ms, U/L from about 1.5-1.7 ms, i.e. about 2-2.5 Msps on average).

Speed: start with --interval 2 (ms). Lower it step by step (1, 0.7, 0.5 ...) while the console shows no "U" (underflow)
and no "L" (late). The last good value is the fastest this board can do. If "L" appears at the start, raise --lead.
"""
import argparse
import csv
import faulthandler
import time
from pathlib import Path

import numpy as np

try:
    from pynq_tx import GAP   # zero samples pynq_tx.py writes after every packet
except ImportError:
    GAP = 400                 # laptop copy without pynq_tx.py: same value (checked against tx_iq.bin + packets.csv)


def load_packets(iq_path):
    """tx_iq.bin (int16 I,Q, GAP zeros after each packet) + packets.csv beside it -> list of int16 [n, 2] packets."""
    iq_path = Path(iq_path)
    with open(iq_path.with_name("packets.csv")) as f:
        lens = [int(r["iq_samples"]) for r in csv.DictReader(f)]
    iq = np.fromfile(str(iq_path), np.int16).reshape(-1, 2)
    if len(iq) != sum(lens) + GAP * len(lens):
        raise ValueError("%s has %d samples, packets.csv says %d: files from different runs?"
                         % (iq_path.name, len(iq), sum(lens) + GAP * len(lens)))
    out, k = [], 0
    for n in lens:
        out.append(iq[k:k + n])
        k += n + GAP
    return out


def make_bursts(packets, scale, pad_front, pad_tail):
    """int16 packets -> scaled int16 bursts [n, 2] (32767 = USRP full scale) with zeros around them. Refuses to clip."""
    peak = max(int(np.abs(p.astype(np.int32)).max()) for p in packets) * scale
    if peak > 32767:
        raise ValueError("peak %.2f > 1.0 would clip in the USRP: lower --scale to %.2f or less"
                         % (peak / 32768, scale * 32767 / peak))
    z0, z1 = np.zeros((pad_front, 2), np.int16), np.zeros((pad_tail, 2), np.int16)
    return [np.concatenate([z0, np.round(p * scale).astype(np.int16), z1]) for p in packets]


def schedule(bursts, interval_s, fs, repeat):
    """Send order and start times (s, from the first burst): one burst every interval_s, never overlapping."""
    order = list(range(len(bursts))) * repeat
    starts, t = [], 0.0
    for k in order:
        starts.append(t)
        t += max(interval_s, len(bursts[k]) / fs)
    return order, starts


def timeline(bursts, order, starts, fs):
    """What the USRP would send, gaps included (for --out)."""
    pos = [int(round(s * fs)) for s in starts]
    out = np.zeros((pos[-1] + len(bursts[order[-1]]), 2), np.int16)
    for k, p in zip(order, pos):
        out[p:p + len(bursts[k])] = bursts[k]
    return out


def run_usrp(bursts, order, starts, a):
    """Send the bursts through a USRP sink: one source block adds packet_len + tx_time to every burst."""
    import pmt
    from gnuradio import gr, uhd

    stream = np.concatenate([bursts[k] for k in order])
    offs = np.cumsum([0] + [len(bursts[k]) for k in order[:-1]])
    lens = [len(bursts[k]) for k in order]

    class Src(gr.sync_block):
        def __init__(self):
            gr.sync_block.__init__(self, name="fpga_iq_bursts", in_sig=None, out_sig=[(np.int16, 2)])  # = sc16
            self.i, self.k = 0, 0                                # next stream sample, next burst

        def work(self, input_items, output_items):
            out = output_items[0]
            n = min(len(out), len(stream) - self.i)
            if n <= 0:
                return -1                                        # all sent: the flowgraph ends
            while self.k < len(order) and offs[self.k] < self.i + n:
                at = a.lead + starts[self.k]                     # USRP time: its clock was set to 0 at start
                tag = self.nitems_written(0) + int(offs[self.k]) - self.i
                self.add_item_tag(0, tag, pmt.intern("packet_len"), pmt.from_long(lens[self.k]))
                self.add_item_tag(0, tag, pmt.intern("tx_time"),
                                  pmt.make_tuple(pmt.from_uint64(int(at)), pmt.from_double(at - int(at))))
                self.k += 1
            out[:n] = stream[self.i:self.i + n]
            self.i += n
            return n

    sink = uhd.usrp_sink("addr=" + a.addr, uhd.stream_args(cpu_format="sc16", otw_format=a.otw, channels=[0]),
                         "packet_len")
    sink.set_samp_rate(a.rate)
    if abs(sink.get_samp_rate() - a.rate) > 1:
        print("WARNING: USRP runs at %.3f Msps, not %.3f" % (sink.get_samp_rate() / 1e6, a.rate / 1e6))
    sink.set_center_freq(a.freq, 0)
    sink.set_normalized_gain(a.gain, 0)
    sink.set_antenna("TX/RX", 0)
    tb = gr.top_block()
    src = Src()                    # keep a reference: GNU Radio holds only a weak handle to a Python block (segfault)
    tb.connect(src, sink)
    sink.set_time_now(uhd.time_spec(0.0))
    t0 = time.time()
    tb.start()
    tb.wait()                                                    # host has handed every burst to UHD
    left = t0 + a.lead + starts[-1] + lens[-1] / a.rate + 0.5 - time.time()
    if left > 0:
        time.sleep(left)                                         # let the USRP play the last scheduled bursts
    tb.stop()
    print("USRP %s: %.1f MHz, gain %.1f dB, %s, done" % (a.addr, a.freq / 1e6, sink.get_gain(0), a.otw))


def main():
    faulthandler.enable()          # a crash inside GNU Radio prints the Python line it came from
    ap = argparse.ArgumentParser(description="pynq_tx.py IQ -> USRP, one timed burst per packet")
    ap.add_argument("iq", help="tx_iq.bin from pynq_tx.py (packets.csv must be beside it)")
    ap.add_argument("--addr", default="192.168.10.101", help="USRP address (default: Ahmed's TX N210)")
    ap.add_argument("--freq", type=float, default=5220e6, help="carrier Hz (default 5220e6, channel 44)")
    ap.add_argument("--rate", type=float, default=20e6, help="samples/s: openofdm needs 20e6")
    ap.add_argument("--gain", type=float, default=0.7, help="USRP normalized TX gain 0..1")
    ap.add_argument("--scale", type=float, default=0.7, help="int16/32768 * scale (board peak ~28000 -> ~0.6)")
    ap.add_argument("--interval", type=float, default=2.0, help="ms between packet starts: lower = faster")
    ap.add_argument("--pad-front", type=int, default=20, help="zero samples before each packet (fewer = less ARM work)")
    ap.add_argument("--pad-tail", type=int, default=20, help="zero samples after each packet")
    ap.add_argument("--repeat", type=int, default=1, help="send the file this many times")
    ap.add_argument("--lead", type=float, default=0.2, help="s from start to the first burst (raise if 'L' appears)")
    ap.add_argument("--otw", default="sc16", choices=("sc16", "sc8"), help="Ethernet sample format; sc8 = half the load")
    ap.add_argument("--out", help="write the samples to this .cfile instead of a USRP")
    a = ap.parse_args()

    packets = load_packets(a.iq)
    bursts = make_bursts(packets, a.scale, a.pad_front, a.pad_tail)
    order, starts = schedule(bursts, a.interval * 1e-3, a.rate, a.repeat)
    with open(Path(a.iq).with_name("packets.csv")) as f:
        data = sum(int(r["psdu_bytes"]) - 28 for r in csv.DictReader(f)) * a.repeat   # 28 = MAC header + seq/total
    total = starts[-1] + len(bursts[order[-1]]) / a.rate
    air = sum(len(p) for p in packets) * a.repeat / a.rate
    avg = sum(len(bursts[k]) for k in order) / total
    print("%d packets x %d, peak %.3f, every %.2f ms: file data %.2f Mb/s, on air %.0f%% of the time, "
          "PS must feed %.2f Msps on average" % (len(packets), a.repeat,
                                                  max(int(np.abs(b.astype(np.int32)).max()) for b in bursts) / 32768,
                                                  a.interval, data * 8 / total / 1e6, 100 * air / total, avg / 1e6))
    if a.out:
        tl = timeline(bursts, order, starts, a.rate).astype(np.float32) / 32768
        (tl[:, 0] + 1j * tl[:, 1]).astype(np.complex64).tofile(a.out)
        print("wrote", a.out, "(complex64, %.0f Msps)" % (a.rate / 1e6))
    else:
        run_usrp(bursts, order, starts, a)


if __name__ == "__main__":
    main()
