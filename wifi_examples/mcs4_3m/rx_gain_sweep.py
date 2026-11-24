#!/usr/bin/env python3
"""Gain calibration (RX laptop). Run it while the TX laptop runs:  python3 tx_mcs4.py --sweep

The TX steps through its gains 0.0 ... 1.0 and writes the gain inside every frame.
This script steps through the RX gains; at each one it waits for two full TX
cycles. The result is, for every (TX gain, RX gain) pair:
  PER    % of frames lost
  EVM    distance of the received points from the 16-QAM grid (more negative = better)
  level  how strong the frame is at the ADC, dBFS
and the best pair, with the exact commands to run next. Nothing is transmitted from here.

  python3 rx_gain_sweep.py

It also writes best_gains.json, which image_rx_mcs4.py reads.
"""
import argparse
import csv
import json
import os
import signal
import sys
import time

import numpy as np
from gnuradio import blocks, gr

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import rx_core  # noqa: E402
import wifi_common as W  # noqa: E402

# 16-QAM 3/4 limits found by simulating these same blocks (LS equalizer, 1024-byte PSDU):
# PER 1.4% at 19 dB SNR, 0.2% at 20 dB, 0 of 1035 lost at 21 dB (EVM about -18.7 dB).
SNR_NEED = 21.0
EVM_NEED = -18.7
MARGIN = 4.0
LEVEL_MAX = -13.0    # dBFS RMS: above this the OFDM peaks reach the ADC limit


def sessions_of(frames):
    """Split frames where the TX counter jumps back (TX restarted)."""
    out, cur, last = [], [], None
    for f in frames:
        if last is not None and f["sw"]["n"] < last:
            out.append(cur)
            cur = []
        cur.append(f)
        last = f["sw"]["n"]
    if cur:
        out.append(cur)
    return out


