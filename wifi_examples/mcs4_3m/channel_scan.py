#!/usr/bin/env python3
"""Receive-only survey: which standard WiFi channel is the cleanest right now?

Tunes the RX USRP to every standard channel we are allowed to use, captures a
10 MHz slice several times, and reports how busy it is. Nothing is transmitted.

Columns
  floor   quiet-time power (5th percentile), dBFS
  max     strongest 16 us block seen, dBFS
  busy    % of the time the power is more than 6 dB above the quiet floor
  hit@X   % of 0.5 ms windows (about one of our frames) that contain something
          stronger than X dBFS. This is the chance that a frame is disturbed by
          interference of that strength.

Example:
  python3 channel_scan.py
"""
import argparse
import csv
import os
import time

import numpy as np

BASE = os.path.dirname(os.path.abspath(__file__))

# Standard channels inside the bands Linux's regulatory database lists for Egypt
# without DFS: 2402-2484 MHz and 5150-5250 MHz. 5260 is added only as a reference
# (the campus access point), we do not transmit there.
CH24 = [(n, 2407e6 + 5e6 * n) for n in range(1, 14)]
CH5 = [(36, 5180e6), (40, 5200e6), (44, 5220e6), (48, 5240e6)]
REF = [(52, 5260e6)]

BLK_US = 16
FRAME_MS = 0.5


def capture(usrp, streamer, uhd, n_total, rate, settle=0.05):
    chunk = streamer.get_max_num_samps() * 50
    buf = np.zeros((1, chunk), dtype=np.complex64)
    md = uhd.types.RXMetadata()
    skip = int(settle * rate)
    cmd = uhd.types.StreamCMD(uhd.types.StreamMode.num_done)
    cmd.num_samps = n_total + skip
    cmd.stream_now = True
    streamer.issue_stream_cmd(cmd)
    out = np.empty(n_total, dtype=np.complex64)
    got, skipped, errs = 0, 0, 0
    while got < n_total:
        n = streamer.recv(buf, md, 3.0)
        if md.error_code != uhd.types.RXMetadataErrorCode.none:
            errs += 1
            if md.error_code == uhd.types.RXMetadataErrorCode.timeout:
                break
            continue
        d = buf[0, :n]
        if skipped < skip:
            k = min(n, skip - skipped)
            skipped += k
            d = d[k:]
        m = min(len(d), n_total - got)
        out[got:got + m] = d[:m]
        got += m
    return out[:got], errs


def block_db(x, rate):
    blk = int(rate * BLK_US * 1e-6)
    nb = len(x) // blk
    p = np.mean(np.abs(x[:nb * blk].reshape(nb, blk)) ** 2, axis=1) + 1e-20
    return 10 * np.log10(p)


def hit_pct(list_db, thr):
    """% of FRAME_MS windows that contain at least one block above thr."""
    w = int(round(FRAME_MS * 1000 / BLK_US))
    bad = tot = 0
    for db in list_db:
        hot = (db > thr).astype(np.int32)
        c = np.concatenate([[0], np.cumsum(hot)])
        s = c[w:] - c[:-w]
        bad += int(np.sum(s > 0))
        tot += len(s)
    return 100.0 * bad / max(tot, 1)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--addr", default="192.168.10.100")
    p.add_argument("--ant", default="TX/RX")
    p.add_argument("--rate", type=float, default=10e6)
    p.add_argument("--gain", type=float, default=0.5, help="normalized 0..1")
    p.add_argument("--secs", type=float, default=0.5, help="seconds per capture")
    p.add_argument("--passes", type=int, default=4)
    p.add_argument("--band", choices=["2.4", "5", "all"], default="all")
    p.add_argument("--extra", default="", help="extra centre frequencies in Hz, comma separated")
    a = p.parse_args()

    import uhd
    chans = []
    if a.band in ("2.4", "all"):
        chans += CH24
    if a.band in ("5", "all"):
        chans += CH5 + REF
    chans += [(0, float(f)) for f in a.extra.split(",") if f]

    usrp = uhd.usrp.MultiUSRP(f"addr={a.addr}")
    usrp.set_rx_rate(a.rate, 0)
    usrp.set_rx_antenna(a.ant, 0)
    usrp.set_normalized_rx_gain(a.gain, 0)
    rate = usrp.get_rx_rate(0)
    sa = uhd.usrp.StreamArgs("fc32", "sc16")
    sa.channels = [0]
    streamer = usrp.get_rx_stream(sa)
    print(f"dev {a.addr} ant={usrp.get_rx_antenna(0)} rate={rate/1e6:g} MS/s "
          f"gain={usrp.get_rx_gain(0):.1f} dB (norm {a.gain})")

    data = {c: [] for c in chans}
    errs = 0
    for k in range(a.passes):
        for c in chans:
            usrp.set_rx_freq(uhd.types.TuneRequest(c[1]), 0)
            time.sleep(0.02)
            x, e = capture(usrp, streamer, uhd, int(a.secs * rate), rate)
            errs += e
            if len(x):
                data[c].append(block_db(x, rate))
        print(f"pass {k+1}/{a.passes} done", flush=True)

    thr = [-65, -55, -45, -35]
    rows = []
    for c in chans:
        if not data[c]:
            continue
        db = np.concatenate(data[c])
        floor = float(np.percentile(db, 5))
        rows.append(dict(ch=c[0], mhz=c[1] / 1e6, floor=floor, max=float(db.max()), p99=float(np.percentile(db, 99)),
                         busy=100.0 * float(np.mean(db > floor + 6)),
                         **{f"hit{t}": hit_pct(data[c], t) for t in thr}))
    print(f"\nch   MHz     floor   p99    max   busy%  " + "  ".join(f"hit@{t}" for t in thr) + f"   (stream errors {errs})")
    for r in rows:
        print(f"{r['ch']:>3} {r['mhz']:7.1f}  {r['floor']:6.1f} {r['p99']:6.1f} {r['max']:6.1f}  {r['busy']:5.1f}  "
              + "  ".join(f"{r[f'hit{t}']:6.1f}" for t in thr))
    out = os.path.join(BASE, time.strftime("scan_%Y%m%d_%H%M%S.csv"))
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("saved", out)


if __name__ == "__main__":
    main()
