#!/usr/bin/env python3
"""Receive a file (e.g. a PNG image) sent by wifi_tx and rebuild it.

The TX cuts the file into equal chunks and sends one chunk per WiFi frame.
If every payload starts with a 4-byte header [chunk index u16][total chunks u16]
(what the current TX sends), the index tells where each chunk belongs.
Otherwise (File Source -> Stream to Tagged Stream -> Tagged Stream to PDU -> WiFi MAC)
the MAC sequence number of each frame tells where its chunk belongs, so lost
frames leave holes in the right place instead of shifting the rest of the file.
If the TX repeats the file (File Source "Repeat: Yes"), holes from one pass are
filled from the next pass.

By default one channel estimator (LS) decodes; --equalizers LS,LMS,COMB,STA runs all four
and the union of their frames is used.

Output folder: run_<date>_<time>/ next to this script
  received.png   the rebuilt file (missing bytes are 0)
  report.txt     how much arrived and how close it is to the original
  frames.npz     every received chunk (seq, time, snr, payload), to rebuild again offline
and received_latest.png next to this script is updated while receiving.

Examples:
  python3 image_rx.py --ref ~/Downloads/input.png
  python3 image_rx.py --rebuild ~/wifi_examples/image_rx/run_20261103_120000/frames.npz --ref ~/Downloads/input.png
"""
import argparse
import hashlib
import io
import os
import shutil
import signal
import sys
import threading
import time
import zlib
from collections import Counter

import numpy as np


OUR_SRC = "23:23:23:23:23:23"
HDR = 24  # 802.11 data header; decode_mac already removed the 4-byte FCS
SIGNATURES = {b"\x89PNG\r\n\x1a\n": "png", b"\xff\xd8\xff": "jpg", b"BM": "bmp"}
BASE = os.path.dirname(os.path.abspath(__file__))  # results go next to this script


# ---------------------------------------------------------------- rebuilding

def unwrap(frames):
    """Turn 12-bit MAC sequence numbers into a growing counter.

    frames: list of (t, seq, payload, snr) in arrival order.
    Returns {session: {useq: (payload, snr)}}. A backward jump of more than 50
    means the TX flowgraph was restarted (seq back to 0), which starts a new session.
    """
    sessions, cur, top = [], None, None  # top = (highest useq so far, its seq)
    for t, seq, payload, snr in frames:
        d = None
        if top is not None:
            d = (seq - top[1]) % 4096
            if d > 2048:
                d -= 4096
        if d is None or d < -50:
            cur, u, top = {}, seq, (seq, seq)
            sessions.append(cur)
        else:
            u = top[0] + d
            if u > top[0]:
                top = (u, seq)
        cur.setdefault(u, (payload, snr))
    return sessions


def png_length(buf, have, start):
    """Length of a PNG starting at `start` if all its chunk headers arrived, else None."""
    p = start + 8
    while p + 8 <= len(buf):
        if not have[p:p + 8].all():
            return None
        n = int.from_bytes(buf[p:p + 4], "big")
        kind = bytes(buf[p + 4:p + 8])
        if n > 2 ** 26 or not kind.isalpha():
            return None
        p += 12 + n
        if kind == b"IEND":
            return p - start
    return None


def indexed_chunks(frames):
    """Detect the TX's own header: [chunk index u16 BE][total chunks u16 BE][data].

    Returns {index: data} and the total, or (None, None) if the frames don't look like that.
    """
    totals = Counter(p[2:4] for _, _, p, _ in frames if len(p) > 4)
    if not totals:
        return None, None
    tot_b, n = totals.most_common(1)[0]
    total = int.from_bytes(tot_b, "big")
    if n < 0.9 * len(frames) or not 0 < total < 65536:
        return None, None
    chunks = {}
    for _, _, p, _ in frames:
        if len(p) > 4 and p[2:4] == tot_b:
            idx = int.from_bytes(p[:2], "big")
            if idx >= total:
                return None, None
            chunks.setdefault(idx, p[4:])
    return chunks, total


