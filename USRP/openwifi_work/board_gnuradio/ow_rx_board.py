#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RX board: USRP -> rx_iq.bin (input of pynq_rx_iq.py: int16 I,Q, 20 Msps, packets at the tx_intf level).

Two steps, because the ZC702 ARM cannot inspect 20 million samples per second while receiving:
  1. capture: USRP -> file in RAM (/dev/shm), C++ blocks only, for --seconds
  2. cut:     Python finds the packets in the capture, scales each to RMS 7500 and writes rx_iq.bin

  python3 ow_rx_board.py --seconds 2                       # start it, then start the TX within the 2 s (TX with --repeat 0 is easiest)
  python3 ow_rx_board.py --cut-only /dev/shm/ow_capture.sc16   # step 2 again on an old capture
Then on this board:  python3 pynq_rx_iq.py rx_out/rx_iq.bin
Works with GNU Radio 3.7 (Python 2) to 3.10.
"""
from __future__ import division, print_function

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ow_common import FC_MHZ, SAMP_RATE, cut_file, makedirs, say  # noqa: E402


def free_mb(path):
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize / 1e6


def main():
    ap = argparse.ArgumentParser(description="USRP -> rx_iq.bin for pynq_rx_iq.py")
    ap.add_argument("--seconds", type=float, default=2.0, help="capture length (80 MB of RAM per second)")
    ap.add_argument("--addr", default="192.168.10.100", help="USRP IP")
    ap.add_argument("--freq-mhz", type=float, default=FC_MHZ, help="must equal xpu slv_reg4 channel of this FPGA")
    ap.add_argument("--gain", type=float, default=0.8, help="normalized RX gain 0..1")
    ap.add_argument("--lo-offset-mhz", type=float, default=0.0)
    ap.add_argument("--antenna", default="TX/RX")
    ap.add_argument("--otw", default="sc16", choices=("sc16", "sc8"),
                    help="sample format on the cable: sc8 halves the Ethernet load (use it if you see many O)")
    ap.add_argument("--dev-args", default="recv_buff_size=50000000", help="extra UHD device arguments")
    ap.add_argument("--capture", default="/dev/shm/ow_capture.sc16", help="raw capture file (RAM disk)")
    ap.add_argument("--out", default="rx_out", help="folder for rx_iq.bin (and pkt_*.txt with --txt)")
    ap.add_argument("--thresh-db", type=float, default=10.0, help="packet detection: dB above the noise floor")
    ap.add_argument("--txt", action="store_true", help="also write pkt_NNNN.txt (openofdm_rx simulation files)")
    ap.add_argument("--keep-capture", action="store_true", help="do not delete the raw capture afterwards")
    ap.add_argument("--cut-only", metavar="CAPTURE", help="skip the radio, only cut this sc16 capture")
    a = ap.parse_args()
    makedirs(a.out)
    out_bin = os.path.join(a.out, "rx_iq.bin")
    cap = a.cut_only or a.capture

    if not a.cut_only:
        n = int(a.seconds * SAMP_RATE)
        need = n * 4 / 1e6
        room = free_mb(os.path.dirname(os.path.abspath(cap)))
        if need > 0.9 * room:
            sys.exit("capture needs %.0f MB but %s has %.0f MB free: use fewer --seconds" % (need, os.path.dirname(cap), room))
        from gnuradio import blocks, gr
        import ow_radio
        say("GNU Radio %(gnuradio)s, UHD %(uhd)s" % ow_radio.versions())
        tb = gr.top_block()
        src = ow_radio.usrp_source_sc16(a.addr, a.freq_mhz * 1e6, a.gain, a.lo_offset_mhz * 1e6, a.antenna, a.otw,
                                        a.dev_args)
        head = blocks.head(gr.sizeof_short * 2, n)
        sink = blocks.file_sink(gr.sizeof_short * 2, cap, False)
        sink.set_unbuffered(False)
        tb.connect(src, head, sink)
        say("capturing %.1f s (%.0f MB) to %s ... (O = samples lost, a few are OK: the TX repeats)" % (a.seconds, need, cap))
        t0 = time.time()
        tb.run()
        dt = time.time() - t0
        say("capture done in %.2f s for %.2f s of radio%s" % (dt, a.seconds,
            "  (took much longer: the board did not keep up, expect lost samples)" if dt > 1.5 * a.seconds + 1 else ""))

    say("cutting packets ...")
    n_pk = cut_file(cap, out_bin, "sc16", fc_mhz=a.freq_mhz, thresh_db=a.thresh_db,
                    txt_dir=os.path.join(a.out, "pkt_txt") if a.txt else None)
    if not a.cut_only and not a.keep_capture:
        os.remove(cap)
    if n_pk:
        say("next:  python3 pynq_rx_iq.py %s" % out_bin)
    sys.exit(0 if n_pk else 1)


if __name__ == "__main__":
    main()
