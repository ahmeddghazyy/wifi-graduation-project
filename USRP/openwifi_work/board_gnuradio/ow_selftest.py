#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self test without a USRP: tx_iq.bin -> the same burst source as ow_tx_board.py -> simulated channel
(noise, no frequency offset) -> the same packet cutter as ow_rx_board.py -> rx_iq.bin, then compares every
received packet with the sent one. Proves GNU Radio, numpy and the scripts work on this board.

  python3 ow_selftest.py                                   # uses test_tx_iq.bin (3 packets of graduation-fpga stage 5)
  python3 ow_selftest.py --file tx_out/tx_iq.bin           # your own TX output
"""
from __future__ import division, print_function

import argparse
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from ow_common import TX_RMS, cut_file, read_packets, say  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=os.path.join(HERE, "test_tx_iq.bin"))
    ap.add_argument("--snr-db", type=float, default=30.0)
    ap.add_argument("--out", default=os.path.join(HERE, "selftest_out"))
    a = ap.parse_args()
    from gnuradio import blocks, channels, gr
    import ow_radio
    v = ow_radio.versions()
    say("GNU Radio %s, UHD %s, numpy %s, Python %s" % (v["gnuradio"], v["uhd"], np.__version__, sys.version.split()[0]))
    packets = read_packets(a.file)
    say("%d packets in %s" % (len(packets), a.file))
    if not os.path.isdir(a.out):
        os.makedirs(a.out)
    cap = os.path.join(a.out, "channel.cfile")
    tb = gr.top_block()
    src = ow_radio.BurstSource(packets, 1.0, fill_gaps=True, lead=20000)
    chan = channels.channel_model(noise_voltage=TX_RMS / 32768.0 * 10 ** (-a.snr_db / 20.0), frequency_offset=0.0,
                                  epsilon=1.0, taps=[1.0 + 0j], noise_seed=1, block_tags=False)
    tb.connect(src, chan, blocks.file_sink(gr.sizeof_gr_complex, cap, False))
    t0 = time.time()
    tb.run()
    say("flowgraph: %d bursts in %.2f s" % (src.sent, time.time() - t0))
    out_bin = os.path.join(a.out, "rx_iq.bin")
    n = cut_file(cap, out_bin, "cfile", verbose=False)
    got = read_packets(out_bin)
    good = 0
    for k, (tx, rx) in enumerate(zip(packets, got)):
        tx = (tx[:, 0] + 1j * tx[:, 1]).astype(np.complex128)
        rx = (rx[:, 0] + 1j * rx[:, 1]).astype(np.complex128)
        c = np.abs(np.correlate(rx, tx, "valid"))
        i = int(c.argmax())
        seg = rx[i:i + len(tx)]
        g = np.vdot(tx, seg) / np.vdot(tx, tx)
        snr = 10 * np.log10(np.mean(np.abs(g * tx) ** 2) / np.mean(np.abs(seg - g * tx) ** 2))
        rms = np.sqrt(np.mean(np.abs(seg) ** 2))
        ok = snr > a.snr_db - 3 and abs(rms / 7500.0 - 1) < 0.1
        good += ok
        say("  packet %d: found at sample %d, match SNR %.1f dB, RMS %.0f  %s" % (k, i, snr, rms, "OK" if ok else "BAD"))
    os.remove(cap)
    passed = n == len(packets) and good == len(packets)
    say("SELFTEST: %s (%d sent, %d found, %d correct)" % ("PASS" if passed else "FAIL", len(packets), n, good))
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
