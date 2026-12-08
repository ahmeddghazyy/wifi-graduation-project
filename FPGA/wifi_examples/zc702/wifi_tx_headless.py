#!/usr/bin/env python3
"""WiFi (802.11 a/g/p) transmitter without GUI - same blocks as wifi_tx.grc.

Runs on any Linux with GNU Radio 3.10 + gr-ieee802-11 + gr-foo, including the
ARM (Cortex-A9) of a Zynq ZC702 board.

Sends a file (e.g. an image) cut into chunks. Each chunk gets a 4-byte header
[chunk index u16 BE][total chunks u16 BE] so image_rx.py can rebuild it.

Examples:
  # image to the N210 at 192.168.10.101, 5 copies, one frame every 50 ms
  python3 wifi_tx_headless.py --addr 192.168.10.101 --file input.png --repeat 5 --interval 50
  # same frames to a file instead of a radio (for testing without hardware)
  python3 wifi_tx_headless.py --file input.png --repeat 1 --interval 1 --out tx.cfile
"""
import argparse
import os
import signal
import sys
import threading
import time

import pmt
from gnuradio import blocks, gr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import foo  # noqa: E402
import ieee802_11  # noqa: E402
from wifi_phy_hier import wifi_phy_hier  # noqa: E402

ENCODINGS = ["BPSK_1_2", "BPSK_3_4", "QPSK_1_2", "QPSK_3_4", "QAM16_1_2", "QAM16_3_4", "QAM64_2_3", "QAM64_3_4"]


def make_chunks(data, size):
    total = (len(data) + size - 1) // size
    if total > 65535:
        sys.exit(f"file needs {total} chunks, the header allows 65535: use a bigger --chunk")
    return [i.to_bytes(2, "big") + total.to_bytes(2, "big") + data[i * size:(i + 1) * size] for i in range(total)]


class ChunkSource(gr.basic_block):
    """Sends one chunk per message every `interval` ms, `repeat` times over (0 = forever)."""

    def __init__(self, chunks, interval_ms, repeat):
        gr.basic_block.__init__(self, name="chunk_source", in_sig=None, out_sig=None)
        self.message_port_register_out(pmt.intern("out"))
        self.chunks, self.interval, self.repeat = chunks, interval_ms / 1000.0, repeat
        self.sent, self.done = 0, threading.Event()
        self._stop = threading.Event()

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
        return True

    def _run(self):
        time.sleep(0.5)  # let the radio settle
        n = 0
        nxt = time.monotonic()
        while not self._stop.is_set() and (self.repeat == 0 or n < self.repeat):
            for c in self.chunks:
                if self._stop.is_set():
                    break
                self.message_port_pub(pmt.intern("out"),
                                      pmt.cons(pmt.PMT_NIL, pmt.init_u8vector(len(c), list(c))))
                self.sent += 1
                nxt += self.interval
                time.sleep(max(0.0, nxt - time.monotonic()))
            n += 1
        self.done.set()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--addr", default="192.168.10.101", help="USRP address")
    p.add_argument("--freq", type=float, default=5.89e9)
    p.add_argument("--rate", type=float, default=10e6, help="sample rate = channel bandwidth (10e6 for 802.11p)")
    p.add_argument("--gain", type=float, default=0.9, help="normalized TX gain 0..1")
    p.add_argument("--encoding", default="BPSK_1_2", choices=ENCODINGS)
    p.add_argument("--file", default=os.path.expanduser("~/Downloads/input.png"), help="file to send")
    p.add_argument("--chunk", type=int, default=512, help="data bytes per frame (max 1496)")
    p.add_argument("--interval", type=float, default=50, help="ms between frames")
    p.add_argument("--repeat", type=int, default=5, help="how many times to send the file (0 = forever)")
    p.add_argument("--scale", type=float, default=0.6, help="amplitude scale before the DAC")
    p.add_argument("--out", default="", help="write samples to this file instead of a USRP")
    a = p.parse_args()

    data = open(a.file, "rb").read()
    chunks = make_chunks(data, a.chunk)
    print(f"{a.file}: {len(data)} bytes -> {len(chunks)} chunks of {a.chunk} B, {a.encoding}, "
          f"every {a.interval:g} ms, repeat {a.repeat or 'forever'}", flush=True)

    tb = gr.top_block()
    src = ChunkSource(chunks, a.interval, a.repeat)
    mac = ieee802_11.mac([0x23] * 6, [0x42] * 6, [0xff] * 6)
    phy = wifi_phy_hier(bandwidth=a.rate, chan_est=ieee802_11.LS, encoding=getattr(ieee802_11, a.encoding),
                        frequency=a.freq, sensitivity=0.56)
    scale = blocks.multiply_const_cc(a.scale)
    scale.set_min_output_buffer(100000)
    pad = foo.packet_pad2(False, False, 0.01, 100, 1000)
    pad.set_min_output_buffer(96000)
    tb.msg_connect((src, "out"), (mac, "app in"))
    tb.msg_connect((mac, "phy out"), (phy, "mac_in"))
    tb.connect(blocks.vector_source_c((0,), False, 1, []), phy)  # PHY RX input unused
    tb.connect(phy, scale, pad)
    if a.out:
        tb.connect(pad, blocks.file_sink(gr.sizeof_gr_complex, a.out, False))
    else:
        from gnuradio import uhd
        sink = uhd.usrp_sink(f"addr={a.addr}", uhd.stream_args(cpu_format="fc32", args="", channels=[0]), "packet_len")
        sink.set_samp_rate(a.rate)
        sink.set_time_now(uhd.time_spec(time.time()), uhd.ALL_MBOARDS)
        sink.set_center_freq(a.freq, 0)
        sink.set_antenna("TX/RX", 0)
        sink.set_normalized_gain(a.gain, 0)
        tb.connect(pad, sink)
        print(f"USRP {a.addr}: {a.freq/1e6:.1f} MHz, {a.rate/1e6:g} MS/s, gain {sink.get_gain(0):.1f} dB", flush=True)

    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    tb.start()
    t0, last = time.time(), 0
    while not stop.is_set() and not src.done.is_set():
        time.sleep(0.2)
        if time.time() - last >= 5:
            last = time.time()
            print(f"[{time.time()-t0:5.0f}s] frames sent: {src.sent}", flush=True)
    time.sleep(0.5)  # let the last frame leave
    tb.stop()
    tb.wait()
    print(f"done: {src.sent} frames in {time.time()-t0:.1f} s", flush=True)


if __name__ == "__main__":
    main()
