#!/usr/bin/env python3
"""Headless version of wifi_rx.grc that logs every decoded frame.

Same receiver blocks as wifi_rx.grc, no GUI. For each decoded frame it prints
the time, frame type, source MAC, sequence number, SNR and frequency offset.
At the end it prints a summary, including how many frames got through each
stage of the receiver:
  detected (sync_short) -> long sync (sync_long) -> SIGNAL ok (frame_equalizer)
  -> CRC ok (decode_mac)

Examples:
  # our wifi_tx (802.11p, 10 MHz)
  python3 wifi_rx_monitor.py --freq 5.89e9 --rate 10e6 --ant TX/RX --gain 0.3 --secs 30
  # real WiFi beacons from an access point (802.11a, 20 MHz)
  python3 wifi_rx_monitor.py --freq 5.26e9 --rate 20e6 --ant TX/RX --gain 0.4 --secs 10
"""
import argparse
import signal
import statistics
import time
from collections import Counter, defaultdict

import numpy as np
import pmt
from gnuradio import blocks, fft, gr, uhd
from gnuradio.fft import window

import ieee802_11

OUR_SRC = "23:23:23:23:23:23"


def mac_str(b):
    return ":".join(f"{x:02x}" for x in b)


class TagCounter(gr.sync_block):
    """Counts stream tags with a given key (one tag per frame) and keeps (time, value)."""

    def __init__(self, key, dtype, vlen=1, t0=0.0):
        sig = [(dtype, vlen)] if vlen > 1 else [dtype]
        gr.sync_block.__init__(self, name=f"count_{key}", in_sig=sig, out_sig=None)
        self.key = pmt.intern(key)
        self.t0 = t0
        self.count = 0
        self.events = []

    def work(self, input_items, output_items):
        n = len(input_items[0])
        tags = self.get_tags_in_window(0, 0, n, self.key)
        now = time.time() - self.t0
        for t in tags:
            v = pmt.to_python(t.value)
            self.events.append((now, v if isinstance(v, (int, float)) else float("nan")))
        self.count += len(tags)
        return n


class FrameRecorder(gr.sync_block):
    """Keeps the first `keep` samples after every detection (sync_short output)."""

    def __init__(self, t0, keep=4000):
        gr.sync_block.__init__(self, name="frame_recorder", in_sig=[np.complex64], out_sig=None)
        self.t0, self.keep = t0, keep
        self.key = pmt.intern("wifi_start")
        self.segs = []
        self.cur = None

    def work(self, input_items, output_items):
        x = input_items[0]
        n = len(x)
        base = self.nitems_read(0)
        starts = sorted(t.offset - base for t in self.get_tags_in_window(0, 0, n, self.key))
        prev = 0
        for s in starts + [n]:
            if self.cur is not None and prev < s:
                need = self.keep - self.cur["n"]
                if need > 0:
                    take = x[prev:min(s, prev + need)].copy()
                    self.cur["chunks"].append(take)
                    self.cur["n"] += len(take)
            if s < n:
                self.cur = {"t": time.time() - self.t0, "chunks": [], "n": 0}
                self.segs.append(self.cur)
            prev = s
        return n

    def samples(self, seg):
        return np.concatenate(seg["chunks"]) if seg["chunks"] else np.zeros(0, np.complex64)


def envelope(x, blk=16):
    """Power per 16-sample block, frame power, noise after the frame, gaps, length."""
    nb = len(x) // blk
    if nb < 200:
        return None
    p = np.mean(np.abs(x[:nb * blk].reshape(nb, blk)) ** 2, axis=1) + 1e-20
    frame = np.median(p[2:150])
    noise = np.median(p[200:nb]) if nb > 210 else float("nan")
    body = p[2:155]
    gaps = int(np.sum(body < frame / 10))
    above = np.where(p > frame / 4)[0]
    length = int(above.max()) * blk if len(above) else 0
    return {"snr": 10 * np.log10(frame / noise) if noise == noise else float("nan"),
            "gaps": gaps, "len": length, "min_db": 10 * np.log10(body.min() / frame)}


