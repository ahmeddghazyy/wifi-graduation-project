#!/usr/bin/env python3
"""Makes the 5 GHz GRC files from the original ones (originals are only read). Safe to run again.

wifi_rx.grc        original receiver  + image block on Decode MAC
wifi_tx.grc        original transmitter (Message Strobe test frames)
wifi_tx_image.grc  same transmitter, image block instead of the strobe
"""
import os
import shutil
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ORIG = os.path.dirname(HERE)
FREQ = "5180000000"          # WiFi channel 36: the only radio setting that changes

IMAGE_TX = '''"""Sends a file: [chunk index u16 BE][total u16 BE][data], one chunk per frame."""
import os
import threading
import time

import pmt
from gnuradio import gr


class blk(gr.basic_block):
    """Image source: cuts the file into chunks and sends it `repeat` times (0 = forever)"""

    def __init__(self, path="~/grc_5ghz/input.png", chunk=512, interval_ms=50, repeat=5, start_delay=3.0):
        gr.basic_block.__init__(self, name="Image Source", in_sig=None, out_sig=None)
        self.path, self.chunk, self.interval_ms = path, chunk, interval_ms
        self.repeat, self.start_delay = repeat, start_delay
        self.message_port_register_out(pmt.intern("out"))
        self._halt = threading.Event()

    def start(self):
        self._halt.clear()
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def stop(self):
        self._halt.set()
        return True

    def _run(self):
        data = open(os.path.expanduser(self.path), "rb").read()
        total = (len(data) + self.chunk - 1) // self.chunk
        print("IMAGE TX: %d bytes, %d chunks, %d copies" % (len(data), total, self.repeat), flush=True)
        self._halt.wait(self.start_delay)
        n = sent = 0
        nxt = time.monotonic()
        while not self._halt.is_set() and (self.repeat == 0 or n < self.repeat):
            for i in range(total):
                if self._halt.is_set():
                    return
                p = i.to_bytes(2, "big") + total.to_bytes(2, "big") + data[i * self.chunk:(i + 1) * self.chunk]
                self.message_port_pub(pmt.intern("out"), pmt.cons(pmt.PMT_NIL, pmt.init_u8vector(len(p), list(p))))
                sent += 1
                nxt += self.interval_ms / 1000.0
                self._halt.wait(max(0.0, nxt - time.monotonic()))
            n += 1
            print("IMAGE TX: copy %d finished, %d frames sent" % (n, sent), flush=True)
        print("IMAGE TX: done", flush=True)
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

    def handle(self, msg):
        d = bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        if len(d) <= 24 or d[10:16] != b"\\x23" * 6:
            return
        snr = pmt.dict_ref(pmt.car(msg), pmt.intern("snr"), pmt.PMT_NIL)
        snr = float("nan") if pmt.is_null(snr) else pmt.to_python(snr)
        with self.lock:
            seq, p = (d[22] | d[23] << 8) >> 4, d[24:]
            if self.seqs and seq < self.seqs[-1]:        # TX was restarted
                self.seqs, self.snrs = [], []
            self.seqs.append(seq)
            self.snrs.append(snr)
            idx, total = int.from_bytes(p[:2], "big"), int.from_bytes(p[2:4], "big")
            if len(p) > 4 and idx < total and p != p[:1] * len(p):
                if total != self.total:
                    self.chunks, self.total, self.done, self.n_img = {}, total, False, 0
                self.n_img += 1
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


def epy(name, code, params, ports_in, ports_out, coord, label, doc):
    cache = repr((label, "blk", [(k, repr(v)) for k, v in params.items()],
                  [(p, "message", 1) for p in ports_in], [(p, "message", 1) for p in ports_out], doc, []))
    q = {"_source_code": code, "_io_cache": cache, "affinity": "", "alias": "", "comment": "",
         "maxoutbuf": "0", "minoutbuf": "0"}
    q.update({k: repr(v) for k, v in params.items()})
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
                               dict(path="~/grc_5ghz/input.png", chunk=512, interval_ms=50, repeat=5, start_delay=3.0),
                               [], ["out"], [16, 340], "Image Source",
                               "Image source: cuts the file into chunks and sends it `repeat` times (0 = forever)"))
        d["connections"].append(["image_source", "out", "ieee802_11_mac_0", "app in"])
    save(d, fn)

shutil.copy(os.path.join(ORIG, "wifi_phy_hier.grc"), HERE)
shutil.copy(os.path.join(ORIG, "zc702", "input.png"), HERE)
print("built:", ", ".join(sorted(f for f in os.listdir(HERE) if f.endswith(".grc"))))
