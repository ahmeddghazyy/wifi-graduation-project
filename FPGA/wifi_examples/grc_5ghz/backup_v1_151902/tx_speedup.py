#!/usr/bin/env python3
"""Speeds up ~/grc_5ghz/wifi_tx_image.grc in place. Makes a backup first. Safe to run again."""
import os
import shutil
import sys
import time

import yaml

GRC = os.path.expanduser(sys.argv[1] if len(sys.argv) > 1 else "~/grc_5ghz/wifi_tx_image.grc")

IMAGE_TX = '''"""Sends a file: [chunk index u16 BE][total u16 BE][data], one chunk per frame, as fast as the radio allows."""
import os
import threading
import time

import pmt
from gnuradio import gr

NDBPS = (24, 36, 48, 72, 96, 144, 192, 216)      # data bits per OFDM symbol, encodings 0..7
OVERHEAD = 4 + 24 + 4                            # our chunk header + MAC header + CRC
MIN_PAD = 18       # with fewer pad bits the RX Viterbi decoder loses good frames (measured, all 8 encodings)


def pad_bits(n, ndbps):
    return -(22 + 8 * (n + OVERHEAD)) % ndbps


def safe(n):
    return all(pad_bits(n, d) >= MIN_PAD for d in NDBPS)


def pick_chunk(wanted, size):
    """largest chunk <= wanted whose full frames and last frame both have enough pad bits"""
    top = max(64, min(int(wanted), 1496))         # 1500-byte MAC limit - 4
    for c in range(top, 63, -1):
        if (c >= size or safe(c)) and (size % c == 0 or safe(size % c)):
            return c
    return next((c for c in range(top, 63, -1) if safe(c)), top)


class blk(gr.basic_block):
    """Image source: cuts the file into chunks and sends it `repeat` times (0 = forever)"""

    def __init__(self, path="~/grc_5ghz/input.png", chunk=1040, interval_ms=3, repeat=20, start_delay=1.0,
                 encoding=2, samp_rate=10e6):
        gr.basic_block.__init__(self, name="Image Source", in_sig=None, out_sig=None)
        self.path, self.chunk, self.interval_ms = path, chunk, interval_ms
        self.repeat, self.start_delay = repeat, start_delay
        self.encoding, self.samp_rate = encoding, samp_rate
        self.message_port_register_out(pmt.intern("out"))
        self._halt = threading.Event()

    def start(self):
        self._halt.clear()
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def stop(self):
        self._halt.set()
        return True

    def gap(self, n):
        """seconds between frames: the interval, but never shorter than the frame itself"""
        d = NDBPS[int(self.encoding)]
        symbols = -(-(22 + 8 * (n + OVERHEAD)) // d)
        air = (400 + 80 * symbols + 1100) / float(self.samp_rate)      # preamble + data + packet_pad2
        return max(self.interval_ms / 1000.0, 1.1 * air + 0.0002)

    def _run(self):
        with open(os.path.expanduser(self.path), "rb") as f:
            data = f.read()
        self._halt.wait(self.start_delay)
        n = sent = 0
        t0 = nxt = time.monotonic()
        wanted = None
        while not self._halt.is_set() and (self.repeat == 0 or n < self.repeat):
            if wanted != self.chunk:             # first copy, or the slider moved
                wanted = self.chunk
                c = pick_chunk(wanted, len(data))
                total = (len(data) + c - 1) // c
                print("IMAGE TX: %d bytes, %d chunks of %d, %d copies, %.1f ms per frame, %.2f s per copy" % (
                    len(data), total, c, self.repeat, 1000 * self.gap(c), total * self.gap(c)), flush=True)
            for i in range(total):
                if self._halt.is_set():
                    return
                p = i.to_bytes(2, "big") + total.to_bytes(2, "big") + data[i * c:(i + 1) * c]
                self.message_port_pub(pmt.intern("out"), pmt.cons(pmt.PMT_NIL, pmt.init_u8vector(len(p), list(p))))
                sent += 1
                nxt = max(nxt, time.monotonic() - 0.05) + self.gap(c)
                self._halt.wait(max(0.0, nxt - time.monotonic()))
            n += 1
            if n == 1 or n % 5 == 0:
                print("IMAGE TX: copy %d finished, %d frames sent, %.2f s" % (n, sent, time.monotonic() - t0), flush=True)
        print("IMAGE TX: done in %.2f s" % (time.monotonic() - t0), flush=True)
'''

with open(GRC) as f:
    d = yaml.safe_load(f)
blocks = {b["name"]: b for b in d["blocks"]}
for n in ("image_source", "encoding", "pdu_length", "interval", "samp_rate"):
    if n not in blocks:
        sys.exit("STOPPED, nothing changed: block '%s' is not in %s" % (n, GRC))
backup = GRC + time.strftime(".backup_%Y%m%d_%H%M%S")
shutil.copy2(GRC, backup)

params = dict(path="~/grc_5ghz/input.png", chunk=1040, interval_ms=3, repeat=20, start_delay=1.0,
              encoding=2, samp_rate=10e6)
live = dict(chunk="pdu_length", interval_ms="interval", encoding="encoding", samp_rate="samp_rate")
doc = "Image source: cuts the file into chunks and sends it `repeat` times (0 = forever)"
p = blocks["image_source"]["parameters"]
p["_source_code"] = IMAGE_TX
p["_io_cache"] = repr(("Image Source", "blk", [(k, repr(v)) for k, v in params.items()], [],
                       [("out", "message", 1)], doc, sorted(live)))
p.update({k: repr(v) for k, v in params.items()})
p.update(live)
blocks["encoding"]["parameters"]["value"] = "2"
blocks["pdu_length"]["parameters"].update(value="1040", start="64", stop="1496", label="pdu_length (bytes per frame)")
blocks["interval"]["parameters"].update(value="3", start="1", label="interval (ms between frames)")
blocks["image_source"]["states"]["state"] = "enabled"
if "blocks_message_strobe_0_0" in blocks:
    blocks["blocks_message_strobe_0_0"]["states"]["state"] = "disabled"
with open(GRC, "w") as f:
    yaml.safe_dump(d, f, default_flow_style=None, sort_keys=False, width=10 ** 6)
print("OK:", GRC, "| backup:", backup)
for n in ("freq", "samp_rate", "lo_offset", "tx_gain", "encoding", "pdu_length", "interval"):
    if n in blocks:
        print("  %-10s = %s" % (n, blocks[n]["parameters"].get("value")))