def cells_of(frames, gain_norm, gain_db):
    """Statistics per TX gain for the frames received while the RX gain was constant."""
    exp, got, info = {}, {}, {}
    for ses in sessions_of(frames):
        sw = ses[0]["sw"]
        lo, hi = ses[0]["sw"]["n"], ses[-1]["sw"]["n"]
        for n in range(lo, hi + 1):
            s = (n // sw["per_step"]) % sw["nsteps"]
            exp[s] = exp.get(s, 0) + 1
        for f in ses:
            got.setdefault(f["sw"]["step"], []).append(f)
    for s, lst in got.items():
        info[s] = lst
    rows = []
    scale = frames[0]["sw"]["scale"]
    for s in sorted(exp):
        lst = info.get(s, [])
        uniq = len({f["sw"]["n"] for f in lst})
        med = lambda k: float(np.nanmedian([f[k] for f in lst])) if lst and not all(np.isnan([f[k] for f in lst])) else float("nan")  # noqa: E731
        rows.append(dict(tx_gain=W.SWEEP_GAINS[s], rx_gain=gain_norm, rx_db=gain_db, scale=scale,
                         sent=exp[s], received=uniq, per=100.0 * (1 - uniq / exp[s]),
                         snr=med("snr"), evm=med("evm"), level=med("level"), cfo=med("cfo"), flat=med("flat")))
    return rows


def choose(rows):
    """Best operating point: no loss, then best EVM, with neighbours that also work."""
    ok = [r for r in rows if r["received"] and r["sent"] >= 10]
    if not ok:
        return None
    clean = [r for r in ok if r["per"] <= 0.5]
    pool = clean or ok
    key = {(r["tx_gain"], r["rx_gain"]): r for r in ok}
    rx_list = sorted({r["rx_gain"] for r in ok})
    tx_list = sorted({r["tx_gain"] for r in ok})

    def neighbours_ok(r):
        n = 0
        i, j = tx_list.index(r["tx_gain"]), rx_list.index(r["rx_gain"])
        for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            if 0 <= i + di < len(tx_list) and 0 <= j + dj < len(rx_list):
                q = key.get((tx_list[i + di], rx_list[j + dj]))
                n += bool(q and q["per"] <= 0.5)
        return n

    def score(r):
        e = r["evm"] if r["evm"] == r["evm"] else 0.0
        return (round(-e * 2) / 2 + 0.5 * neighbours_ok(r) - (4.0 if r["level"] > LEVEL_MAX else 0.0)
                - r["per"], -r["tx_gain"])

    return max(pool, key=score)


def grid(rows, field, fmt, title, rx_list):
    print(f"\n{title}")
    print("TX gain | " + " ".join(f"RX {g:.2f}".rjust(8) for g in rx_list))
    for t in W.SWEEP_GAINS:
        line = []
        for g in rx_list:
            r = next((r for r in rows if r["tx_gain"] == t and r["rx_gain"] == g), None)
            line.append((fmt(r[field]) if r and r[field] == r[field] else "-").rjust(8))
        print(f"   {t:.1f}  | " + " ".join(line))


def main():
    p = argparse.ArgumentParser(formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument("--gains", default="0.2,0.35,0.5,0.65,0.83",
                   help="RX normalized gains to try (0.83 = 31.5 dB, the most real RX gain)")
    p.add_argument("--cycles", type=float, default=2.0, help="TX cycles to wait at each RX gain")
    p.add_argument("--freq", type=float, default=W.FREQ)
    p.add_argument("--rate", type=float, default=W.RATE)
    p.add_argument("--addr", default=W.RX_ADDR)
    p.add_argument("--ant", default="TX/RX")
    p.add_argument("--lo-offset", type=float, default=W.RX_LO_OFFSET)
    p.add_argument("--input-file", default="", help="offline test: decode samples from this file")
    p.add_argument("--file-noise", type=float, default=0.001)
    a = p.parse_args()
    gains = [float(g) for g in a.gains.split(",")]

    tb = gr.top_block()
    if a.input_file:
        from gnuradio import analog
        fsrc = blocks.file_source(gr.sizeof_gr_complex, a.input_file, False)
        thr = blocks.throttle(gr.sizeof_gr_complex, a.rate)
        src = blocks.add_cc()
        tb.connect(fsrc, thr, (src, 0))
        n = os.path.getsize(a.input_file) // gr.sizeof_gr_complex
        tb.connect(analog.noise_source_c(analog.GR_GAUSSIAN, a.file_noise, 0),
                   blocks.head(gr.sizeof_gr_complex, n), (src, 1))
        gains = [0.0]
    else:
        src = rx_core.usrp_source(a.addr, a.freq, a.rate, gains[0], a.ant, a.lo_offset)
    t0 = time.time()
    rx = rx_core.Receiver(tb, src, a.freq, a.rate, "LS", t0=t0)

    stop = {"now": False}
    signal.signal(signal.SIGINT, lambda *_: stop.update(now=True))
    signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
    tb.start()
    dwell = a.cycles * W.sweep_cycle_s() * 1.05 + 1.0
    if not a.input_file:
        print(f"\n{len(gains)} RX gains x {dwell:.0f} s = {len(gains)*dwell/60:.1f} minutes. "
              "The TX must be running  python3 tx_mcs4.py --sweep", flush=True)
    segs = []
    try:
        for g in gains:
            if stop["now"]:
                break
            if not a.input_file:
                src.set_normalized_gain(g, 0)
                time.sleep(0.4)
            db = src.get_gain(0) if not a.input_file else 0.0
            ta, n0 = time.time() - t0, len(rx.collector.frames)
            end = time.time() + (dwell if not a.input_file else
                                 os.path.getsize(a.input_file) / gr.sizeof_gr_complex / a.rate + 2)
            tick = time.time()
            while time.time() < end and not stop["now"]:
                time.sleep(0.1)
                if time.time() - tick > 4:
                    tick = time.time()
                    f = list(rx.collector.frames)[n0:]
                    last = W.unpack_sweep(f[-1]["payload"]) if f else None
                    print(f"  RX gain {g:.2f} ({db:4.1f} dB): {len(f):4d} frames from our TX, "
                          f"{len(rx.tap.frames)} SIGNAL fields, {rx.collector.others} frames of other networks"
                          + (f"   last: TX gain {last['gain']:.1f}, SNR {f[-1]['snr']:.1f} dB, level {f[-1]['level']:.0f} dBFS"
                             if last else ""), flush=True)
            segs.append((g, db, ta, time.time() - t0))
    finally:
        tb.stop()
        tb.wait()

    frames = []
    for f in list(rx.collector.frames):
        f["sw"] = W.unpack_sweep(f["payload"])
        if f["sw"]:
            frames.append(f)
    rx.attach_evm(frames)
    print(f"\ncalibration frames received: {len(frames)}")
    if not frames:
        other = len(rx.collector.frames)
        print("No calibration frame was decoded." + (f" ({other} other frames came from our TX: is it running without --sweep?)" if other else ""))
        print("Check, in this order:\n"
              "  1. TX laptop shows 'frames sent' growing and no U / error messages\n"
              f"  2. both sides print {a.freq/1e6:.0f} MHz and {a.rate/1e6:g} MS/s\n"
              "  3. antenna screwed on the TX/RX (RF1) connector of BOTH radios  (TX laptop: python3 antenna_check.py)\n"
              "  4. bring the antennas to 1 m and try again")
        return
    wrong = {W.ENCODINGS[f["enc"]] for f in frames if f["enc"] != rx_core.QAM16}
    if wrong:
        print(f"WARNING: frames arrived with {wrong}, expected {W.ENCODING}")

    rows = []
    for g, db, ta, tb_ in segs:
        seg = [f for f in frames if ta <= f["t"] <= tb_]
        if seg:
            rows += cells_of(seg, g, db)
    rx_list = [g for g, *_ in segs]
    grid(rows, "per", lambda v: f"{v:.0f}%", "PER, % of frames lost (0% is the goal)", rx_list)
    grid(rows, "evm", lambda v: f"{v:.1f}", f"EVM dB (16-QAM 3/4 needs better than {EVM_NEED}, aim for {EVM_NEED-MARGIN:.0f} or lower)", rx_list)
    grid(rows, "snr", lambda v: f"{v:.1f}", f"SNR dB from the preamble (needs {SNR_NEED:.0f}, aim for {SNR_NEED+MARGIN:.0f} or more)", rx_list)
    grid(rows, "level", lambda v: f"{v:.0f}", f"level at the ADC, dBFS (keep below {LEVEL_MAX:.0f})", rx_list)

    out = os.path.join(HERE, time.strftime("sweep_%Y%m%d_%H%M%S.csv"))
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"\nsaved {out}")

    b = choose(rows)
    if b is None:
        print("not enough frames to choose a gain")
        return
    print("\n===== best setting =====")
    print(f"TX gain {b['tx_gain']:.1f} ({31.5*b['tx_gain']:.1f} dB)   RX gain {b['rx_gain']:.2f} ({b['rx_db']:.1f} dB)")
    print(f"lost {b['sent']-b['received']} of {b['sent']} frames, SNR {b['snr']:.1f} dB, EVM {b['evm']:.1f} dB, "
          f"level {b['level']:.0f} dBFS, frequency offset {b['cfo']/1e3:+.1f} kHz, channel ripple {b['flat']:.1f} dB")
    good = b["per"] <= 0.5 and (b["evm"] <= EVM_NEED - MARGIN)
    print("16-QAM 3/4 margin: " + (f"{EVM_NEED - b['evm']:.1f} dB of EVM  -> "
                                   + ("OK" if good else "TOO SMALL, see the path check below") if b["evm"] == b["evm"] else "unknown"))
    if not a.input_file:
        meas = W.rx_dbm(b["level"], b["rx_db"])
        expc = W.expected_rx_dbm(b["tx_gain"], b["scale"], a.freq)
        print(f"path check: received about {meas:.0f} dBm, free space at {W.DISTANCE_M:g} m predicts about {expc:.0f} dBm "
              f"(difference {meas-expc:+.0f} dB, +-8 dB is normal)")
        if meas - expc < -15:
            print("  -> far too weak. Most likely the TX antenna is not on RF1 (TX/RX) or not tight: on the TX laptop run antenna_check.py")
    with open(os.path.join(HERE, "best_gains.json"), "w") as f:
        json.dump(dict(tx_gain=b["tx_gain"], rx_gain=b["rx_gain"], freq=a.freq, rate=a.rate, scale=b["scale"],
                       per=b["per"], snr=b["snr"], evm=b["evm"], level=b["level"],
                       when=time.strftime("%Y-%m-%d %H:%M:%S")), f, indent=2)
    print("\nNext:")
    print(f"  RX laptop:  cd \"{HERE}\" && python3 image_rx_mcs4.py")
    print(f"  TX laptop:  cd {W.TX_FOLDER} && python3 tx_mcs4.py --gain {b['tx_gain']:.1f}")


if __name__ == "__main__":
    main()