class PowerProbe(gr.sync_block):
    """Collects frame-length power averages to find bursts too weak to decode."""

    def __init__(self):
        gr.sync_block.__init__(self, name="power_probe", in_sig=[np.float32], out_sig=None)
        self.state = {"freq": 0.0}
        self.t0 = time.time()
        self.settle_until = self.t0 + 0.5  # skip the start-up transient
        self.data = defaultdict(list)  # freq -> list of (t, power)

    def work(self, input_items, output_items):
        x = input_items[0]
        now = time.time()
        if now >= self.settle_until:
            t = now - self.t0
            self.data[self.state["freq"]].append((t, x.copy()))
        return len(x)

    def report(self, freq):
        chunks = self.data.get(freq, [])
        if not chunks:
            return
        p = np.concatenate([c for _, c in chunks]) + 1e-20
        ts = np.concatenate([np.full(len(c), t) for t, c in chunks])
        db = 10 * np.log10(p)
        floor = np.median(db)
        sigma = 1.4826 * np.median(np.abs(db - floor))  # robust: ignores the bursts themselves
        thresh = max(0.5, 8 * sigma)
        hot = np.where(db > floor + thresh)[0]
        bursts = []
        for i in hot:
            if bursts and ts[i] - bursts[-1][0] < 0.05:
                if db[i] > bursts[-1][1]:
                    bursts[-1] = (bursts[-1][0], db[i])
            else:
                bursts.append((ts[i], db[i]))
        print(f"    energy: floor {floor:.1f} dBFS, noise sigma {sigma:.2f} dB, "
              f"bursts more than {thresh:.1f} dB above floor: {len(bursts)}")
        for t, b in bursts[:12]:
            print(f"      t={t:7.2f}s  +{b - floor:5.1f} dB over floor (~SNR {10*np.log10(max(10**((b-floor)/10)-1, 1e-3)):5.1f} dB)")
        if len(bursts) > 1:
            d = np.diff([t for t, _ in bursts]) * 1e3
            print(f"      spacing ms: median {np.median(d):.0f}  (wifi_tx sends every 300 ms)")


