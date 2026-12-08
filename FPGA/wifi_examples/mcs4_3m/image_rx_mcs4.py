#!/usr/bin/env python3
"""Receiver (RX laptop): get the image sent by tx_mcs4.py (16-QAM 3/4, channel 36) and rebuild it.

Start it BEFORE the transmitter. It stops by itself a few seconds after the last
frame. RX gain comes from best_gains.json (written by rx_gain_sweep.py).

  python3 image_rx_mcs4.py

Results go to run_<date>_<time>/ next to this script:
  received.png       the rebuilt image
  report.txt         settings, packet error rate, SNR, EVM, accuracy against the original
  constellation.png  the received 16-QAM points (compare with Phase 1)
  frames.npz         every frame, to rebuild again without the radio:
                       python3 image_rx_mcs4.py --rebuild run_<date>_<time>/frames.npz
"""
import argparse
import hashlib
import json
import math
import os
import signal
import sys
import threading
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import rebuild as R  # noqa: E402
import wifi_common as W  # noqa: E402


def per_stats(frames):
    """(sent, received) counted from the MAC sequence numbers of the frames of one decoder."""
    sent = got = 0
    for s in R.unwrap(frames):
        if s:
            sent += max(s) - min(s) + 1
            got += len(s)
    return sent, got


def best_gains():
    p = os.path.join(HERE, "best_gains.json")
    if os.path.exists(p):
        return json.load(open(p))
    return None


