#!/usr/bin/env python3
"""
link_rx.py - headless 802.11 receiver for gain tuning and image reception
(USRP N210 + UBX, GNU Radio 3.10, gr-ieee802-11 maint-3.10). Self-contained: copy this one
file to the RX laptop.

It decodes every frame and handles two payload types sent by image_tx.py:
  * sweep frames  -> per (RX gain, TX gain) table: frames ok, SNR, EVM/MER, RX power, CFO
  * image chunks  -> [idx u16 BE][total u16 BE][data]  -> rebuilds the file, checks MD5

RX gain stepping: with --rx-gains 0.65,0.75,0.83 the receiver uses the 1st value during
sweep cycle 0, the 2nd during cycle 1, ... (image_tx.py --mode sweep --cycles 3).

Columns
  ok      frames that passed CRC / frames the TX sent in that step
  SNR     LTF-based SNR from the frame equalizer (dB, median and min)
  MER     modulation error ratio from the equalized data symbols (dB) = -EVM(dB).
          It includes TX distortion (clipping/compression) that SNR does not see.
  Prx     received signal power at the ADC (dBFS, from the channel estimate). Keep < -15.
"""
import argparse
import csv
import datetime
import hashlib
import os
import signal
import struct
import sys
import threading
import time
import types

import numpy as np
import pmt
from gnuradio import blocks, fft, gr, uhd
from gnuradio.fft import window
import ieee802_11

ENC_NAMES = {0: "BPSK 1/2", 1: "BPSK 3/4", 2: "QPSK 1/2", 3: "QPSK 3/4",
             4: "16-QAM 1/2", 5: "16-QAM 3/4", 6: "64-QAM 2/3", 7: "64-QAM 3/4"}
ENC_TO_MCS = {0: "MCS0", 1: "-", 2: "MCS1", 3: "MCS2", 4: "MCS3", 5: "MCS4", 6: "MCS5", 7: "MCS6"}
ENC_NBPSC = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 6, 7: 6}
OUR_SRC = b"\x23" * 6
SWEEP_HDR = ">H4sBBHHHHHBB"
SWEEP_HDR_LEN = struct.calcsize(SWEEP_HDR)
SYM_GAP = 0.008            # s; symbol messages further apart than this start a new frame


def evm_db(sym, nbpsc):
    """Decision-directed EVM in dB (negative number). MER = -EVM."""
    if len(sym) == 0:
        return float("nan")
    if nbpsc == 1:
        ref = np.where(sym.real >= 0, 1.0, -1.0).astype(complex)
    else:
        lv = {2: np.array([-1, 1]) * np.sqrt(0.5),
              4: np.array([-3, -1, 1, 3]) * np.sqrt(0.1),
              6: np.array([-7, -5, -3, -1, 1, 3, 5, 7]) * np.sqrt(1 / 42)}[nbpsc]
        q = lambda x: lv[np.argmin(np.abs(x[:, None] - lv[None, :]), axis=1)]
        ref = q(sym.real) + 1j * q(sym.imag)
    return float(10 * np.log10(np.mean(np.abs(sym - ref) ** 2) / np.mean(np.abs(ref) ** 2)))


class Collector(gr.basic_block):
    def __init__(self, on_frame):
        gr.basic_block.__init__(self, "collector", None, None)
        self.on_frame = on_frame
        self.lock = threading.Lock()
        self.groups = []          # [t_first, t_last, [arrays]]
        for p, h in (("frames", self._frame), ("symbols", self._sym)):
            self.message_port_register_in(pmt.intern(p))
            self.set_msg_handler(pmt.intern(p), h)

    def _sym(self, msg):
        t = time.monotonic()
        v = np.asarray(pmt.c32vector_elements(pmt.cdr(msg)), dtype=np.complex64)
        with self.lock:
            if self.groups and t - self.groups[-1][1] < SYM_GAP:
                self.groups[-1][1] = t
                self.groups[-1][2].append(v)
            else:
                self.groups.append([t, t, [v]])

    def _frame(self, msg):
        t = time.monotonic()
        meta = pmt.to_python(pmt.car(msg))
        data = bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        self.on_frame(t, meta, data)

    def evm_between(self, t0, t1, nbpsc):
        with self.lock:
            gs = [np.concatenate(g[2]) for g in self.groups if t0 <= g[0] <= t1 and len(g[2]) >= 4]
        return [evm_db(s, nbpsc) for s in gs]


