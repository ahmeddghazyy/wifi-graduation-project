#!/usr/bin/env python3
"""Wait (receive only) until frames from our transmitter arrive, then exit with code 0.

Cycles through a few RX gains until it decodes frames from the TX. Prints which mode
the TX is in (calibration --sweep or image), its signal level and SNR.
Exit code 0 = frames from our TX, 1 = nothing until --timeout.

  python3 wait_for_tx.py
"""
import argparse
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from gnuradio import gr  # noqa: E402
import rx_core  # noqa: E402
import wifi_common as W  # noqa: E402


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--timeout", type=float, default=1800, help="seconds to keep waiting")
    p.add_argument("--gains", default="0.5,0.83,0.35", help="RX gains to try in turn")
    p.add_argument("--dwell", type=float, default=3.0, help="seconds per gain")
    p.add_argument("--need", type=int, default=3, help="frames to count as detected")
    p.add_argument("--freq", type=float, default=W.FREQ)
    p.add_argument("--addr", default=W.RX_ADDR)
    p.add_argument("--ant", default="TX/RX")
    a = p.parse_args()
    gains = [float(g) for g in a.gains.split(",")]

    tb = gr.top_block()
    src = rx_core.usrp_source(a.addr, a.freq, W.RATE, gains[0], a.ant)
    t0 = time.time()
    rx = rx_core.Receiver(tb, src, a.freq, W.RATE, "LS", t0=t0)
    tb.start()
    end, i, seen = time.time() + a.timeout, 0, 0
    found = None
    try:
        while time.time() < end:
            g = gains[i % len(gains)]
            src.set_normalized_gain(g, 0)
            time.sleep(0.3)
            n0 = len(rx.collector.frames)
            time.sleep(a.dwell)
            fr = list(rx.collector.frames)[n0:]
            ours = fr[-1] if fr else None
            if ours and len(fr) >= a.need:
                found = (g, fr)
                break
            seen += len(fr)
            if i % (2 * len(gains)) == 0:
                print(f"  [{time.time()-t0:5.0f}s] RX gain {g:.2f}: {len(fr)} frames from our TX, "
                      f"{len(rx.tap.frames)} SIGNAL fields, {rx.collector.others} frames of other networks", flush=True)
            i += 1
    finally:
        tb.stop()
        tb.wait()
    if not found:
        print(f"\nno frames from our TX in {a.timeout:.0f} s")
        sys.exit(1)
    g, fr = found
    sw = [W.unpack_sweep(f["payload"]) for f in fr]
    sw = [s for s in sw if s]
    if sw:
        mode = f"calibration (--sweep), TX gains seen {sorted({s['gain'] for s in sw})}"
    else:
        mode = "image mode"
    f = fr[-1]
    print(f"\nTX DETECTED at RX gain {g:.2f}: {len(fr)} frames in {a.dwell:g} s, mode {mode}")
    print(f"  SNR {np.median([x['snr'] for x in fr]):.1f} dB, level {np.median([x['level'] for x in fr]):.0f} dBFS, "
          f"CFO {np.median([x['cfo'] for x in fr])/1e3:+.1f} kHz, encoding {W.ENCODINGS[f['enc']]}")
    sys.exit(0)


if __name__ == "__main__":
    main()