def rebuild_indexed(chunks, total, info):
    sizes = Counter(len(d) for i, d in chunks.items() if i != total - 1)
    L = sizes.most_common(1)[0][0] if sizes else len(next(iter(chunks.values())))
    last = chunks.get(total - 1)
    flen = (total - 1) * L + (len(last) if last is not None else L)
    data = np.zeros(flen, np.uint8)
    got = np.zeros(flen, bool)
    for i, d in chunks.items():
        data[i * L:i * L + len(d)] = np.frombuffer(d, np.uint8)
        got[i * L:i * L + len(d)] = True
    head = data[:8].tobytes()
    info.update(chunk=L, size=flen, copies=f"{len(chunks)}/{total} chunks (TX header)",
                kind=next((k for s, k in SIGNATURES.items() if head.startswith(s)), "bin"),
                size_guessed=last is None)
    return data.tobytes(), got, info


def rebuild(frames, ref=None):
    """Put the chunks back together. Returns (data, have, info)."""
    info = {"frames": len(frames)}
    chunks, total = indexed_chunks(frames)
    if chunks:
        return rebuild_indexed(chunks, total, info)
    sessions = unwrap(frames)
    if not sessions:
        return None, None, info
    sizes = Counter(len(p) for s in sessions for p, _ in s.values())
    L = sizes.most_common(1)[0][0]
    info["chunk"] = L

    # each session is one continuous byte stream: chunk useq sits at (useq - first) * L
    copies = []  # (buf, have, start) for every file start found
    kind, flen = None, None
    for s in sessions:
        u0 = min(s)
        n = (max(s) - u0 + 1) * L
        buf = np.zeros(n, np.uint8)
        have = np.zeros(n, bool)
        for u, (p, _) in s.items():
            o = (u - u0) * L
            buf[o:o + len(p)] = np.frombuffer(p, np.uint8)
            have[o:o + len(p)] = True
        raw = buf.tobytes()
        for sig, k in SIGNATURES.items():
            if ref is not None and not ref.startswith(sig):
                continue
            if k == "bmp" and ref is None:
                continue
            pos = raw.find(sig)
            while pos >= 0:
                if have[pos:pos + len(sig)].all():
                    copies.append((buf, have, pos))
                    kind = kind or k
                    if flen is None and k == "png":
                        flen = png_length(buf, have, pos)
                pos = raw.find(sig, pos + 1)
    if ref is not None:
        flen = len(ref)
        kind = kind or "bin"
    info["kind"] = kind
    info["copies"] = len(copies)
    if not copies:
        return None, None, info
    if flen is None:
        # unknown size: up to the next start in the same stream, or to the end of the stream
        flen = 0
        for buf, have, st in copies:
            nxt = [c[2] for c in copies if c[0] is buf and c[2] > st]
            flen = max(flen, (min(nxt) if nxt else len(buf)) - st)
        info["size_guessed"] = True
    info["size"] = flen

    data = np.zeros(flen, np.uint8)
    got = np.zeros(flen, bool)
    for buf, have, st in copies:
        seg = slice(st, min(st + flen, len(buf)))
        m = seg.stop - seg.start
        new = have[seg] & ~got[:m]
        data[:m][new] = buf[seg][new]
        got[:m] |= new
    return data.tobytes(), got, info


def compare(data, got, ref):
    """How close the rebuilt file is to the original."""
    out = {"bytes_received_pct": 100.0 * got.mean()}
    try:
        from PIL import Image, ImageFile
        ImageFile.LOAD_TRUNCATED_IMAGES = True
    except ImportError:
        Image = None
    if ref is not None:
        r = np.frombuffer(ref, np.uint8)
        d = np.frombuffer(data, np.uint8)
        n = min(len(r), len(d))
        out["bytes_correct_pct"] = 100.0 * np.sum(r[:n] == d[:n]) / len(r)
        out["identical"] = data == ref
    out["decodes"] = False
    if Image is None:
        return out
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        out["decodes"] = True
        out["image_size"] = img.size
    except Exception as e:  # noqa: BLE001 - any decoder error just means "broken image"
        out["decode_error"] = str(e)[:120]
        return out
    if ref is not None:
        try:
            a = np.asarray(Image.open(io.BytesIO(ref)).convert("RGB"), np.float64)
            b = np.asarray(img.convert("RGB"), np.float64)
            if a.shape == b.shape:
                out["pixels_exact_pct"] = 100.0 * np.all(a == b, axis=2).mean()
                mse = np.mean((a - b) ** 2)
                out["psnr_db"] = float("inf") if mse == 0 else 10 * np.log10(255 ** 2 / mse)
        except Exception as e:  # noqa: BLE001
            out["compare_error"] = str(e)[:120]
    return out