def build_rx_chain(tb, src, freq, rate, chan_est, threshold, on_frame):
    """802.11 RX chain of wifi_phy_hier (sync_short/long, FFT, equalizer, decode_mac) on `src`."""
    c = types.SimpleNamespace()
    win, sync_len = 48, 320
    c.c2mag2 = blocks.complex_to_mag_squared(1)
    c.avg_p = blocks.moving_average_ff(win + 16, 1, 4000, 1)
    c.div = blocks.divide_ff(1)
    c.d16 = blocks.delay(gr.sizeof_gr_complex, 16)
    c.conj = blocks.conjugate_cc()
    c.mult = blocks.multiply_vcc(1)
    c.avg_c = blocks.moving_average_cc(win, 1, 4000, 1)
    c.c2mag = blocks.complex_to_mag(1)
    c.sync_short = ieee802_11.sync_short(threshold, 2, False, False)
    c.dlong = blocks.delay(gr.sizeof_gr_complex, sync_len)
    c.sync_long = ieee802_11.sync_long(sync_len, False, False)
    c.s2v = blocks.stream_to_vector(gr.sizeof_gr_complex, 64)
    c.fft = fft.fft_vcc(64, True, window.rectangular(64), True, 1)
    c.eq = ieee802_11.frame_equalizer(chan_est, freq, rate, False, False)
    c.dec = ieee802_11.decode_mac(False, False)
    c.col = Collector(on_frame)
    tb.connect(src, c.c2mag2, c.avg_p)
    tb.connect(c.avg_p, (c.div, 1))
    tb.connect(src, c.d16, c.conj, (c.mult, 1))
    tb.connect(src, (c.mult, 0))
    tb.connect(c.mult, c.avg_c, c.c2mag, (c.div, 0))
    tb.connect(c.avg_c, (c.sync_short, 1))
    tb.connect(c.d16, (c.sync_short, 0))
    tb.connect(c.div, (c.sync_short, 2))
    tb.connect(c.sync_short, c.dlong, (c.sync_long, 1))
    tb.connect(c.sync_short, (c.sync_long, 0))
    tb.connect(c.sync_long, c.s2v, c.fft, c.eq, c.dec)
    tb.msg_connect((c.dec, "out"), (c.col, "frames"))
    tb.msg_connect((c.eq, "symbols"), (c.col, "symbols"))
    return c


class WifiRx(gr.top_block):
    def __init__(self, a, on_frame):
        gr.top_block.__init__(self, "link_rx", catch_exceptions=True)
        if a.input_file:
            self.src0 = blocks.file_source(gr.sizeof_gr_complex, a.input_file, False)
            src = self.src0
            if getattr(a, "throttle", True):        # real-time playback of a capture
                self.thr = blocks.throttle(gr.sizeof_gr_complex, a.rate, True)
                self.connect(self.src0, self.thr)
                src = self.thr
            self.usrp = None
        else:
            self.usrp = uhd.usrp_source(",".join(("addr=" + a.addr, "")),
                                        uhd.stream_args(cpu_format="fc32", args="", channels=[0]))
            self.usrp.set_clock_source("internal", 0)
            self.usrp.set_samp_rate(a.rate)
            self.usrp.set_center_freq(uhd.tune_request(a.freq, a.lo_offset), 0)
            self.usrp.set_antenna(a.ant, 0)
            self.usrp.set_normalized_gain(a.gain_list[0], 0)
            src = self.usrp
        self.chain = build_rx_chain(self, src, a.freq, a.rate, a.chan_est, a.threshold, on_frame)
        self.col = self.chain.col

    def set_gain(self, g):
        if self.usrp is not None:
            self.usrp.set_normalized_gain(g, 0)

    def gain_db(self):
        return self.usrp.get_gain(0) if self.usrp is not None else float("nan")


def med(v):
    v = [x for x in v if x == x]
    return float(np.median(v)) if v else float("nan")


def vmin(v):
    v = [x for x in v if x == x]
    return float(np.min(v)) if v else float("nan")


