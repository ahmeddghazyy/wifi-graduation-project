"""Measures the last finished job of link_turbo.py (receiver started with --measure). Runs on the RX board after the ACK.

    python3 measure.py <slots in sending order, e.g. 0,1,2>       ->  one line: MEASURED {json}

Reads /dev/shm/link/job.pkl and train*.bin. Everything in the result is measured on the received samples and packets:
  SNR   per packet, from its two training symbols (L-LTF): what both have in common is signal, their difference is noise
        and interference. It sees the first 64 us of a packet, not what hits it later.
  BER   the damaged packets are compared bit by bit with the right ones (known after the repair, the MD5 is correct).
"""
import json
import math
import pickle
import sys

import numpy as np

import link_turbo as T
from link import WORK

FS, NFFT, BLK, PAD = 5e6, 64, 20, 20
LTF = np.array([1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1, 1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1, 0,
                1, -1, -1, 1, 1, -1, 1, -1, 1, -1, -1, -1, -1, -1, 1, 1, -1, -1, 1, -1, 1, -1, 1, 1, 1, 1], float)
BINS = np.arange(-26, 27)
USED = BINS[BINS != 0] % NFFT
NDBPS = (26, 52, 78, 104, 156, 208, 234, 260)
ONES = np.array([bin(i).count("1") for i in range(256)], np.uint8)


