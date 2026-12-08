#!/usr/bin/env python3
"""Receive-only check: which connector of this USRP has an antenna that really works?

Listens to the campus WiFi access points (2412, 2437, 2462, 5260 MHz) on both antenna
ports and compares how strong they are. The antenna must be on RF1 = TX/RX, because the
UBX can only transmit there.  Nothing is transmitted.

  python3 antenna_check.py                         (TX laptop, USRP 192.168.10.101)
  python3 antenna_check.py --addr 192.168.10.100   (RX laptop)
"""
import argparse
import math
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from wifi_common import TX_ADDR  # noqa: E402
except ImportError:                  # this file copied alone to another laptop
    TX_ADDR = "192.168.10.101"

FREQS = [2.412e9, 2.437e9, 2.462e9, 5.26e9]


def strongest(uhd_mod, blocks, gr, addr, ant, freq, gain, secs, rate=10e6):
    """99.9th percentile power of 16 us blocks, dBFS."""
    tb = gr.top_block()
    src = uhd_mod.usrp_source(f"addr={addr}", uhd_mod.stream_args(cpu_format="fc32", args="", channels=[0]))
    src.set_samp_rate(rate)
    src.set_center_freq(uhd_mod.tune_request(freq), 0)
    src.set_antenna(ant, 0)
    src.set_normalized_gain(gain, 0)
    time.sleep(0.2)
    n = int(rate * 16e-6)
    head = blocks.head(gr.sizeof_gr_complex, int(secs * rate))
    mag2 = blocks.complex_to_mag_squared(1)
    integ = blocks.integrate_ff(n)
    sink = blocks.vector_sink_f()
    tb.connect(src, head, mag2, integ, sink)
    tb.run()
    p = np.array(sink.data()) / n
    return 10 * np.log10(np.percentile(p[500:], 99.9) + 1e-20), 10 * np.log10(np.median(p[500:]) + 1e-20)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--addr", default=TX_ADDR)
    p.add_argument("--gain", type=float, default=0.5)
    p.add_argument("--secs", type=float, default=2.0)
    a = p.parse_args()
    from gnuradio import blocks, gr, uhd
    print(f"USRP {a.addr}: listening only, {a.secs:g} s per measurement...")
    diff = {"TX/RX": [], "RX2": []}
    for f in FREQS:
        r = {}
        for ant in ("TX/RX", "RX2"):
            peak, floor = strongest(uhd, blocks, gr, a.addr, ant, f, a.gain, a.secs)
            r[ant] = peak
        print(f"  {f/1e6:6.0f} MHz   TX/RX: {r['TX/RX']:6.1f} dBFS    RX2: {r['RX2']:6.1f} dBFS    difference {r['TX/RX']-r['RX2']:+.0f} dB")
        diff["TX/RX"].append(r["TX/RX"])
        diff["RX2"].append(r["RX2"])
    d = float(np.median(np.array(diff["TX/RX"]) - np.array(diff["RX2"])))
    best = max(diff["TX/RX"])
    print(f"\nmedian difference TX/RX minus RX2: {d:+.0f} dB, strongest signal on TX/RX: {best:.0f} dBFS")
    if d > 10:
        print("OK: the antenna is on TX/RX (RF1).")
    elif d < -10:
        print("PROBLEM: the antenna is on RX2, not TX/RX. Move it to RF1 (the connector marked TX/RX).")
    elif best > -45:
        print("CHECK: both ports hear WiFi. The cables inside may be swapped, or there is an antenna on both.")
    else:
        print("PROBLEM: neither port hears WiFi well. The antenna may be loose or missing.")


if __name__ == "__main__":
    main()
