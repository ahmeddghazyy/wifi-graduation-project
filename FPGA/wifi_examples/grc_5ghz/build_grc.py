#!/usr/bin/env python3
"""Makes the 5 GHz GRC files from the original ones (originals are only read). Safe to run again.

wifi_rx.grc        original receiver  + image block on Decode MAC
wifi_tx.grc        original transmitter (Message Strobe test frames)
wifi_tx_image.grc  same transmitter, image block instead of the strobe
"""
import os
import shutil
import zipfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ORIG = os.path.dirname(HERE)
FREQ = "5180000000"          # WiFi channel 36: the only radio setting that changes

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

    def __init__(self, path="~/grc_5ghz/input.png", chunk=1496, interval_ms=6, repeat=20, start_delay=1.0,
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

BURST_TIMER = '''"""Gives every frame a transmit time a little in the future, so the USRP has the whole frame before it
starts sending (no underflow "U" inside a frame). Frames never overlap. Needs Sync = PC Clock in the USRP Sink."""
import time

import numpy as np
import pmt
from gnuradio import gr


class blk(gr.sync_block):
    """Burst Timer: adds a tx_time tag to every frame"""

    def __init__(self, delay=0.06, samp_rate=10e6):
        gr.sync_block.__init__(self, name="Burst Timer", in_sig=[np.complex64], out_sig=[np.complex64])
        self.delay, self.samp_rate = delay, samp_rate
        self._free = 0.0                      # time when the previous frame has left the antenna

    def work(self, input_items, output_items):
        n = len(output_items[0])
        output_items[0][:] = input_items[0][:n]
        for t in self.get_tags_in_window(0, 0, n, pmt.intern("packet_len")):
            at = max(time.time() + self.delay, self._free)
            self._free = at + pmt.to_long(t.value) / float(self.samp_rate) + 0.0002
            full = int(at)
            self.add_item_tag(0, t.offset, pmt.intern("tx_time"),
                              pmt.make_tuple(pmt.from_uint64(full), pmt.from_double(at - full)))
        return n
'''

IMAGE_RX = '''"""Collects the image chunks that passed the CRC, rebuilds the file and checks it."""
import hashlib
import os
import subprocess
import threading
import time

import pmt
from gnuradio import gr


class blk(gr.basic_block):
    """Image sink: rebuilds the file, saves it and compares the MD5"""

    def __init__(self, outdir="@OUTDIR@", md5="56c46dbae27c8f040a9cbebb2abe1787", open_image=True):
        gr.basic_block.__init__(self, name="Image Sink", in_sig=None, out_sig=None)
        self.outdir, self.md5, self.open_image = outdir, md5, open_image
        self.message_port_register_in(pmt.intern("in"))
        self.set_msg_handler(pmt.intern("in"), self.handle)
        self.lock = threading.Lock()
        self.chunks, self.total, self.done = {}, None, False
        self.seqs, self.snrs, self.n_img, self.last = [], [], 0, 0.0
        self.t_first = self.t_last = 0.0

    def handle(self, msg):
        d = bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        if len(d) <= 24 or d[10:16] != b"\\x23" * 6:
            return
        snr = pmt.dict_ref(pmt.car(msg), pmt.intern("snr"), pmt.PMT_NIL)
        snr = float("nan") if pmt.is_null(snr) else pmt.to_python(snr)
        with self.lock:
            seq, p = (d[22] | d[23] << 8) >> 4, d[24:]
            now = time.monotonic()
            if self.seqs and (seq < self.seqs[-1] or (self.done and now - self.t_last > 3.0)):   # TX was restarted
                self.seqs, self.snrs = [], []
                self.chunks, self.total, self.done, self.n_img = {}, None, False, 0
            self.t_last = now
            self.seqs.append(seq)
            self.snrs.append(snr)
            idx, total = int.from_bytes(p[:2], "big"), int.from_bytes(p[2:4], "big")
            if len(p) > 4 and idx < total and p != p[:1] * len(p):
                if total != self.total:
                    self.chunks, self.total, self.done, self.n_img = {}, total, False, 0
                self.n_img += 1
                if self.n_img == 1:
                    self.t_first = now
                self.chunks.setdefault(idx, p[4:])
                if len(self.chunks) == total and not self.done:
                    self.done = True
                    self.save()
            if time.time() - self.last > 1.0:
                self.last = time.time()
                self.status()

    def status(self):
        sent = self.seqs[-1] - self.seqs[0] + 1
        got = len(set(self.seqs))
        img = " | image %d/%d chunks" % (len(self.chunks), self.total) if self.total else ""
        print("RX: frames %d of %d (lost %.1f%%) | SNR median %.1f dB%s"
              % (got, sent, 100.0 * (1 - got / sent), sorted(self.snrs)[len(self.snrs) // 2], img), flush=True)

    def save(self):
        size = max(len(c) for i, c in self.chunks.items())
        data = b"".join(self.chunks.get(i, bytes(size)) for i in range(self.total))
        out = os.path.join(os.path.expanduser(self.outdir), time.strftime("run_%Y%m%d_%H%M%S"))
        os.makedirs(out, exist_ok=True)
        path = os.path.join(out, "received.png")
        with open(path, "wb") as f:
            f.write(data)
        missing = sorted(set(range(self.total)) - set(self.chunks))
        if missing:
            res = "INCOMPLETE, %d of %d chunks missing: %s" % (len(missing), self.total, missing[:20])
        else:
            m = hashlib.md5(data).hexdigest()
            res = "COMPLETE, " + ("MD5 MATCH (100% identical)" if m == self.md5 else "MD5 DIFFERENT: " + m)
        print("IMAGE RX: %s -> %s" % (res, path), flush=True)
        print("IMAGE RX: %.2f s from the first frame to the last needed one (%d image frames received)"
              % (self.t_last - self.t_first, self.n_img), flush=True)
        if self.open_image and not missing:      # show it in the desktop image viewer
            try:
                subprocess.Popen(["xdg-open", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError as e:
                print("IMAGE RX: could not open the viewer: %s" % e, flush=True)

    def stop(self):
        with self.lock:
            if self.seqs:
                self.status()
            if self.chunks and not self.done:
                self.save()
        return True
'''


def block(d, name):
    return next(b for b in d["blocks"] if b["name"] == name)


def epy(name, code, params, ports_in, ports_out, coord, label, doc, live=None, stream=False):
    """live = {parameter: GRC expression}: follows a GUI control while running"""
    live = live or {}
    cache = repr((label, "blk", [(k, repr(v)) for k, v in params.items()],
                  [(p, "complex" if stream else "message", 1) for p in ports_in],
                  [(p, "complex" if stream else "message", 1) for p in ports_out], doc, sorted(live)))
    q = {"_source_code": code, "_io_cache": cache, "affinity": "", "alias": "", "comment": "",
         "maxoutbuf": "0", "minoutbuf": "100000" if stream else "0"}
    q.update({k: repr(v) for k, v in params.items()})
    q.update(live)
    return {"name": name, "id": "epy_block", "parameters": q,
            "states": {"bus_sink": False, "bus_source": False, "bus_structure": None, "coordinate": coord,
                       "rotation": 0, "state": "enabled"}}


def save(d, fn):
    with open(os.path.join(HERE, fn), "w") as f:
        yaml.safe_dump(d, f, default_flow_style=None, sort_keys=False, width=10 ** 6)


# ---- receiver
d = yaml.safe_load(open(os.path.join(ORIG, "wifi_rx.grc")))
block(d, "freq")["parameters"]["value"] = FREQ
block(d, "blocks_message_debug_0")["states"]["state"] = "disabled"   # hex dump of every frame hides the results
block(d, "ieee802_11_parse_mac_0")["parameters"]["debug"] = "False"  # prints raw image bytes; Image Sink reports instead
block(d, "ieee802_11_decode_mac_0")["parameters"]["log"] = "False"   # one console line per frame slows the receiver
out = os.path.join(HERE, "received")
d["blocks"].append(epy("image_sink", IMAGE_RX.replace("@OUTDIR@", out),
                       {"outdir": out, "md5": "56c46dbae27c8f040a9cbebb2abe1787", "open_image": True},
                       ["in"], [], [1096, 780], "Image Sink", "Image sink: rebuilds the file, saves it and compares the MD5"))
d["connections"].append(["ieee802_11_decode_mac_0", "out", "image_sink", "in"])
save(d, "wifi_rx.grc")

# ---- transmitters
for fn, image in (("wifi_tx.grc", False), ("wifi_tx_image.grc", True)):
    d = yaml.safe_load(open(os.path.join(ORIG, "wifi_tx.grc")))
    block(d, "freq")["parameters"]["value"] = FREQ
    block(d, "tx_gain")["parameters"]["value"] = "0.9"
    d["blocks"] = [b for b in d["blocks"] if b["name"] != "osmosdr_sink_0"]      # was disabled already
    d["connections"] = [c for c in d["connections"] if "osmosdr_sink_0" not in c]
    if image:
        d["options"]["parameters"]["id"] = "wifi_tx_image"
        block(d, "blocks_message_strobe_0_0")["states"]["state"] = "disabled"
        d["blocks"].append(epy("image_source", IMAGE_TX,
                               dict(path="~/grc_5ghz/input.png", chunk=1496, interval_ms=6, repeat=20, start_delay=1.0,
                                    encoding=2, samp_rate=10e6),
                               [], ["out"], [16, 340], "Image Source",
                               "Image source: cuts the file into chunks and sends it `repeat` times (0 = forever)",
                               live=dict(chunk="pdu_length", interval_ms="interval", encoding="encoding", samp_rate="samp_rate")))
        for name, values in (("encoding", dict(value="2")),                          # QPSK 1/2
                             ("lo_offset", dict(value="11e6")),                        # TX carrier leak out of the RX band
                             ("pdu_length", dict(value="1496", start="64", stop="1496", label="pdu_length (bytes per frame)")),
                             ("interval", dict(value="6", start="1", label="interval (ms between frames)"))):
            block(d, name)["parameters"].update(values)
        d["blocks"].append(epy("burst_timer", BURST_TIMER, dict(delay=0.06, samp_rate=10e6), ["0"], ["0"], [500, 580],
                               "Burst Timer", "Burst Timer: adds a tx_time tag to every frame",
                               live=dict(samp_rate="samp_rate"), stream=True))
        d["connections"].append(["image_source", "out", "ieee802_11_mac_0", "app in"])
        d["connections"] = [c for c in d["connections"] if c != ["foo_packet_pad2_0", "0", "uhd_usrp_sink_0", "0"]]
        d["connections"] += [["foo_packet_pad2_0", "0", "burst_timer", "0"], ["burst_timer", "0", "uhd_usrp_sink_0", "0"]]
    save(d, fn)

shutil.copy(os.path.join(ORIG, "wifi_phy_hier.grc"), HERE)
shutil.copy(os.path.join(ORIG, "zc702", "input.png"), HERE)
# ---- package for the TX laptop (unpacks to ~/grc_5ghz)
with zipfile.ZipFile(os.path.join(HERE, "grc_5ghz_tx.zip"), "w", zipfile.ZIP_DEFLATED) as z:
    for fn in ("wifi_phy_hier.grc", "wifi_tx.grc", "wifi_tx_image.grc", "input.png"):
        z.write(os.path.join(HERE, fn), "grc_5ghz/" + fn)
print("built:", ", ".join(sorted(f for f in os.listdir(HERE) if f.endswith(".grc"))))
