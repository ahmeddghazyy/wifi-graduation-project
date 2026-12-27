"""Link Metrics: after every image that arrived complete, computes BER, the bit stream, the rates, SNR,
packet error rate, frequency offset ... and shows them in a report window next to the image.

inputs  frames  = Decode MAC output (every good frame, with SNR and frequency offset)
        done    = ARQ Receiver, when a file is complete and saved
output  report_<time>.png, report_<time>.txt, bitstream_<time>.txt next to the image, a line in metrics.csv,
        the window opens by itself
"""
import collections
import hashlib
import io
import math
import os
import struct
import subprocess
import threading
import time

import numpy as np
import pmt
from gnuradio import gr

NDBPS = (24, 36, 48, 72, 96, 144, 192, 216)
BPSC = (1, 1, 2, 2, 4, 4, 6, 6)
CC_RATE = ("1/2", "3/4", "1/2", "3/4", "1/2", "3/4", "2/3", "3/4")
CC_PUNCT = {"1/2": "none", "2/3": "1 of every 4 coded bits removed", "3/4": "2 of every 6 coded bits removed"}
NAMES = ("BPSK 1/2", "BPSK 3/4", "QPSK 1/2", "QPSK 3/4", "16-QAM 1/2", "16-QAM 3/4", "64-QAM 2/3", "64-QAM 3/4")
H_DATA = struct.Struct(">2s4sHHHBB")
MAC_OVERHEAD = 24 + 4


def qfunc(x):
    return 0.5 * math.erfc(x / math.sqrt(2))


def ber_from_snr(snr_db, bpsc):
    """uncoded bit error rate of Gray-mapped BPSK/QPSK/QAM in AWGN, at this SNR per subcarrier (before the Viterbi)"""
    g = 10 ** (snr_db / 10.0)
    if bpsc == 1:
        return qfunc(math.sqrt(2 * g))
    m = 2 ** bpsc
    return min(0.5, 4.0 / bpsc * (1 - 1 / math.sqrt(m)) * qfunc(math.sqrt(3 * g / (m - 1))))


def slicer(s, bpsc):
    """nearest ideal point; constellations of 802.11a with average power 1"""
    if bpsc == 1:
        return np.sign(s.real) + 0j
    m = int(round(math.sqrt(2 ** bpsc)))
    k = math.sqrt(2 * (m * m - 1) / 3.0)            # 1/sqrt(2), 1/sqrt(10), 1/sqrt(42) scaling
    lv = lambda x: np.clip(2 * np.floor(x * k / 2) + 1, -(m - 1), m - 1) / k
    return lv(s.real) + 1j * lv(s.imag)


