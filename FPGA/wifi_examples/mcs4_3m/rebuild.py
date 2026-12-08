#!/usr/bin/env python3
"""Puts the received chunks back together and measures how close the file is to the original.

Copied unchanged from ../image_rx/image_rx.py (the version used in the 3 November run).
frames are tuples (time, MAC sequence number, payload, snr).
"""
import io
import os
import shutil
from collections import Counter

import numpy as np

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