def draw_constellation(points, evm, path, note):
    """Received points (blue) over the 16 ideal points."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ink, muted, grid, surface, blue = "#0b0b0b", "#52514e", "#e6e5e1", "#fcfcfb", "#2a78d6"
    if len(points) > 20000:
        points = points[np.linspace(0, len(points) - 1, 20000).astype(int)]
    lv = np.array([-3, -1, 1, 3]) / math.sqrt(10)
    ix, iy = np.meshgrid(lv, lv)
    fig, ax = plt.subplots(figsize=(6.4, 6.6), dpi=150)
    fig.patch.set_facecolor(surface)
    ax.set_facecolor(surface)
    ax.set_axisbelow(True)
    ax.grid(color=grid, linewidth=0.8)
    ax.scatter(points.real, points.imag, s=3, color=blue, alpha=0.25, linewidths=0, label="received symbols", rasterized=True)
    ax.scatter(ix, iy, s=46, marker="+", color=ink, linewidths=1.4, label="ideal 16-QAM points")
    ax.set_xlim(-1.45, 1.45)
    ax.set_ylim(-1.45, 1.45)
    ax.set_aspect("equal")
    ax.set_xlabel("In-phase", color=muted)
    ax.set_ylabel("Quadrature", color=muted)
    ax.tick_params(colors=muted, length=0)
    for s in ax.spines.values():
        s.set_color(grid)
    ax.set_title(f"Received 16-QAM rate 3/4 constellation, EVM {evm:.1f} dB", color=ink, fontsize=12, loc="left", pad=30)
    ax.text(0, 1.045, note, transform=ax.transAxes, color=muted, fontsize=8.5)
    lg = ax.legend(loc="lower center", bbox_to_anchor=(0.5, -0.19), ncol=2, frameon=False, fontsize=9, markerscale=2.2)
    for t in lg.get_texts():
        t.set_color(ink)
    for h in (getattr(lg, "legend_handles", None) or lg.legendHandles):   # name depends on the matplotlib version
        h.set_alpha(1)
    fig.tight_layout()
    fig.savefig(path, facecolor=surface)
    plt.close(fig)


def receive(a, ref, out_dir):
    from gnuradio import blocks, gr
    import rx_core

    tb = gr.top_block()
    if a.input_file:
        from gnuradio import analog
        fsrc = blocks.file_source(gr.sizeof_gr_complex, a.input_file, False)
        thr = blocks.throttle(gr.sizeof_gr_complex, a.rate)
        src = blocks.add_cc()
        n = os.path.getsize(a.input_file) // gr.sizeof_gr_complex
        tb.connect(fsrc, thr, (src, 0))
        tb.connect(analog.noise_source_c(analog.GR_GAUSSIAN, a.file_noise, 0), blocks.head(gr.sizeof_gr_complex, n), (src, 1))
    else:
        src = rx_core.usrp_source(a.addr, a.freq, a.rate, a.gain, a.ant, a.lo_offset)
    gain_db = src.get_gain(0) if not a.input_file else 0.0
    t0 = time.time()
    rx = rx_core.Receiver(tb, src, a.freq, a.rate, a.equalizers, t0=t0)

    stop = {"now": False}
    signal.signal(signal.SIGINT, lambda *_: stop.update(now=True))
    signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
    tb.start()
    print(f"listening... start the transmitter now. Results go to {out_dir}  (Ctrl+C to stop)", flush=True)
    finished = threading.Event()
    if a.input_file:
        threading.Thread(target=lambda: (tb.wait(), finished.set()), daemon=True).start()

    def image_frames(col):
        return [f for f in list(col.frames) if not W.unpack_sweep(f["payload"])]

    tuples = lambda fr: [(f["t"], f["seq"], f["payload"], f["snr"]) for f in fr]  # noqa: E731
    last, told = time.time(), False
    while not stop["now"] and time.time() - t0 < a.secs and not finished.is_set():
        time.sleep(0.2)
        fr = image_frames(rx.collector)
        now = time.time()
        if fr and a.idle_stop and (now - t0) - fr[-1]["t"] > a.idle_stop:
            break
        if not fr and not told and len(rx.collector.frames):
            print("the transmitter is running in --sweep mode, waiting for the image", flush=True)
            told = True
        if now - last < a.status_secs:
            continue
        last = now
        if not fr:
            print(f"[{now-t0:5.0f}s] no image frames yet ({len(rx.tap.frames)} SIGNAL fields seen, "
                  f"{rx.collector.others} frames of other networks)", flush=True)
            continue
        sent, got = per_stats(tuples(fr))
        union = [t for c in rx.by_eq.values() for t in tuples(image_frames(c))]
        chunks, total = R.indexed_chunks(union)
        have = f"{len(chunks)}/{total} chunks" if chunks else "-"
        print(f"[{now-t0:5.0f}s] frames {got}/{sent}  SNR {np.median([f['snr'] for f in fr[-50:]]):.1f} dB  "
              f"level {np.median([f['level'] for f in fr[-50:]]):.0f} dBFS  image {have}", flush=True)
    tb.stop()
    tb.wait()

    rx.attach_evm()
    by_eq = {k: image_frames(c) for k, c in rx.by_eq.items()}
    main_fr = by_eq[next(iter(by_eq))]
    # constellation points: data symbols of the CRC-correct frames still in memory
    pts = np.zeros(0, np.complex64)
    if main_fr and rx.evm.last:
        base = rx.evm.last[0][0]
        X = np.concatenate([x for _, x in rx.evm.last])
        psdu = {(f["snr"], f["beta"], f["cfo"]): f["psdu"] for f in rx.tap.frames}
        sel = []
        for f in main_fr:
            if f.get("off") is not None and f["off"] >= base and f["enc"] == rx_core.QAM16:
                k = W.n_symbols(psdu[(f["snr"], f["beta"], f["cfo"])], f["enc"])
                sel.append(X[f["off"] - base:f["off"] - base + k].ravel())
        pts = np.concatenate(sel) if sel else pts
    signal_ok = sum(1 for f in rx.tap.frames if f["enc"] == rx_core.QAM16 and f["psdu"] in
                    {len(g["payload"]) + W.MAC_HDR + W.FCS for g in main_fr})
    return by_eq, pts, gain_db, dict(signal_ok=signal_ok, secs=time.time() - t0)


def main():
    best = best_gains()
    p = argparse.ArgumentParser(formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument("--gain", type=float, default=best["rx_gain"] if best else 0.5, help="RX normalized gain 0..1")
    p.add_argument("--freq", type=float, default=W.FREQ)
    p.add_argument("--rate", type=float, default=W.RATE)
    p.add_argument("--addr", default=W.RX_ADDR)
    p.add_argument("--ant", default="TX/RX")
    p.add_argument("--lo-offset", type=float, default=W.RX_LO_OFFSET)
    p.add_argument("--equalizers", default="LS,STA", help="decoders run in parallel; the first one is the reported PER")
    p.add_argument("--secs", type=float, default=3600)
    p.add_argument("--idle-stop", type=float, default=5, help="stop this many seconds after the last frame (0 = never)")
    p.add_argument("--status-secs", type=float, default=3)
    p.add_argument("--ref", default=os.path.join(HERE, "input.png"), help="original file, only used to measure accuracy")
    p.add_argument("--rebuild", default="", help="rebuild from a saved frames.npz instead of receiving")
    p.add_argument("--input-file", default="", help="offline test: decode samples from this file")
    p.add_argument("--file-noise", type=float, default=0.001)
    a = p.parse_args()

    ref = None
    if a.ref and os.path.exists(a.ref):
        ref = open(a.ref, "rb").read()
        print(f"reference: {a.ref} ({len(ref)} bytes, md5 {hashlib.md5(ref).hexdigest()})")
    lines = []
    if a.rebuild:
        out_dir = os.path.dirname(os.path.abspath(a.rebuild))
        z = np.load(a.rebuild, allow_pickle=True)
        union = [(float(t), int(s), bytes(pl), float(n)) for t, s, pl, n in zip(z["t"], z["seq"], z["payload"], z["snr"])]
    else:
        src_txt = "best_gains.json" if best and a.gain == best["rx_gain"] else "command line / default"
        print(f"RX gain {a.gain} ({src_txt})")
        out_dir = os.path.join(HERE, time.strftime("run_%Y%m%d_%H%M%S"))
        os.makedirs(out_dir, exist_ok=True)
        by_eq, pts, gain_db, info = receive(a, ref, out_dir)
        union, known = [], set()      # every frame once, even if several decoders got it
        for k, fr in by_eq.items():
            for f in fr:
                if (f["seq"], f["payload"]) not in known:
                    known.add((f["seq"], f["payload"]))
                    union.append((f["t"], f["seq"], f["payload"], f["snr"]))
        main_fr = by_eq[next(iter(by_eq))]
        lines.append(f"channel {a.freq/1e6:.0f} MHz, {a.rate/1e6:g} MHz wide, RX gain {a.gain} ({gain_db:.1f} dB)")
        encs = sorted({W.ENCODINGS[f["enc"]] for f in main_fr})
        if encs:
            lines.append(f"modulation seen: {', '.join(encs)}" + ("" if encs == [W.ENCODING] else f"   <-- expected {W.ENCODING}"))
        for k, fr in by_eq.items():
            s, g = per_stats([(f["t"], f["seq"], f["payload"], f["snr"]) for f in fr])
            if s:
                lines.append(f"packets with {k}: {g} received of {s}, PER {100*(1-g/s):.2f}%")
        if len(by_eq) > 1 and union:
            s, g = per_stats(sorted(union))
            lines.append(f"packets with any of them: {g} received of {s}, PER {100*(1-g/s):.2f}%")
        if main_fr:
            psdu = len(main_fr[0]["payload"]) + W.MAC_HDR + W.FCS
            lines.append(f"PSDU {psdu} bytes = {8*psdu} bits (Phase 1: 8192 bits, PER 2% on the TGn simulation)")
            med = lambda k: float(np.nanmedian([f[k] for f in main_fr]))  # noqa: E731
            lo_ = lambda k: float(np.nanmin([f[k] for f in main_fr]))  # noqa: E731
            lines.append(f"SNR median {med('snr'):.1f} dB (min {lo_('snr'):.1f})   EVM median {med('evm'):.1f} dB   "
                         f"level {med('level'):.0f} dBFS   frequency offset {med('cfo')/1e3:+.1f} kHz   "
                         f"channel ripple {med('flat'):.1f} dB")
            if not a.input_file and best and best.get("tx_gain") is not None:
                meas = W.rx_dbm(med("level"), gain_db)
                lines.append(f"received power about {meas:.0f} dBm; free space at {W.DISTANCE_M:g} m predicts about "
                             f"{W.expected_rx_dbm(best['tx_gain'], best.get('scale', W.SCALE), a.freq):.0f} dBm for TX gain "
                             f"{best['tx_gain']:.1f} (+-8 dB)")
            np.savez_compressed(os.path.join(out_dir, "frames.npz"),
                                t=np.array([x[0] for x in union]), seq=np.array([x[1] for x in union]),
                                snr=np.array([x[3] for x in union]),
                                payload=np.array([x[2] for x in union], dtype=object))
            if len(pts):
                evm = med("evm")
                draw_constellation(pts, evm, os.path.join(out_dir, "constellation.png"),
                                   f"{a.freq/1e6:.0f} MHz, {a.rate/1e6:g} MHz channel, {W.DISTANCE_M:g} m, "
                                   f"SNR {med('snr'):.1f} dB, {len(main_fr)} packets")
                lines.append(f"saved {os.path.join(out_dir, 'constellation.png')}")
    txt, _ = R.report(sorted(union), ref, out_dir, final=True) if union else ("frames received: 0", None)
    out = "\n".join(lines + [txt])
    print("\n===== result =====\n" + out)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "report.txt"), "w") as f:
        f.write(out + "\n")
    if not union:
        print("nothing decoded. Run rx_gain_sweep.py on this laptop and  python3 tx_mcs4.py --sweep  on the TX laptop first.")


if __name__ == "__main__":
    main()
