#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TX board: sends tx_iq.bin (pynq_tx_image.py output, int16 I,Q, 20 Msps) over the USRP, one burst per packet.

  python3 ow_tx_board.py --file tx_out/tx_iq.bin                    # defaults: USRP 192.168.10.101, 2412 MHz, gain 0.7
  python3 ow_tx_board.py --file tx_out/tx_iq.bin --repeat 0         # send the file again and again until Ctrl+C
  python3 ow_tx_board.py --file tx_out/tx_iq.bin --dry-run          # no USRP: write the bursts to a file to check them
Works with GNU Radio 3.7 (Python 2) to 3.10. Other inputs: openofdm_tx .txt files, side_ch .sidech dumps.
"""
from __future__ import division, print_function

import argparse
import glob
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ow_common import FC_MHZ, SAMP_RATE, read_packets, say  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="tx_iq.bin -> USRP bursts")
    ap.add_argument("--file", required=True, help="tx_iq.bin (or a pattern of .txt / .sidech files)")
    ap.add_argument("--addr", default="192.168.10.101", help="USRP IP")
    ap.add_argument("--freq-mhz", type=float, default=FC_MHZ, help="must equal xpu slv_reg4 channel of the RX FPGA")
    ap.add_argument("--gain", type=float, default=0.7, help="normalized TX gain 0..1")
    ap.add_argument("--tx-scale", type=float, default=1.0, help="float = int16 / 32768 * tx_scale")
    ap.add_argument("--interval-ms", type=float, default=2.0, help="time between packet starts")
    ap.add_argument("--repeat", type=int, default=1, help="copies of the whole file, 0 = until Ctrl+C")
    ap.add_argument("--lo-offset-mhz", type=float, default=0.0)
    ap.add_argument("--antenna", default="TX/RX")
    ap.add_argument("--dev-args", default="", help="extra UHD device arguments, e.g. send_buff_size=8000000")
    ap.add_argument("--dry-run", metavar="OUT.cfile", nargs="?", const="tx_dry_run.cfile",
                    help="no USRP: write the burst stream (complex64) to this file")
    a = ap.parse_args()

    files = sorted(glob.glob(a.file)) or [a.file]
    if not os.path.isfile(files[0]):
        sys.exit("no such file: %s" % a.file)
    packets = [p for f in files for p in read_packets(f)]
    if not packets:
        sys.exit("no packet in %s (all zeros?)" % a.file)
    peak = max(int(abs(p).max()) for p in packets)
    say("%d packets from %s, %d..%d samples each, int16 peak %d -> float peak %.2f" % (
        len(packets), a.file, min(len(p) for p in packets), max(len(p) for p in packets), peak, peak / 32768.0 * a.tx_scale))
    if peak / 32768.0 * a.tx_scale > 0.95:
        sys.exit("float peak above 0.95 would clip in the USRP: lower --tx-scale")

    from gnuradio import blocks, gr, uhd
    import ow_radio
    say("GNU Radio %(gnuradio)s, UHD %(uhd)s" % ow_radio.versions())
    tb = gr.top_block()
    src = ow_radio.BurstSource(packets, a.tx_scale, interval_s=a.interval_ms / 1000.0, repeat=a.repeat,
                               fill_gaps=bool(a.dry_run))
    if a.dry_run:
        tb.connect(src, blocks.file_sink(gr.sizeof_gr_complex, a.dry_run))
        tb.run()
        say("dry run: %d bursts written to %s" % (src.sent, a.dry_run))
        return
    sink = ow_radio.usrp_sink(a.addr, a.freq_mhz * 1e6, a.gain, a.lo_offset_mhz * 1e6, a.antenna, a.dev_args)
    tb.connect(src, sink)
    src.t_ref = time.time()
    sink.set_time_now(uhd.time_spec(0.0))           # tx_time tags are counted from here
    tb.start()
    say("sending%s ... (U = underflow, L = late: tell the RX side)" % (" until Ctrl+C" if a.repeat == 0 else ""))
    try:
        while not src.done:
            time.sleep(0.2)
        wait = src.last_end - (time.time() - src.t_ref) + 0.3
        if wait > 0:
            time.sleep(wait)                        # the last bursts are still waiting for their tx_time
    except KeyboardInterrupt:
        pass
    tb.stop()
    tb.wait()
    say("TX done: %d bursts (%d copies of %d packets), %.1f s" % (
        src.sent, src.copies, len(packets), time.time() - src.t_ref))


if __name__ == "__main__":
    main()