def air_s(n, enc, samp_rate):
    sym = -(-(22 + 8 * (n + MAC_OVERHEAD)) // NDBPS[enc])
    return (400 + 80 * sym + 1100) / float(samp_rate)


class blk(gr.basic_block):
    """Link Metrics: BER, bit stream, rates, SNR, PER, CFO after every image; opens a report window"""

    def __init__(self, reference="", samp_rate=10e6, freq=5.18e9, peer="23:23:23:23:23:23", open_report=True):
        gr.basic_block.__init__(self, name="Link Metrics", in_sig=None, out_sig=None)
        self.reference, self.samp_rate, self.freq, self.peer, self.open_report = reference, samp_rate, freq, peer, open_report
        # no per-symbol input on purpose: on the air it is thousands of messages per image (noise detections
        # too) and it slowed the receiver down to 22 s per image
        for p, h in (("frames", self._frame), ("done", self._done)):
            self.message_port_register_in(pmt.intern(p))
            self.set_msg_handler(pmt.intern(p), h)
        self.frames = collections.deque(maxlen=5000)      # (time, mac seq, snr, cfo, encoding, payload)
        self.lock = threading.Lock()

    def _frame(self, msg):
        d = bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        if len(d) < 26 or d[10:16] != bytes(int(x, 16) for x in self.peer.split(":")):
            return
        meta = pmt.car(msg)
        get = lambda k, dflt: pmt.to_python(pmt.dict_ref(meta, pmt.intern(k), pmt.from_double(dflt)))
        with self.lock:
            self.frames.append((time.monotonic(), (d[22] | d[23] << 8) >> 4, float(get("snr", float("nan"))),
                                float(get("frequency offset", float("nan"))), int(get("encoding", 0)), d[24:]))

    def _done(self, msg):
        meta, data = pmt.car(msg), bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        info = {k: pmt.to_python(pmt.dict_ref(meta, pmt.intern(k), pmt.PMT_NIL))
                for k in ("tid", "path", "t_first", "t_done", "frames", "dups", "total")}
        threading.Thread(target=self._report, args=(info, data), daemon=True).start()

    # ---------------------------------------------------------------- numbers
    def _measure(self, info, data):
        t0, t1, tid = info["t_first"], info["t_done"], bytes.fromhex(info["tid"])
        time.sleep(0.05)                                  # the last frames are still on their way
        with self.lock:
            fr = [f for f in self.frames if t0 - 0.02 <= f[0] <= t1 + 0.02]
        data_fr = [(f, H_DATA.unpack_from(f[5])) for f in fr if f[5][:2] == b"AD" and len(f[5]) >= H_DATA.size
                   and f[5][2:6] == tid]
        enc = max(set(f[4] for f, _ in data_fr), key=[f[4] for f, _ in data_fr].count) if data_fr else 2
        dt = max(t1 - t0, 1e-6)
        n_bits = 8 * len(data)
        r = dict(file_bytes=len(data), md5=hashlib.md5(data).hexdigest(), seconds=dt, packets=info["total"],
                 encoding=enc, mode="stop-and-wait" if any(h[6] & 2 for _, h in data_fr) else "block ACK")
        r["phy_rate"] = NDBPS[enc] * self.samp_rate / 80.0
        r["goodput"] = n_bits / dt
        r["rx_bits"] = 8 * sum(len(f[5]) + MAC_OVERHEAD for f in fr)
        r["throughput"] = r["rx_bits"] / dt
        r["efficiency"] = r["goodput"] / r["phy_rate"]
        # packet error rate from the 802.11 sequence numbers of the TX frames (12 bits, wraps)
        seqs, base, prev = [], 0, None
        for f in fr:
            s = f[1] + base
            if prev is not None and s < prev - 2048:
                base += 4096
                s += 4096
            seqs.append(s)
            prev = s
        r["frames_rx"] = len(set(seqs))
        r["frames_tx"] = (max(seqs) - min(seqs) + 1) if seqs else 0
        r["per"] = 1 - r["frames_rx"] / r["frames_tx"] if r["frames_tx"] else float("nan")
        r["rounds"] = max((h[5] for _, h in data_fr), default=0)
        r["resent"] = sum(1 for _, h in data_fr if h[5] > 1)
        r["airtime"] = sum(air_s(len(f[5]), f[4], self.samp_rate) for f in fr) / dt
        snr = np.array([f[2] for f in fr if f[2] == f[2]])
        cfo = np.array([f[3] for f in fr if f[3] == f[3]])
        r["snr"] = (float(snr.min()), float(np.median(snr)), float(snr.max())) if len(snr) else (float("nan"),) * 3
        r["cfo_hz"] = float(np.median(cfo)) if len(cfo) else float("nan")
        r["snr_points"] = [(f[0] - t0, f[2], h[5]) for f, h in data_fr]
        bpsc = BPSC[enc]
        r["ber_snr"] = ber_from_snr(r["snr"][1], bpsc) if r["snr"][1] == r["snr"][1] else float("nan")
        # exact BER of the image: after ARQ, and what it would have been with the first transmission only
        ref = None
        if self.reference and os.path.exists(os.path.expanduser(self.reference)):
            ref = open(os.path.expanduser(self.reference), "rb").read()
        if ref is not None and len(ref) == len(data):
            rb = np.frombuffer(ref, np.uint8)
            r["ber_after"] = int(np.unpackbits(np.frombuffer(data, np.uint8) ^ rb).sum()) / n_bits
            r["ber_after_how"] = "measured, compared bit by bit with %s" % os.path.basename(self.reference)
            first = {}
            for f, h in data_fr:
                if h[5] == 1:
                    first.setdefault(h[2], f[5][H_DATA.size:H_DATA.size + h[4]])
            if first and r["mode"] == "block ACK":
                c = max(len(v) for v in first.values())
                blob = b"".join(first.get(i, bytes(c)) for i in range(info["total"]))
                one = np.frombuffer(blob[32:32 + len(data)].ljust(len(data), b"\0"), np.uint8)
                r["ber_first"] = int(np.unpackbits(one ^ rb).sum()) / n_bits
                r["lost_first"] = info["total"] - len(first)
        else:
            r["ber_after"] = 0.0
            r["ber_after_how"] = "MD5 of the whole image matched (no reference file to compare bit by bit)"
        r.setdefault("ber_first", float("nan"))
        r.setdefault("lost_first", -1)
        r["bits_head"] = "".join(format(b, "08b") for b in data[:32])
        # channel coding numbers of this transfer (802.11 convolutional code, blocks in wifi_phy_coded)
        sizes = [len(f[5]) + MAC_OVERHEAD for f, _ in data_fr] or [0]
        psdu = max(set(sizes), key=sizes.count)
        n_dbps, n_cbps = NDBPS[enc], 48 * BPSC[enc]
        n_data = 16 + 8 * psdu + 6
        n_sym = -(-n_data // n_dbps)
        sym = lambda f: -(-(22 + 8 * (len(f[5]) + MAC_OVERHEAD)) // NDBPS[f[4]])
        r["cc"] = dict(psdu=psdu, n_data=n_data, n_sym=n_sym, pad=n_sym * n_dbps - n_data, mother=2 * n_sym * n_dbps,
                       coded=n_sym * n_cbps, n_cbps=n_cbps, frames=len(fr),
                       psdu_bits=sum(8 * (len(f[5]) + MAC_OVERHEAD) for f in fr),
                       coded_bits=sum(sym(f) * 48 * BPSC[f[4]] for f in fr))
        return r

    # ---------------------------------------------------------------- report
    def _text(self, r, info):
        f = lambda x, d=1: "n/a" if x != x else "%.*f" % (d, x)
        e = lambda x: "n/a" if x != x else ("0" if x == 0 else "< 1e-12" if x < 1e-12 else "%.2e" % x)
        lines = [
            "TRANSFER  COMPLETE, MD5 MATCH  (%s)" % r["mode"],
            "  image             %d bytes = %d bits, md5 %s" % (r["file_bytes"], 8 * r["file_bytes"], r["md5"]),
            "  time              %.3f s (first packet to last needed packet)" % r["seconds"],
            "RATES",
            "  PHY rate          %.2f Mbit/s  (%s at %.0f MS/s)" % (r["phy_rate"] / 1e6, NAMES[r["encoding"]], self.samp_rate / 1e6),
            "  goodput           %.3f Mbit/s  (image bits / time)" % (r["goodput"] / 1e6),
            "  received bits     %.3f Mbit/s  (all frames incl. headers and resends)" % (r["throughput"] / 1e6),
            "  efficiency        %.1f %% of the PHY rate, air busy %.0f %% of the time" % (100 * r["efficiency"], 100 * r["airtime"]),
            "CHANNEL CODING  (IEEE 802.11 OFDM; encoder and Viterbi decoder are GNU Radio FEC blocks)",
            "  code              convolutional, K = 7 (64 states), generators 133/171 (octal), mother rate 1/2",
            "  code rate         %s  (%s), puncturing: %s" % (CC_RATE[r["encoding"]], NAMES[r["encoding"]], CC_PUNCT[CC_RATE[r["encoding"]]]),
            "  interleaver       block interleaver over %d coded bits (one OFDM symbol)" % r["cc"]["n_cbps"],
            "  decoder           Viterbi, hard decision, erasures at the punctured places",
            "  one data frame    PSDU %d bytes -> %d data bits (16 service + %d PSDU + 6 tail) + %d pad -> %d OFDM symbols" % (
                r["cc"]["psdu"], r["cc"]["n_data"], 8 * r["cc"]["psdu"], r["cc"]["pad"], r["cc"]["n_sym"]),
            "                    -> %d coded bits at rate 1/2 -> %d coded bits sent after puncturing" % (r["cc"]["mother"], r["cc"]["coded"]),
            "  this transfer     %d frames received: %d PSDU bits carried in %d coded bits (%.2f coded bits per bit)" % (
                r["cc"]["frames"], r["cc"]["psdu_bits"], r["cc"]["coded_bits"], r["cc"]["coded_bits"] / max(r["cc"]["psdu_bits"], 1)),
            "BIT ERRORS",
            "  BER after ARQ     %s  (%s)" % (e(r["ber_after"]), r["ber_after_how"]),
            "  BER without ARQ   %s  (first transmission only, %s packets lost; measured)" % (
                e(r["ber_first"]), r["lost_first"] if r["lost_first"] >= 0 else "n/a"),
            "  channel BER       %s  (before the Viterbi decoder, estimated from the median equalizer SNR)" % e(r["ber_snr"]),
            "PACKETS",
            "  packets           %d, received frames %d of %d sent by the TX -> PER %s %%" % (
                r["packets"], r["frames_rx"], r["frames_tx"], f(100 * r["per"])),
            "  ARQ               %d rounds, %d packets sent again, %d duplicates" % (r["rounds"], r["resent"], info["dups"]),
            "CHANNEL",
            "  SNR               min %s / median %s / max %s dB (equalizer)" % (f(r["snr"][0]), f(r["snr"][1]), f(r["snr"][2])),
            "  frequency offset  %s Hz" % f(r["cfo_hz"], 0),
            "  carrier           %.1f MHz, %.0f MS/s" % (self.freq / 1e6, self.samp_rate / 1e6),
            "BIT STREAM (first 256 bits of the image)",
        ] + ["  " + r["bits_head"][i:i + 64] for i in range(0, 256, 64)]
        return "\n".join(lines)

    def _report(self, info, data):
        try:
            r = self._measure(info, data)
            text = self._text(r, info)
            run = os.path.dirname(info["path"])                    # same folder as the image, no sub-folders
            stamp = os.path.splitext(os.path.basename(info["path"]))[0].replace("received_", "")
            print("\n" + text + "\n", flush=True)
            with open(os.path.join(run, "report_%s.txt" % stamp), "w") as fh:
                fh.write(text + "\n")
            with open(os.path.join(run, "bitstream_%s.txt" % stamp), "w") as fh:
                bits = "".join(format(b, "08b") for b in data)
                fh.write("\n".join(bits[i:i + 64] for i in range(0, len(bits), 64)) + "\n")
            self._csv(os.path.join(run, "metrics.csv"), r, info)
            png = os.path.join(run, "report_%s.png" % stamp)
            self._figure(r, text, data, png, stamp)
            print("LINK METRICS: report -> %s" % png, flush=True)
            if self.open_report:
                subprocess.Popen(["xdg-open", png], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
        except Exception as ex:  # noqa: BLE001 - a report problem must not stop the radio
            print("LINK METRICS: could not make the report: %s: %s" % (type(ex).__name__, ex), flush=True)

    def _csv(self, path, r, info):
        head = ("time,mode,encoding,phy_rate_mbps,seconds,goodput_mbps,efficiency,ber_after_arq,ber_without_arq,"
                "ber_channel_snr,per,frames_rx,frames_tx,rounds,resent,snr_min,snr_median,snr_max,cfo_hz")
        row = [time.strftime("%Y-%m-%d %H:%M:%S"), r["mode"], NAMES[r["encoding"]], "%.3f" % (r["phy_rate"] / 1e6),
               "%.3f" % r["seconds"], "%.4f" % (r["goodput"] / 1e6), "%.4f" % r["efficiency"], "%.3g" % r["ber_after"],
               "%.3g" % r["ber_first"], "%.3g" % r["ber_snr"], "%.4f" % r["per"],
               r["frames_rx"], r["frames_tx"], r["rounds"], r["resent"]] + ["%.1f" % x for x in r["snr"]] + ["%.0f" % r["cfo_hz"]]
        new = not os.path.exists(path)
        with open(path, "a") as fh:
            if new:
                fh.write(head + "\n")
            fh.write(",".join(str(x) for x in row) + "\n")

    def _figure(self, r, text, data, png, title):
        from matplotlib.figure import Figure                  # no pyplot: safe next to the Qt GUI of GRC
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        import matplotlib.image as mpimg
        fig = Figure(figsize=(15, 11), dpi=100)
        FigureCanvasAgg(fig)
        gs = fig.add_gridspec(2, 3, height_ratios=[1, 1.55])
        fig.suptitle("%s   |   COMPLETE, MD5 MATCH   |   %.3f s   |   goodput %.2f Mbit/s   |   BER after ARQ %s" % (
            title, r["seconds"], r["goodput"] / 1e6, "0" if r["ber_after"] == 0 else "%.2e" % r["ber_after"]),
            fontsize=12, fontweight="bold")
        ax = fig.add_subplot(gs[0, 0])
        try:
            ax.imshow(mpimg.imread(io.BytesIO(data)))
        except Exception:  # noqa: BLE001 - not an image the viewer knows
            ax.text(0.5, 0.5, "(not a PNG image)", ha="center")
        ax.set_title("received image")
        ax.axis("off")
        ax = fig.add_subplot(gs[0, 1])
        pts = r["snr_points"]
        if pts:
            for rnd in sorted(set(p[2] for p in pts)):
                xs = [1000 * p[0] for p in pts if p[2] == rnd]
                ys = [p[1] for p in pts if p[2] == rnd]
                ax.scatter(xs, ys, s=14, label="round %d" % rnd if rnd else "packets")
            ax.legend(fontsize=8)
        ax.set_xlabel("time since first packet (ms)")
        ax.set_ylabel("SNR (dB)")
        ax.set_title("SNR of every packet")
        ax.grid(alpha=0.3)
        ax = fig.add_subplot(gs[0, 2])
        rounds = sorted(set(p[2] for p in pts)) if pts else []
        got = [sum(1 for p in pts if p[2] == k) for k in rounds]
        ax.bar([str(k) for k in rounds], got, color="tab:green")
        for i, g in enumerate(got):
            ax.text(i, g, str(g), ha="center", va="bottom")
        ax.set_xlabel("ARQ round (1 = first transmission)")
        ax.set_ylabel("packets received")
        ax.set_title("packets received per round (%d packets, PER %.1f %%)" % (r["packets"], 100 * r["per"]))
        ax.grid(alpha=0.3, axis="y")
        ax = fig.add_subplot(gs[1, :])
        ax.axis("off")
        ax.text(0.0, 1.0, text, family="monospace", fontsize=9.5, va="top")
        fig.savefig(png)