class Receiver:
    def __init__(self, a, run_dir):
        self.a = a
        self.run_dir = run_dir
        self.lock = threading.Lock()
        self.rows = []
        self.steps = {}                # (cycle, step) -> dict
        self.step_order = []
        self.cur_cycle = 0
        self.want_gain_idx = 0
        self.gain_idx = 0
        self.end = threading.Event()
        self.chunks = {}
        self.total = None
        self.img_frames = 0
        self.img_first = None
        self.passes = 0
        self.last_idx = None
        self.other = 0
        self.complete_at = None
        self.last_print = 0
        self.last_ours = None
        self.tb = None

    # ---------------------------------------------------------------- frame handler
    def on_frame(self, t, meta, data):
        if len(data) >= 24 and data[10:16] == OUR_SRC:
            self.last_ours = time.time()
        snr = float(meta.get("snr", float("nan")))
        cfo = float(meta.get("frequency offset", float("nan")))
        enc = int(meta.get("encoding", -1))
        csi = np.asarray(meta.get("csi", []), dtype=complex)
        prx = float(10 * np.log10(np.mean(np.abs(csi) ** 2) * 52 / 4096.0)) if csi.size else float("nan")
        rxg = self.a.gain_list[self.gain_idx]
        if len(data) < 24 or data[10:16] != OUR_SRC:
            self.other += 1
            return
        pl = data[24:]
        row = dict(t=round(t, 4), rx_gain=rxg, enc=enc, len=len(data) + 4, snr=round(snr, 2),
                   cfo_hz=round(cfo, 1), prx_dbfs=round(prx, 2))
        with self.lock:
            if len(pl) >= SWEEP_HDR_LEN and pl[:2] == b"\xff\xff" and pl[2:6] == b"SWP1":
                (_, _, cyc, step, g1000, s1000, seq, nper, nsteps, mcs, flags) = \
                    struct.unpack(SWEEP_HDR, pl[:SWEEP_HDR_LEN])
                row.update(type="sweep", cycle=cyc, step=step, tx_gain=g1000 / 1000, seq=seq)
                self.rows.append(row)
                if flags:
                    self.want_gain_idx = min(cyc + 1, len(self.a.gain_list) - 1)
                    if flags == 1:
                        self.end.set()
                    return
                if cyc != self.cur_cycle:          # missed the cycle-end markers
                    self.cur_cycle = cyc
                    self.want_gain_idx = min(cyc, len(self.a.gain_list) - 1)
                key = (cyc, step)
                st = self.steps.get(key)
                if st is None:
                    if self.step_order:
                        self.print_step(self.step_order[-1])
                    st = dict(cycle=cyc, step=step, tx_gain=g1000 / 1000, scale=s1000 / 1000,
                              nper=nper, mcs=mcs, seqs=set(), snr=[], cfo=[], prx=[], enc=enc,
                              rx_gains=set(), t0=t, t1=t)
                    self.steps[key] = st
                    self.step_order.append(key)
                st["seqs"].add(seq)
                st["snr"].append(snr)
                st["cfo"].append(cfo)
                st["prx"].append(prx)
                st["rx_gains"].add(rxg)
                st["t1"] = t
            elif len(pl) >= 4:
                idx, total = struct.unpack(">HH", pl[:4])
                if total == 0 or idx >= total:
                    self.other += 1
                    return
                row.update(type="image", idx=idx, total=total)
                self.rows.append(row)
                self.img_frames += 1
                if self.img_first is None:
                    self.img_first = idx
                    self.passes = 1
                elif self.last_idx is not None and idx <= self.last_idx:
                    self.passes += 1
                self.last_idx = idx
                if self.total is None:
                    self.total = total
                    print("image: total %d chunks" % total, flush=True)
                if idx not in self.chunks:
                    self.chunks[idx] = pl[4:]
                    if len(self.chunks) == self.total and self.complete_at is None:
                        self.complete_at = t
                        self.save_image()
                if time.time() - self.last_print > 1.0:
                    self.last_print = time.time()
                    print("image: %d frames decoded | unique chunks %d/%d | SNR %.1f dB | %s"
                          % (self.img_frames, len(self.chunks), self.total, snr,
                             ENC_TO_MCS.get(enc, "?") + " " + ENC_NAMES.get(enc, "?")), flush=True)

    # ---------------------------------------------------------------- reporting
    def step_summary(self, key):
        st = self.steps[key]
        nb = ENC_NBPSC.get(st["enc"], 4)
        evms = self.tb.col.evm_between(st["t0"] - 0.2, st["t1"] + 0.2, nb) if self.tb else []
        ok = len(st["seqs"])
        return dict(cycle=st["cycle"], step=st["step"],
                    rx_gain="/".join("%.2f" % g for g in sorted(st["rx_gains"])),
                    tx_gain=st["tx_gain"], scale=st["scale"], ok=ok, sent=st["nper"],
                    pct=100.0 * ok / max(1, st["nper"]), snr_med=med(st["snr"]),
                    snr_min=vmin(st["snr"]), mer_med=-med(evms), prx_med=med(st["prx"]),
                    cfo_med=med(st["cfo"]), enc=st["enc"])

    def print_step(self, key):
        s = self.step_summary(key)
        print("cycle %d | RX gain %s | TX gain %.2f | %s | ok %3d/%-3d (%5.1f%%) | SNR med %5.1f min %5.1f dB"
              " | MER %5.1f dB | Prx %6.1f dBFS | CFO %+6.0f Hz"
              % (s["cycle"], s["rx_gain"], s["tx_gain"], ENC_TO_MCS.get(s["enc"], "?"), s["ok"], s["sent"],
                 s["pct"], s["snr_med"], s["snr_min"], s["mer_med"], s["prx_med"], s["cfo_med"]), flush=True)

    def save_image(self):
        data = b"".join(self.chunks[i] for i in range(self.total))
        out = os.path.join(self.run_dir, "received.png")
        with open(out, "wb") as fh:
            fh.write(data)
        md5 = hashlib.md5(data).hexdigest()
        msg = "IMAGE COMPLETE: %d bytes, md5 %s -> %s" % (len(data), md5, out)
        if self.a.expect_md5:
            msg += "  [%s]" % ("MD5 MATCH" if md5 == self.a.expect_md5 else "MD5 MISMATCH")
        print(msg, flush=True)
        self.image_msg = msg
        if self.a.stop_when_complete:
            self.end.set()

    def final_report(self, elapsed):
        lines = ["=== link_rx report %s ===" % os.path.basename(self.run_dir),
                 "freq %.3f GHz | rate %.1f MS/s | ant %s | RX gains %s | chan_est %s | %.1f s"
                 % (self.a.freq / 1e9, self.a.rate / 1e6, self.a.ant, self.a.rx_gains,
                    self.a.chan_est_name, elapsed)]
        if self.step_order:
            lines.append("")
            lines.append("cyc  RXgain  TXgain  scale   ok/sent    %     SNRmed SNRmin  MER   Prx(dBFS)  CFO(Hz)  enc")
            for key in self.step_order:
                s = self.step_summary(key)
                lines.append("%3d  %6s  %6.2f  %5.2f  %3d/%-3d  %5.1f  %6.1f %6.1f %5.1f  %8.1f  %+7.0f  %s"
                             % (s["cycle"], s["rx_gain"], s["tx_gain"], s["scale"], s["ok"], s["sent"],
                                s["pct"], s["snr_med"], s["snr_min"], s["mer_med"], s["prx_med"],
                                s["cfo_med"], ENC_TO_MCS.get(s["enc"], "?")))
        img = [r for r in self.rows if r.get("type") == "image"]
        if img:
            snrs = [r["snr"] for r in img]
            encs = sorted({r["enc"] for r in img})
            est_sent = None
            if self.total:
                first = img[0]["idx"]
                last = img[-1]["idx"]
                est_sent = (self.passes - 1) * self.total + (last - first + 1)
            lines += ["",
                      "image: frames decoded %d | unique chunks %d/%s | passes seen %d | est. sent in window %s"
                      % (len(img), len(self.chunks), self.total, self.passes, est_sent),
                      "image: frame success %.1f%% | SNR median %.1f min %.1f max %.1f dB | Prx median %.1f dBFS"
                      " | CFO median %+.0f Hz | %s"
                      % (100.0 * len(img) / est_sent if est_sent else float("nan"), med(snrs), vmin(snrs),
                         float(np.max(snrs)), med([r["prx_dbfs"] for r in img]),
                         med([r["cfo_hz"] for r in img]),
                         ", ".join(ENC_TO_MCS.get(e, "?") + " " + ENC_NAMES.get(e, "?") for e in encs))]
            if self.complete_at is None and self.total:
                missing = sorted(set(range(self.total)) - set(self.chunks))
                lines.append("image INCOMPLETE, missing chunks: %s" % missing[:40])
            elif hasattr(self, "image_msg"):
                lines.append(self.image_msg)
        if self.tb is not None:
            with self.tb.col.lock:
                ngroups = sum(1 for g in self.tb.col.groups if len(g[2]) >= 4)
            ndec = len(self.rows) + self.other
            lines.append("frames with SIGNAL field ok: %d | passed CRC: %d | CRC failed: %d"
                         % (ngroups, ndec, max(0, ngroups - ndec)))
        lines.append("other frames (not from 23:23:23:23:23:23): %d" % self.other)
        txt = "\n".join(lines)
        print("\n" + txt, flush=True)
        with open(os.path.join(self.run_dir, "report.txt"), "w") as fh:
            fh.write(txt + "\n")
        if self.rows:
            keys = sorted({k for r in self.rows for k in r})
            with open(os.path.join(self.run_dir, "frames.csv"), "w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=keys)
                w.writeheader()
                w.writerows(self.rows)
        print("saved:", self.run_dir)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--addr", default="192.168.10.100")
    ap.add_argument("--freq", type=float, default=5.5e9, help="default: WiFi channel 100")
    ap.add_argument("--rate", type=float, default=10e6)
    ap.add_argument("--lo-offset", type=float, default=-6e6,
                    help="RX LO offset: moves the RX DC offset and IQ image out of the channel")
    ap.add_argument("--ant", default="TX/RX")
    ap.add_argument("--rx-gains", default="0.8", help="normalized RX gain(s), one per sweep cycle")
    ap.add_argument("--chan-est", default="LS", choices=["LS", "LMS", "COMB", "STA"])
    ap.add_argument("--threshold", type=float, default=0.56, help="sync_short sensitivity")
    ap.add_argument("--secs", type=float, default=0, help="stop after N seconds (0 = until END/Ctrl+C)")
    ap.add_argument("--stop-when-complete", action="store_true")
    ap.add_argument("--idle-stop", type=float, default=0,
                    help="stop N s after the last frame from our TX (0 = off)")
    ap.add_argument("--expect-md5", default="")
    ap.add_argument("--input-file", default="", help="read a .cfile instead of the USRP (offline test)")
    ap.add_argument("--outdir", default=os.path.dirname(os.path.abspath(__file__)))
    a = ap.parse_args()
    a.gain_list = [float(x) for x in a.rx_gains.split(",")]
    a.chan_est_name = a.chan_est
    a.chan_est = getattr(ieee802_11, a.chan_est)

    run_dir = os.path.join(a.outdir, "rx_runs", datetime.datetime.now().strftime("run_%Y%m%d_%H%M%S"))
    os.makedirs(run_dir, exist_ok=True)
    rx = Receiver(a, run_dir)
    tb = WifiRx(a, rx.on_frame)
    rx.tb = tb
    signal.signal(signal.SIGINT, lambda *_: rx.end.set())
    signal.signal(signal.SIGTERM, lambda *_: rx.end.set())
    if tb.usrp is not None:
        print("USRP %s | freq %.6f GHz | rate %.3f MS/s | ant %s | RX gain %.2f = %.1f dB"
              % (a.addr, tb.usrp.get_center_freq(0) / 1e9, tb.usrp.get_samp_rate() / 1e6,
                 tb.usrp.get_antenna(0), a.gain_list[0], tb.gain_db()), flush=True)
    file_secs = os.path.getsize(a.input_file) / 8.0 / a.rate + 1.0 if a.input_file else 0
    print("listening... (Ctrl+C to stop)", flush=True)
    tb.start()
    t0 = time.time()
    try:
        while not rx.end.is_set():
            if a.secs and time.time() - t0 > a.secs:
                break
            if file_secs and time.time() - t0 > file_secs:
                break
            if a.idle_stop and rx.last_ours and time.time() - rx.last_ours > a.idle_stop:
                print("no frames for %.0f s -> stopping" % a.idle_stop, flush=True)
                break
            if rx.want_gain_idx != rx.gain_idx:
                rx.gain_idx = rx.want_gain_idx
                tb.set_gain(a.gain_list[rx.gain_idx])
                print("---- RX gain -> %.2f (%.1f dB)" % (a.gain_list[rx.gain_idx], tb.gain_db()), flush=True)
            time.sleep(0.05)
    finally:
        time.sleep(0.3)
        if rx.step_order:
            rx.print_step(rx.step_order[-1])
        tb.stop()
        tb.wait()
        rx.final_report(time.time() - t0)


if __name__ == "__main__":
    main()