def samples_of(psdu, mcs):
    """20 MHz short-GI packet, as pynq_tx.ht_samples()."""
    return 720 + 72 * -(-(8 * (psdu + 4) + 22) // NDBPS[mcs])


def reference():
    f = np.zeros(NFFT, complex)
    f[BINS % NFFT] = LTF
    return np.fft.ifft(f) * NFFT / math.sqrt(52)


def find_start(x, lens, period):
    """x: samples of a train, lens: length of every burst -> position of the first burst (+- BLK) and the power per block."""
    n = len(x) // BLK
    p = (np.abs(x[:n * BLK]) ** 2).reshape(n, BLK).mean(1)
    lp = np.log10(p + 1)
    per, total = period / BLK, int(math.ceil(len(lens) * period / BLK))
    mask = np.full(total, -1.0)
    for i, ln in enumerate(lens):
        s = int(round(i * per))
        mask[s:s + ln // BLK] = 1
    mask[mask > 0] /= (mask > 0).sum()
    mask[mask < 0] /= (mask < 0).sum()
    size = 1 << int(math.ceil(math.log(n + 2 * total, 2)))
    y = np.concatenate((np.full(total, lp.min()), lp))
    c = np.fft.irfft(np.fft.rfft(y, size) * np.conj(np.fft.rfft(mask, size)), size)[:len(y)]
    return (int(np.argmax(c)) - total) * BLK, p


def snr(x, at, ref):
    """x around a burst whose first sample is about `at` -> (SNR dB, frequency offset Hz, start) or None."""
    a = at + 192 - 48
    if a < 0 or a + 256 > len(x):
        return None
    w = x[a:a + 240]
    c = np.abs(np.correlate(w, ref, "valid"))                    # 177 positions
    c = c[:112] + c[64:176]
    k = a + int(np.argmax(c))
    y = x[k - 4:k + 124]
    if k < 4 or len(y) < 128:
        return None
    cfo = float(np.angle(np.vdot(y[:64], y[64:]))) / (2 * math.pi * NFFT) * FS
    y = y * np.exp(-2j * math.pi * cfo / FS * np.arange(128))
    f1, f2 = np.fft.fft(y[:64])[USED], np.fft.fft(y[64:])[USED]
    noise = float((np.abs(f1 - f2) ** 2).mean()) / 2
    both = float((np.abs(f1) ** 2 + np.abs(f2) ** 2).mean()) / 2
    return 10 * math.log10(max(both - noise, 1e-9) / max(noise, 1e-9)), cfo, k - 192


def entropy(b):
    n = np.bincount(np.frombuffer(b, np.uint8), minlength=256) / float(len(b))
    n = n[n > 0]
    return float(-(n * np.log2(n)).sum())


def measure(job, order):
    a, ref = job["args"], reference()
    size = T.H_PKT.size
    files, packets = {}, {}                                       # packets: (slot, group, number) -> its true payload
    first = []
    for s in order:
        blob = job["blobs"][s][1]
        pay = job["payload"]
        pk, n1, _ = T.split(blob, pay, a["spare"], a["reserve"])
        ids = [(s, g, i) for g, i, _, _ in pk]
        first += ids[:n1]
        packets.update({(s, g, i): p for g, i, _, p in pk})
        files[s] = dict(slot=s, blob=len(blob), data=sum(i < k for _, i, k, _ in pk), first=n1, got=0, got_data=0)
    data = {(s, g, i) for s in order for g, i, k, _ in T.split(job["blobs"][s][1], pay, a["spare"], a["reserve"])[0] if i < k}
    period = int(round(a["interval"] * 1e-3 * FS))
    whole = [None, None] + first + [None]                         # hello, hello, all files, hello
    lens = [samples_of(24 + 3, a["fb_mcs"]) if w is None else samples_of(24 + size + pay, a["mcs"]) for w in whole]
    out = dict(points=[], files=files, first_sent=len(first), trains=len(job["trains"]), cfo=None, level=None, noise=None)
    seen_first = False
    err_bits = all_bits = matched = lost_bits = 0
    for no, t in enumerate(job["trains"]):
        got = set(t["got"])
        full = not seen_first and len(t["got"]) + len(t["broken"]) > len(first) // 2
        if full:
            seen_first = True
            damaged = {}
            todo = [k for k in first if k not in got]
            if todo:
                m = np.frombuffer(b"".join(packets[k] for k in todo), np.uint8).reshape(len(todo), pay)
                for b in t["broken"]:
                    if len(b) == size + pay:
                        e = ONES[np.bitwise_xor(m, np.frombuffer(b, np.uint8, offset=size))].sum(1)
                        j = int(np.argmin(e))
                        if e[j] < 0.25 * 8 * pay:
                            damaged[todo[j]] = min(int(e[j]), damaged.get(todo[j], 1 << 30))
            for k in first:
                if k in got:
                    files[k[0]]["got"] += 1
                    files[k[0]]["got_data"] += k in data
                    all_bits += 8 * pay
                elif k in damaged:
                    err_bits, all_bits, matched = err_bits + damaged[k], all_bits + 8 * pay, matched + 1
                if k in data and k not in got:                    # without parity and ARQ this packet would be a hole of zeros
                    lost_bits += int(ONES[np.frombuffer(packets[k], np.uint8)].sum())
            out.update(first_got=sum(k in got for k in first), first_damaged=matched, first_missing=len(todo) - matched, calls=t["calls"])
        if not t["samples"]:
            continue
        raw = np.fromfile(t["samples"], np.int8).astype(np.float32)
        x = raw[0::2] + 1j * raw[1::2]
        if full:
            begin, power = find_start(x, lens, period)
            names = whole
        else:                                                    # a short round: only the packets that are clearly there
            n = len(x) // BLK
            power = (np.abs(x[:n * BLK]) ** 2).reshape(n, BLK).mean(1)
            on = power > 16 * max(np.percentile(power, 10), 1)
            edge = np.flatnonzero(on[1:] & ~on[:-1]) + 1
            begin = [int(e) * BLK for e in edge if on[e:e + 100].mean() > .9]
            begin = [b for i, b in enumerate(begin) if i == 0 or b - begin[i - 1] > period // 2]
            names = [None] * len(begin)
        pts, drift = [], 0
        for i, name in enumerate(names):
            at = begin[i] if isinstance(begin, list) else begin + PAD + i * period + drift
            r = snr(x, at, ref)
            if r is None:
                continue
            state = 2 if name is None else 1 if name in got else 0       # 1 received, 0 lost, 2 not a data packet / not known
            if state == 1 and not isinstance(begin, list):
                drift += max(-4, min(4, r[2] - at))               # the clocks of the two USRPs differ a little
            pts.append((round(i * a["interval"] if full else (begin[i] - begin[0]) / FS * 1e3, 2), round(r[0], 2), state, name[0] if name else -1, no + 1, r[1]))
        ok = [p for p in pts if p[2] == 1]
        if full and ok:
            out["cfo"] = float(np.median([p[5] for p in ok]))
            out["level"] = float(10 * np.log10(np.percentile(power, 60) / 127.0 ** 2))
            out["noise"] = float(10 * np.log10(max(np.percentile(power, 2), 1e-3) / 127.0 ** 2))
        out["points"] += [(p[0] + (t["first"] - job["trains"][0]["first"]) / FS * 1e3,) + p[1:5] for p in pts]
    n_data = sum(8 * f["blob"] for f in files.values())
    out.update(ber_received=err_bits / all_bits if all_bits else None, ber_first=lost_bits / n_data if seen_first else None,
               payload=pay, mcs=a["mcs"], interval=a["interval"], freq=a["freq"], rate=a["rate"])
    for s in order:
        blob = job["blobs"][s][1]
        if blob[:4] == T.L.SEALED:
            c = blob[16:]
            d = np.frombuffer(plain(a["out_dir"], s), np.uint8)
            files[s].update(entropy_file=entropy(d.tobytes()), entropy_cipher=entropy(c),
                            changed=float(ONES[d ^ np.frombuffer(c, np.uint8)[32:32 + len(d)]].sum()) / (8 * len(d)))
    out["files"] = [files[s] for s in order]
    return out


def plain(folder, slot):
    return max(T.Path(folder).glob("received_%d.*" % slot), key=lambda p: p.stat().st_mtime).read_bytes()


def main():
    job = pickle.loads((WORK / "job.pkl").read_bytes())
    print("MEASURED " + json.dumps(measure(job, [int(x) for x in sys.argv[1].split(",")])))


if __name__ == "__main__":
    main()