def png_status(data, got):
    """For a PNG: how far the compressed pixel data is intact (a hole breaks everything after it)."""
    if not data.startswith(b"\x89PNG"):
        return ""
    p, idat_start, idat = 8, None, b""
    while p + 8 <= len(data):
        n = int.from_bytes(data[p:p + 4], "big")
        kind = data[p + 4:p + 8]
        if kind == b"IDAT":
            idat_start = p + 8 if idat_start is None else idat_start
            idat += data[p + 8:p + 8 + n]
        if kind == b"IEND" or n > len(data):
            break
        p += 12 + n
    if idat_start is None:
        return "PNG: no pixel data found"
    holes = np.flatnonzero(~got[idat_start:])
    first = 100.0 * holes[0] / len(idat) if len(holes) else 100.0
    return f"PNG: first {first:.0f}% of the compressed pixel data is complete (rows after the first hole are lost)"


def report(frames, ref, out_dir, final=False):
    data, got, info = rebuild(frames, ref)
    lines = [f"frames received: {info['frames']}"]
    if data is None:
        lines.append(f"start of the file not received yet ({info.get('copies', 0)} copies found)")
        return "\n".join(lines), None
    m = compare(data, got, ref)
    lines.append(f"chunk size {info['chunk']} bytes, file type {info['kind']}, size {info['size']} bytes"
                 + (" (guessed)" if info.get("size_guessed") else "") + f", copies seen {info['copies']}")
    missing_chunks = int(np.ceil((~got).sum() / info["chunk"]))
    lines.append(f"bytes received: {m['bytes_received_pct']:.2f}%  (about {missing_chunks} chunks missing)")
    if "bytes_correct_pct" in m:
        lines.append(f"bytes identical to original: {m['bytes_correct_pct']:.2f}%"
                     + ("  -> FILE IS 100% IDENTICAL" if m["identical"] else ""))
    ps = png_status(data, got)
    if ps and not m.get("identical"):
        lines.append(ps)
    if m["decodes"]:
        lines.append(f"image opens: yes, {m['image_size'][0]}x{m['image_size'][1]}")
        if "pixels_exact_pct" in m:
            lines.append(f"pixels exactly correct: {m['pixels_exact_pct']:.2f}%   PSNR: {m['psnr_db']:.1f} dB")
    else:
        lines.append(f"image opens: no ({m.get('decode_error', '')})")
    os.makedirs(out_dir, exist_ok=True)
    name = f"received.{info['kind'] if info['kind'] in ('png', 'jpg', 'bmp') else 'bin'}"
    path = os.path.join(out_dir, name)
    with open(path, "wb") as f:
        f.write(data)
    shutil.copyfile(path, os.path.join(BASE, "received_latest" + os.path.splitext(name)[1]))
    if final:
        lines.append(f"saved: {path}")
    return "\n".join(lines), m


# ---------------------------------------------------------------- receiver

