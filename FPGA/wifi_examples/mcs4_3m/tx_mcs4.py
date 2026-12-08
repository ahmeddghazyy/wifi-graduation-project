#!/usr/bin/env python3
"""Transmitter (TX laptop): 802.11 OFDM, 16-QAM 3/4 (MCS 4), channel 36, no GUI.

Same blocks as wifi_tx.grc. Two modes:

  1) gain calibration - steps through all TX gains and writes the gain inside
     every frame. Runs until Ctrl+C. Use it while rx_gain_sweep.py runs:
         python3 tx_mcs4.py --sweep

  2) image - cuts the file into chunks with a 4-byte header
     [chunk index u16 BE][total chunks u16 BE] and sends it several times:
         python3 tx_mcs4.py --gain 0.5

Offline test without a radio (samples go to a file):
         python3 tx_mcs4.py --out tx.cfile --repeat 1 --interval 5
"""
import argparse
import os
import signal
import sys
import threading
import time

import numpy as np
import pmt
from gnuradio import blocks, gr

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import foo  # noqa: E402
import ieee802_11  # noqa: E402
import wifi_common as W  # noqa: E402
from wifi_phy_hier import wifi_phy_hier  # noqa: E402


def make_chunks(data, size):
    total = (len(data) + size - 1) // size
    if total > 65535:
        sys.exit(f"file needs {total} chunks, the header allows 65535: use a bigger --chunk")
    return [i.to_bytes(2, "big") + total.to_bytes(2, "big") + data[i * size:(i + 1) * size] for i in range(total)]


class BurstTimer(gr.sync_block):
    """Adds a transmit time in the near future to every burst (same job as Packet Pad2 'delay', but does not
    depend on how gr-foo was compiled). The radio then stores the whole burst before it starts sending."""

    def __init__(self, delay):
        gr.sync_block.__init__(self, name="burst_timer", in_sig=[np.complex64], out_sig=[np.complex64])
        self.delay, self.key_len, self.key_time = delay, pmt.intern("packet_len"), pmt.intern("tx_time")

    def work(self, input_items, output_items):
        n = len(output_items[0])
        output_items[0][:] = input_items[0][:n]
        for t in self.get_tags_in_window(0, 0, n, self.key_len):
            at = time.time() + self.delay
            full = int(at)
            self.add_item_tag(0, t.offset, self.key_time,
                              pmt.make_tuple(pmt.from_uint64(full), pmt.from_double(at - full)))
        return n


class FrameSource(gr.basic_block):
    """Publishes payloads to the MAC from a thread (subclasses say which ones and when)."""

    def __init__(self, name):
        gr.basic_block.__init__(self, name=name, in_sig=None, out_sig=None)
        self.message_port_register_out(pmt.intern("out"))
        self.sent, self.done = 0, threading.Event()
        self._halt = threading.Event()
        self.tail = None            # last block before the sink, set by main()
        self.resync = lambda: None  # sets the radio clock again while nothing is on the air

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def stop(self):
        self._halt.set()
        return True

    def drain(self, quiet=0.10, limit=20.0):
        """Wait until the frames already queued have passed the whole flowgraph (slow CPUs need this)."""
        t_end = time.monotonic() + limit
        last, t_last = self.tail.nitems_written(0), time.monotonic()
        while time.monotonic() < t_end and time.monotonic() - t_last < quiet:
            time.sleep(0.01)
            now = self.tail.nitems_written(0)
            if now != last:
                last, t_last = now, time.monotonic()

    def send(self, payload):
        self.message_port_pub(pmt.intern("out"), pmt.cons(pmt.PMT_NIL, pmt.init_u8vector(len(payload), list(payload))))
        self.sent += 1


class ImageSource(FrameSource):
    """One chunk every `interval` ms, the whole file `repeat` times (0 = forever)."""

    def __init__(self, chunks, interval_ms, repeat):
        FrameSource.__init__(self, "image_source")
        self.chunks, self.interval, self.repeat = chunks, interval_ms / 1000.0, repeat

    def _run(self):
        time.sleep(0.5)  # let the radio settle
        n = 0
        while not self._halt.is_set() and (self.repeat == 0 or n < self.repeat):
            self.drain()                 # previous copy is out: safe moment to set the clock again
            time.sleep(0.05)
            self.resync()
            nxt = time.monotonic()
            for c in self.chunks:
                if self._halt.is_set():
                    break
                self.send(c)
                nxt += self.interval
                time.sleep(max(0.0, nxt - time.monotonic()))
            n += 1
        self.drain()
        self.done.set()