class FrameLogger(gr.basic_block):
    """Receives decode_mac PDUs and prints one line per frame."""

    def __init__(self, t0, only_ours):
        gr.basic_block.__init__(self, name="frame_logger", in_sig=None, out_sig=None)
        self.t0 = t0
        self.only_ours = only_ours
        self.state = {"freq": 0.0}
        self.frames = []
        self.message_port_register_in(pmt.intern("in"))
        self.set_msg_handler(pmt.intern("in"), self.handle)

    def handle(self, msg):
        meta, blob = pmt.car(msg), pmt.cdr(msg)

        def get(key):
            v = pmt.dict_ref(meta, pmt.intern(key), pmt.PMT_NIL)
            return float("nan") if pmt.is_null(v) else pmt.to_python(v)

        data = bytes(pmt.u8vector_elements(blob))
        f = {"t": time.time() - self.t0, "freq": self.state["freq"], "len": len(data), "snr": get("snr"),
             "cfo": get("frequency offset"), "enc": get("encoding"),
             "kind": "?", "src": "-", "dst": "-", "seq": None, "ssid": ""}
        if len(data) >= 2:
            fc = data[0] | data[1] << 8
            ftype, subtype = (fc >> 2) & 3, (fc >> 4) & 0xF
            f["kind"] = {0: "mgmt", 1: "ctrl", 2: "data"}.get(ftype, "?")
            if ftype == 0 and subtype == 8:
                f["kind"] = "beacon"
        if len(data) >= 10:
            f["dst"] = mac_str(data[4:10])
        if len(data) >= 24:
            f["src"] = mac_str(data[10:16])
            f["seq"] = (data[22] | data[23] << 8) >> 4
        if f["kind"] == "beacon" and len(data) >= 38 and data[36] == 0:
            f["ssid"] = "".join(c if c.isprintable() else "." for c in data[38:38 + data[37]].decode("utf-8", "replace"))
        self.frames.append(f)
        if getattr(self, "quiet", False) or (self.only_ours and f["src"] != OUR_SRC):
            return
        print(f"t={f['t']:7.2f}s  {f['freq']/1e6:.0f}MHz  {f['kind']:6s} src={f['src']} seq={f['seq']}  len={f['len']:4d}  "
              f"snr={f['snr']:5.1f} dB  cfo={f['cfo']:+9.0f} Hz  {f['ssid']}", flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--addr", default="192.168.10.100")
    p.add_argument("--freq", type=float, default=5.89e9)
    p.add_argument("--rate", type=float, default=10e6)
    p.add_argument("--gain", type=float, default=0.3, help="normalized 0..1")
    p.add_argument("--ant", default="TX/RX")
    p.add_argument("--lo-offset", type=float, default=0)
    p.add_argument("--chan-est", type=int, default=0, help="0=LS 1=LMS 2=Linear Comb 3=STA")
    p.add_argument("--threshold", type=float, default=0.56, help="sync_short sensitivity")
    p.add_argument("--secs", type=float, default=30)
    p.add_argument("--only-ours", action="store_true", help="print only frames from wifi_tx")
    p.add_argument("--hop", default="", help="comma separated frequencies to alternate between, e.g. 5.89e9,2.472e9")
    p.add_argument("--hop-secs", type=float, default=3.0)
    p.add_argument("--status-secs", type=float, default=0, help="print a status line every N seconds")
    p.add_argument("--stop-after-ours", type=float, default=0,
                   help="stop N seconds after the first frame from wifi_tx arrives")
    p.add_argument("--compare-chan-est", action="store_true",
                   help="decode the same samples with LS, LMS, Linear Comb and STA in parallel")
    p.add_argument("--analyze-losses", action="store_true",
                   help="record every detected frame and explain each missing wifi_tx frame")
    p.add_argument("--save", default="", help="save recorded frames to this .npz file")
    a = p.parse_args()
    freqs = [float(f) for f in a.hop.split(",")] if a.hop else [a.freq]
    a.freq = freqs[0]

    tb = gr.top_block()
    sync_length, window_size = 320, 48

    src = uhd.usrp_source(f"addr={a.addr}", uhd.stream_args(cpu_format="fc32", args="", channels=[0]))
    src.set_samp_rate(a.rate)
    src.set_time_now(uhd.time_spec(time.time()), uhd.ALL_MBOARDS)
    src.set_center_freq(uhd.tune_request(a.freq, rf_freq=a.freq - a.lo_offset,
                                         rf_freq_policy=uhd.tune_request.POLICY_MANUAL), 0)
    src.set_antenna(a.ant, 0)
    src.set_normalized_gain(a.gain, 0)
    print(f"RX addr={a.addr} ant={src.get_antenna(0)} freq={src.get_center_freq(0)/1e6:.3f} MHz "
          f"rate={src.get_samp_rate()/1e6:.1f} MS/s gain={src.get_gain(0):.1f} dB (norm {a.gain})", flush=True)

    # same detector as wifi_rx.grc
    mag2 = blocks.complex_to_mag_squared(1)
    avg_pwr = blocks.moving_average_ff(window_size + 16, 1, 4000, 1)
    delay16 = blocks.delay(gr.sizeof_gr_complex, 16)
    conj = blocks.conjugate_cc()
    mult = blocks.multiply_vcc(1)
    avg_corr = blocks.moving_average_cc(window_size, 1, 4000, 1)
    corr_mag = blocks.complex_to_mag(1)
    divide = blocks.divide_ff(1)
    sync_short = ieee802_11.sync_short(a.threshold, 2, False, False)
    delay_long = blocks.delay(gr.sizeof_gr_complex, sync_length)
    sync_long = ieee802_11.sync_long(sync_length, False, False)
    s2v = blocks.stream_to_vector(gr.sizeof_gr_complex, 64)
    fft64 = fft.fft_vcc(64, True, window.rectangular(64), True, 1)
    equalizer = ieee802_11.frame_equalizer(ieee802_11.Equalizer(a.chan_est), a.freq, a.rate, False, False)
    decode = ieee802_11.decode_mac(False, False)

    tb.connect(src, mag2, avg_pwr, (divide, 1))
    tb.connect(src, delay16, conj, (mult, 1))
    tb.connect(src, (mult, 0))
    tb.connect(mult, avg_corr, corr_mag, (divide, 0))
    tb.connect(delay16, (sync_short, 0))
    tb.connect(avg_corr, (sync_short, 1))
    tb.connect(divide, (sync_short, 2))
    tb.connect(sync_short, delay_long, (sync_long, 1))
    tb.connect(sync_short, (sync_long, 0))
    tb.connect(sync_long, s2v, fft64, equalizer, decode)

    t0 = time.time()
    n_short = TagCounter("wifi_start", np.complex64, t0=t0)
    n_long = TagCounter("wifi_start", np.complex64, t0=t0)
    n_signal = TagCounter("snr", np.uint8, 48, t0=t0)
    tb.connect(sync_short, n_short)
    tb.connect(sync_long, n_long)
    tb.connect(equalizer, n_signal)

    recorder = None
    if a.analyze_losses or a.save:
        recorder = FrameRecorder(t0)
        tb.connect(sync_short, recorder)

    # extra decoders fed with the same FFT output, one per channel estimator
    alt = {}
    if a.compare_chan_est:
        for algo, name in enumerate(["LS", "LMS", "Comb", "STA"]):
            if algo == a.chan_est:
                continue
            eq = ieee802_11.frame_equalizer(ieee802_11.Equalizer(algo), a.freq, a.rate, False, False)
            dec = ieee802_11.decode_mac(False, False)
            lg = FrameLogger(t0, True)
            lg.quiet = True
            tb.connect(fft64, eq, dec)
            tb.msg_connect((dec, "out"), (lg, "in"))
            alt[name] = lg

    # energy detector: power averaged over one frame length (0.256 ms), 10 values per frame
    win = int(a.rate * 256e-6)
    probe = PowerProbe()
    tb.connect(mag2, blocks.moving_average_ff(win, 1.0 / win, 4000, 1),
               blocks.keep_one_in_n(gr.sizeof_float, win // 10), probe)

    logger = FrameLogger(t0, a.only_ours)
    tb.msg_connect((decode, "out"), (logger, "in"))
    state = {"freq": a.freq}
    logger.state = probe.state = state
    for lg in alt.values():
        lg.state = state

    stop = {"now": False}
    signal.signal(signal.SIGINT, lambda *_: stop.update(now=True))
    signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
    tb.start()
    funnel = defaultdict(lambda: [0, 0, 0])
    last = [0, 0, 0]
    hop_t, k = time.time(), 0
    status_t = time.time()
    while time.time() - t0 < a.secs and not stop["now"]:
        time.sleep(0.05)
        ours = [f for f in logger.frames if f["src"] == OUR_SRC]
        if a.stop_after_ours and ours and time.time() - t0 - ours[0]["t"] > a.stop_after_ours:
            break
        if a.status_secs and time.time() - status_t >= a.status_secs:
            status_t = time.time()
            recent = [c for t, c in probe.data.get(state["freq"], []) if t > status_t - t0 - a.status_secs]
            if recent:
                db = 10 * np.log10(np.concatenate(recent) + 1e-20)
                excess = f"strongest burst +{db.max() - np.median(db):.1f} dB over floor {np.median(db):.1f} dBFS"
            else:
                excess = "no power data"
            print(f"[status t={status_t - t0:6.1f}s] detected={n_short.count} SIGNAL-ok={n_signal.count} "
                  f"CRC-ok={len(logger.frames)} wifi_tx-frames={len(ours)} | last {a.status_secs:.0f}s: {excess}",
                  flush=True)
        if len(freqs) > 1 and time.time() - hop_t >= a.hop_secs:
            now = [n_short.count, n_long.count, n_signal.count]
            for i in range(3):
                funnel[state["freq"]][i] += now[i] - last[i]
            last = now
            k = (k + 1) % len(freqs)
            f = freqs[k]
            probe.settle_until = time.time() + 0.15
            state["freq"] = f
            src.set_center_freq(uhd.tune_request(f, rf_freq=f - a.lo_offset,
                                                 rf_freq_policy=uhd.tune_request.POLICY_MANUAL), 0)
            equalizer.set_frequency(f)
            hop_t = time.time()
    tb.stop()
    tb.wait()
    dur = time.time() - t0
    now = [n_short.count, n_long.count, n_signal.count]
    for i in range(3):
        funnel[state["freq"]][i] += now[i] - last[i]

    fr = logger.frames
    print(f"\n===== summary ({dur:.1f} s, ant {a.ant}, gain {a.gain}) =====")
    for f in freqs:
        crc = sum(1 for x in fr if x["freq"] == f)
        d, l, s = funnel[f]
        print(f"{f/1e6:.1f} MHz: detected={d}  long-sync={l}  SIGNAL-ok={s}  CRC-ok={crc}")
        probe.report(f)
    by_src = defaultdict(list)
    for f in fr:
        by_src[f["src"]].append(f)
    for s, lst in sorted(by_src.items(), key=lambda kv: -len(kv[1])):
        snrs = [f["snr"] for f in lst]
        kinds = Counter(f["kind"] for f in lst)
        ssids = sorted({f["ssid"] for f in lst if f["ssid"]})
        tag = "  <-- wifi_tx" if s == OUR_SRC else ""
        print(f"src {s}: {len(lst):4d} frames {dict(kinds)}  snr min/med/max "
              f"{min(snrs):.1f}/{statistics.median(snrs):.1f}/{max(snrs):.1f} dB  {' '.join(ssids)}{tag}")
    ours = [f for f in fr if f["src"] == OUR_SRC and f["seq"] is not None]
    if ours:
        seqs = [f["seq"] for f in ours]
        span = max(seqs) - min(seqs) + 1
        cfos = [f["cfo"] for f in ours]
        print(f"wifi_tx frames: {len(ours)} received, seq {min(seqs)}..{max(seqs)} "
              f"({span - len(set(seqs))} missing in between, {100*len(set(seqs))/span:.0f}% delivered), "
              f"cfo median {statistics.median(cfos):+.0f} Hz")

        if alt:
            names = ["LS", "LMS", "Comb", "STA"]
            main_name = names[a.chan_est]
            sets = {main_name: set(seqs)}
            for name, lg in alt.items():
                sets[name] = {f["seq"] for f in lg.frames if f["src"] == OUR_SRC and f["seq"] is not None}
            union = set().union(*sets.values())
            lo, hi = min(union), max(union)
            print(f"\n----- channel estimator comparison (same samples, seq {lo}..{hi}) -----")
            for name in names:
                s = {q for q in sets[name] if lo <= q <= hi}
                print(f"  {name:5s}: {len(s):4d}/{hi - lo + 1}  ({100*len(s)/(hi-lo+1):.1f}%)  "
                      f"missing {sorted(set(range(lo, hi + 1)) - s)[:20]}")
            print(f"  any  : {len(union)}/{hi - lo + 1}  missing {sorted(set(range(lo, hi + 1)) - union)}")

        if recorder is not None and a.analyze_losses:
            analyze_losses(ours, recorder, n_signal)

    if recorder is not None and a.save:
        segs = [s for s in recorder.segs if s["n"] > 0]
        np.savez_compressed(a.save, t=np.array([s["t"] for s in segs]),
                            n=np.array([s["n"] for s in segs]),
                            x=np.concatenate([recorder.samples(s) for s in segs]) if segs else np.zeros(0))
        print(f"saved {len(segs)} recorded frames to {a.save}")


def analyze_losses(ours, recorder, n_signal):
    """For each missing wifi_tx frame: was it on the air, detected, SIGNAL-decoded, and what did it look like?"""
    ours = sorted(ours, key=lambda f: f["seq"])
    segs = [s for s in recorder.segs if s["n"] >= 3200]
    seg_t = np.array([s["t"] for s in segs])

    def seg_near(t, before=0.08):
        if len(seg_t) == 0:
            return None
        i = np.where((seg_t <= t + 0.01) & (seg_t >= t - before))[0]
        if len(i) == 0:
            return None
        # strongest candidate in the window (a false alarm may also be there)
        envs = [(envelope(recorder.samples(segs[j])), j) for j in i]
        envs = [(e, j) for e, j in envs if e is not None]
        return max(envs, key=lambda ej: ej[0]["snr"]) if envs else None

    good = []
    for f in ours:
        r = seg_near(f["t"])
        if r:
            good.append(r[0])
    if good:
        print(f"\n----- received frames, recorded waveform ({len(good)} matched) -----")
        print(f"  burst SNR median {np.median([g['snr'] for g in good]):.1f} dB, "
              f"frames with gaps {sum(g['gaps'] > 0 for g in good)}, "
              f"length median {np.median([g['len'] for g in good]):.0f} samples, "
              f"deepest dip median {np.median([g['min_db'] for g in good]):.1f} dB")

    print("\n----- missing frames -----")
    sig = [(t, v) for t, v in n_signal.events]
    for prev, nxt in zip(ours, ours[1:]):
        for m in range(prev["seq"] + 1, nxt["seq"]):
            te = prev["t"] + (m - prev["seq"]) * (nxt["t"] - prev["t"]) / (nxt["seq"] - prev["seq"])
            r = seg_near(te, before=0.15)
            s = [v for t, v in sig if te - 0.15 <= t <= te + 0.02]
            sig_txt = f"SIGNAL ok (snr {s[-1]:.1f} dB)" if s else "no SIGNAL"
            if r is None:
                print(f"  seq {m}: not detected at all, {sig_txt}")
            else:
                e = r[0]
                print(f"  seq {m}: detected, {sig_txt}, burst SNR {e['snr']:.1f} dB, gaps {e['gaps']}, "
                      f"length {e['len']} samples, deepest dip {e['min_db']:.1f} dB")


if __name__ == "__main__":
    main()