def run_receiver(a, ref, out_dir):
    import pmt
    from gnuradio import blocks, fft, gr, uhd
    from gnuradio.fft import window

    import ieee802_11

    frames, lock = [], threading.Lock()
    t0 = time.time()

    class Collector(gr.basic_block):
        def __init__(self):
            gr.basic_block.__init__(self, name="collector", in_sig=None, out_sig=None)
            self.message_port_register_in(pmt.intern("in"))
            self.set_msg_handler(pmt.intern("in"), self.handle)

        def handle(self, msg):
            meta, blob = pmt.car(msg), pmt.cdr(msg)
            data = bytes(pmt.u8vector_elements(blob))
            if len(data) <= HDR or ":".join(f"{x:02x}" for x in data[10:16]) != OUR_SRC:
                return
            snr = pmt.dict_ref(meta, pmt.intern("snr"), pmt.PMT_NIL)
            snr = float("nan") if pmt.is_null(snr) else pmt.to_python(snr)
            seq = (data[22] | data[23] << 8) >> 4
            with lock:
                frames.append((time.time() - t0, seq, data[HDR:], snr))

    tb = gr.top_block()
    if a.input_file:
        # recorded samples (e.g. from wifi_tx_headless.py --out) plus a little noise, as fast as the CPU allows
        fsrc = blocks.file_source(gr.sizeof_gr_complex, a.input_file, False)
        src = blocks.add_cc()
        tb.connect(fsrc, (src, 0))
        n = os.path.getsize(a.input_file) // gr.sizeof_gr_complex
        from gnuradio import analog
        tb.connect(analog.noise_source_c(analog.GR_GAUSSIAN, a.file_noise, 0), blocks.head(gr.sizeof_gr_complex, n), (src, 1))
        print(f"RX from file {a.input_file} (noise amplitude {a.file_noise})", flush=True)
    else:
        src = uhd.usrp_source(f"addr={a.addr}", uhd.stream_args(cpu_format="fc32", args="", channels=[0]))
        src.set_samp_rate(a.rate)
        src.set_time_now(uhd.time_spec(time.time()), uhd.ALL_MBOARDS)
        src.set_center_freq(uhd.tune_request(a.freq), 0)
        src.set_antenna(a.ant, 0)
        src.set_normalized_gain(a.gain, 0)
        print(f"RX addr={a.addr} ant={src.get_antenna(0)} freq={src.get_center_freq(0)/1e6:.3f} MHz "
              f"rate={src.get_samp_rate()/1e6:.1f} MS/s gain={src.get_gain(0):.1f} dB (norm {a.gain})", flush=True)

    # same receiver as wifi_rx.grc
    window_size, sync_length = 48, 320
    mag2 = blocks.complex_to_mag_squared(1)
    avg_pwr = blocks.moving_average_ff(window_size + 16, 1, 4000, 1)
    delay16 = blocks.delay(gr.sizeof_gr_complex, 16)
    conj = blocks.conjugate_cc()
    mult = blocks.multiply_vcc(1)
    avg_corr = blocks.moving_average_cc(window_size, 1, 4000, 1)
    corr_mag = blocks.complex_to_mag(1)
    divide = blocks.divide_ff(1)
    sync_short = ieee802_11.sync_short(0.56, 2, False, False)
    delay_long = blocks.delay(gr.sizeof_gr_complex, sync_length)
    sync_long = ieee802_11.sync_long(sync_length, False, False)
    s2v = blocks.stream_to_vector(gr.sizeof_gr_complex, 64)
    fft64 = fft.fft_vcc(64, True, window.rectangular(64), True, 1)
    tb.connect(src, mag2, avg_pwr, (divide, 1))
    tb.connect(src, delay16, conj, (mult, 1))
    tb.connect(src, (mult, 0))
    tb.connect(mult, avg_corr, corr_mag, (divide, 0))
    tb.connect(delay16, (sync_short, 0))
    tb.connect(avg_corr, (sync_short, 1))
    tb.connect(divide, (sync_short, 2))
    tb.connect(sync_short, delay_long, (sync_long, 1))
    tb.connect(sync_short, (sync_long, 0))
    tb.connect(sync_long, s2v, fft64)
    col = Collector()
    for name in a.equalizers.upper().split(","):  # same samples, one decoder per equalizer; duplicates are dropped later
        eq = ieee802_11.frame_equalizer(getattr(ieee802_11, name), a.freq, a.rate, False, False)  # works on GR 3.8 and 3.10
        dec = ieee802_11.decode_mac(False, False)
        tb.connect(fft64, eq, dec)
        tb.msg_connect((dec, "out"), (col, "in"))

    stop = {"now": False}
    signal.signal(signal.SIGINT, lambda *_: stop.update(now=True))
    signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
    tb.start()
    print(f"listening... results go to {out_dir}  (Ctrl+C to stop)", flush=True)
    last_status, done_at = time.time(), None
    if a.input_file:  # the flowgraph ends by itself at the end of the file
        finished = threading.Event()
        threading.Thread(target=lambda: (tb.wait(), finished.set()), daemon=True).start()
        while not finished.is_set() and not stop["now"]:
            time.sleep(0.2)
        stop["now"] = True
    while not stop["now"] and time.time() - t0 < a.secs:
        time.sleep(0.2)
        if time.time() - last_status < a.status_secs:
            continue
        last_status = time.time()
        with lock:
            snap = list(frames)
        if not snap:
            print(f"[{time.time()-t0:6.0f}s] no frames from wifi_tx yet", flush=True)
            continue
        txt, m = report(snap, ref, out_dir)
        seqs = sorted({s for _, s, _, _ in snap})
        print(f"[{time.time()-t0:6.0f}s] last seq {snap[-1][1]}, {len(seqs)} different seqs | "
              + " | ".join(txt.splitlines()[1:3]), flush=True)
        complete = m is not None and m["bytes_received_pct"] >= 100.0
        if complete and done_at is None:
            done_at = time.time()
            print("whole file received", flush=True)
        if done_at and a.stop_when_complete:
            break
    tb.stop()
    tb.wait()
    with lock:
        return list(frames)