class SweepSource(FrameSource):
    """Calibration frames: SWEEP_FRAMES frames per TX gain, over and over."""

    def __init__(self, set_gain, scale, size, cycles=0):
        FrameSource.__init__(self, "sweep_source")
        self.set_gain, self.scale, self.size, self.cycles = set_gain, scale, size, cycles
        rng = np.random.default_rng(4)
        self.filler = rng.integers(0, 256, size, dtype=np.uint8).tobytes()
        self.now = ""

    def _run(self):
        time.sleep(0.5)
        n = cyc = 0
        steps = W.SWEEP_GAINS
        while not self._halt.is_set() and (self.cycles == 0 or cyc < self.cycles):
            for si, g in enumerate(steps):
                self.drain()                     # frames of the previous gain leave the flowgraph ...
                time.sleep(W.SWEEP_GUARD_S)      # ... and the radio
                if self._halt.is_set():
                    break
                self.resync()
                self.set_gain(g)
                self.now = f"TX gain {g:.1f}"
                time.sleep(W.SWEEP_GUARD_S)
                nxt = time.monotonic()
                for k in range(W.SWEEP_FRAMES):
                    h = W.pack_sweep(n, si, len(steps), k, W.SWEEP_FRAMES, g, self.scale)
                    self.send(h + self.filler[len(h):])
                    n += 1
                    nxt += W.SWEEP_INTERVAL_MS / 1000.0
                    time.sleep(max(0.0, nxt - time.monotonic()))
            cyc += 1
        self.drain()
        self.done.set()


def main():
    p = argparse.ArgumentParser(formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument("--sweep", action="store_true", help="gain calibration instead of the image")
    p.add_argument("--gain", type=float, default=0.5, help="normalized TX gain 0..1 (image mode)")
    p.add_argument("--file", default=os.path.join(HERE, "input.png"), help="file to send")
    p.add_argument("--repeat", type=int, default=5, help="how many times to send the file (0 = forever)")
    p.add_argument("--interval", type=float, default=W.INTERVAL_MS, help="ms between frames (image mode)")
    p.add_argument("--chunk", type=int, default=W.CHUNK, help="file bytes per frame (max 1496)")
    p.add_argument("--encoding", default=W.ENCODING, choices=W.ENCODINGS)
    p.add_argument("--freq", type=float, default=W.FREQ)
    p.add_argument("--rate", type=float, default=W.RATE)
    p.add_argument("--scale", type=float, default=W.SCALE, help="amplitude before the DAC")
    p.add_argument("--lo-offset", type=float, default=W.TX_LO_OFFSET, help="TX LO is this far below the channel centre (Hz)")
    p.add_argument("--burst-delay", type=float, default=W.BURST_DELAY_S, help="seconds between queueing and sending a burst")
    p.add_argument("--ant", default="TX/RX", help="TX/RX, or CAL for an internal test that does not use the antenna")
    p.add_argument("--addr", default=W.TX_ADDR)
    p.add_argument("--cycles", type=int, default=0, help="sweep cycles (0 = until Ctrl+C)")
    p.add_argument("--out", default="", help="write samples to this file instead of a USRP")
    a = p.parse_args()

    enc = W.ENCODINGS.index(a.encoding)
    psdu = W.MAC_HDR + 4 + a.chunk + W.FCS
    print(f"MCS: {a.encoding} (gr-ieee802-11 index {enc})  PSDU {psdu} bytes = {8*psdu} bits, "
          f"{W.n_symbols(psdu, enc)} OFDM symbols, {W.frame_ms(psdu, enc, a.rate):.3f} ms per frame", flush=True)

    tb = gr.top_block()
    mac = ieee802_11.mac([0x23] * 6, [0x42] * 6, [0xff] * 6)
    phy = wifi_phy_hier(bandwidth=a.rate, chan_est=ieee802_11.LS, encoding=getattr(ieee802_11, a.encoding),
                        frequency=a.freq, sensitivity=0.56)
    scale = blocks.multiply_const_cc(a.scale)
    scale.set_min_output_buffer(100000)
    pad = foo.packet_pad2(False, False, 0.01, 100, 1000)
    pad.set_min_output_buffer(96000)

    if a.out:
        sink = blocks.file_sink(gr.sizeof_gr_complex, a.out, False)
        set_gain = lambda g: scale.set_k(a.scale * 10 ** (-31.5 * (1 - g) / 20))  # noqa: E731 - emulate the PA gain
        print(f"writing samples to {a.out}", flush=True)
    else:
        from gnuradio import uhd
        sink = uhd.usrp_sink(f"addr={a.addr}", uhd.stream_args(cpu_format="fc32", args="", channels=[0]), "packet_len")
        sink.set_samp_rate(a.rate)
        sink.set_time_now(uhd.time_spec(time.time()), uhd.ALL_MBOARDS)
        if a.lo_offset:
            sink.set_center_freq(uhd.tune_request(a.freq, rf_freq=a.freq - a.lo_offset,
                                                  rf_freq_policy=uhd.tune_request.POLICY_MANUAL), 0)
        else:
            sink.set_center_freq(a.freq, 0)
        sink.set_antenna(a.ant, 0)
        set_gain = lambda g: sink.set_normalized_gain(g, 0)  # noqa: E731
        set_gain(0.0 if a.sweep else a.gain)
        print(f"USRP {a.addr}: {sink.get_center_freq(0)/1e6:.3f} MHz, {sink.get_samp_rate()/1e6:g} MS/s, "
              f"antenna {sink.get_antenna(0)}, LO {a.lo_offset/1e6:g} MHz below centre, gain {sink.get_gain(0):.1f} dB, "
              f"scale {a.scale}, burst delay {1000*a.burst_delay:g} ms", flush=True)

    if a.sweep:
        src = SweepSource(set_gain, a.scale, a.chunk + 4, a.cycles)
        print(f"gain calibration: {len(W.SWEEP_GAINS)} TX gains x {W.SWEEP_FRAMES} frames, "
              f"one cycle = {W.sweep_cycle_s():.1f} s. Ctrl+C to stop.", flush=True)
    else:
        data = open(a.file, "rb").read()
        chunks = make_chunks(data, a.chunk)
        src = ImageSource(chunks, a.interval, a.repeat)
        n = len(chunks) * a.repeat
        print(f"image: {a.file}, {len(data)} bytes -> {len(chunks)} chunks of {a.chunk} B, gain {a.gain}, every "
              f"{a.interval:g} ms, repeat {a.repeat or 'forever'}"
              + (f" = {n} frames, {n*a.interval/1000:.0f} s" if n else ""), flush=True)

    tb.msg_connect((src, "out"), (mac, "app in"))
    tb.msg_connect((mac, "phy out"), (phy, "mac_in"))
    tb.connect(blocks.vector_source_c((0,), False, 1, []), phy)  # PHY RX input unused
    if a.out:
        tb.connect(phy, scale, pad, sink)
        src.tail = pad
    else:
        timer = BurstTimer(a.burst_delay)
        tb.connect(phy, scale, pad, timer, sink)
        src.tail = timer
        src.resync = lambda: sink.set_time_now(uhd.time_spec(time.time()), uhd.ALL_MBOARDS)

    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    tb.start()
    t0 = last = time.time()
    while not stop.is_set() and not src.done.is_set():
        time.sleep(0.1)
        if time.time() - last >= 5:
            last = time.time()
            print(f"[{time.time()-t0:5.0f}s] frames sent: {src.sent}  {getattr(src, 'now', '')}", flush=True)
    time.sleep(0.5)  # let the last frame leave
    tb.stop()
    tb.wait()
    print(f"done: {src.sent} frames in {time.time()-t0:.1f} s", flush=True)


if __name__ == "__main__":
    main()