def save_frames(frames, path):
    np.savez_compressed(path, t=np.array([f[0] for f in frames]), seq=np.array([f[1] for f in frames]),
                        snr=np.array([f[3] for f in frames]),
                        payload=np.array([f[2] for f in frames], dtype=object))


def load_frames(path):
    z = np.load(path, allow_pickle=True)
    return [(float(t), int(s), bytes(p), float(n)) for t, s, p, n in zip(z["t"], z["seq"], z["payload"], z["snr"])]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--addr", default="192.168.10.100")
    p.add_argument("--freq", type=float, default=5.89e9)
    p.add_argument("--rate", type=float, default=10e6)
    p.add_argument("--gain", type=float, default=0.8, help="normalized 0..1")
    p.add_argument("--ant", default="TX/RX")
    p.add_argument("--secs", type=float, default=3600)
    p.add_argument("--status-secs", type=float, default=10)
    p.add_argument("--ref", default=os.path.expanduser("~/Downloads/input.png"),
                   help="original file, only used to measure accuracy ('' to skip)")
    p.add_argument("--stop-when-complete", action="store_true", help="stop as soon as every byte arrived")
    p.add_argument("--rebuild", default="", help="rebuild from a saved frames.npz instead of receiving")
    p.add_argument("--input-file", default="", help="decode recorded samples (complex64) instead of a USRP")
    p.add_argument("--file-noise", type=float, default=0.001, help="noise amplitude added to --input-file samples")
    p.add_argument("--equalizers", default="LS",
                   help="decoders to run in parallel, e.g. LS,LMS,COMB,STA (more CPU)")
    a = p.parse_args()

    ref = None
    if a.ref and os.path.exists(a.ref):
        ref = open(a.ref, "rb").read()
        print(f"reference: {a.ref} ({len(ref)} bytes, md5 {hashlib.md5(ref).hexdigest()})")
    if a.rebuild:
        out_dir = os.path.dirname(os.path.abspath(a.rebuild))
        frames = load_frames(a.rebuild)
    else:
        out_dir = os.path.join(BASE, time.strftime("run_%Y%m%d_%H%M%S"))
        os.makedirs(out_dir, exist_ok=True)
        frames = run_receiver(a, ref, out_dir)
        if frames:
            save_frames(frames, os.path.join(out_dir, "frames.npz"))
    snrs = [f[3] for f in frames if f[3] == f[3]]
    txt, _ = report(frames, ref, out_dir, final=True)
    if snrs:
        txt += f"\nSNR median {np.median(snrs):.1f} dB (min {min(snrs):.1f}, max {max(snrs):.1f})"
    print("\n===== result =====\n" + txt)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "report.txt"), "w") as f:
        f.write(txt + "\n")


if __name__ == "__main__":
    main()
