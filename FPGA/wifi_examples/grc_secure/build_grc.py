#!/usr/bin/env python3
"""Makes the encrypted-link GRC files from grc_5ghz (only read). Radio settings are not touched.

The Python encryption/decryption programs talk to GRC over TCP inside the laptop (127.0.0.1):
TX  program -> Data From Python -> Chunk Sender -> WiFi MAC
RX  Decode MAC -> Chunk Receiver -> Data To Python <-> program -> Image Viewer
"""
import os
import shutil
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.join(os.path.dirname(HERE), "grc_5ghz")

FROM_PY = '''"""Receives data (bytes) from a Python program on this laptop and hands it to the next block.

message   "GP2L" | flags u8 (1 = encrypted) | length u32 | extension (8) | bytes      answer  "OK"
"""
import socket
import struct
import threading

import pmt
from gnuradio import gr


def recv_exact(c, n):
    b = bytearray()
    while len(b) < n:
        x = c.recv(min(65536, n - len(b)))
        if not x:
            raise ConnectionError("connection closed early")
        b += x
    return bytes(b)


class blk(gr.basic_block):
    """Data From Python: waits for the encryption program on a local TCP port"""

    def __init__(self, port=53001):
        gr.basic_block.__init__(self, name="Data From Python", in_sig=None, out_sig=None)
        self.port = port
        self.message_port_register_out(pmt.intern("out"))
        self._halt = threading.Event()
        self._thread = None

    def start(self):
        self._halt.clear()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._halt.set()
        if self._thread:
            self._thread.join(2)
        return True

    def _serve(self):
        with socket.socket() as srv:
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                srv.bind(("127.0.0.1", self.port))
            except OSError as e:
                print("\\nDATA FROM PYTHON: port %d: %s" % (self.port, e), flush=True)
                return
            srv.listen(5)
            srv.settimeout(0.3)
            print("\\nDATA FROM PYTHON: ready on port %d" % self.port, flush=True)
            while not self._halt.is_set():
                try:
                    c, _ = srv.accept()
                except socket.timeout:
                    continue
                with c:
                    try:
                        self._one(c)
                    except Exception as e:  # noqa: BLE001 - a bad client must not stop the radio
                        print("\\nDATA FROM PYTHON: %s" % e, flush=True)

    def _one(self, c):
        c.settimeout(30)
        magic, flags, n, ext = struct.unpack(">4sBI8s", recv_exact(c, 17))
        if magic != b"GP2L" or not 0 < n <= 33000000:
            raise ValueError("not a valid message")
        data = recv_exact(c, n)
        meta = pmt.dict_add(pmt.make_dict(), pmt.intern("ext"), pmt.intern(ext.rstrip(b"\\0").decode("ascii", "replace") or "bin"))
        meta = pmt.dict_add(meta, pmt.intern("enc"), pmt.from_bool(bool(flags & 1)))
        print("\\nDATA FROM PYTHON: got %d bytes%s" % (n, " (ENCRYPTED)" if flags & 1 else ""), flush=True)
        self.message_port_pub(pmt.intern("out"), pmt.cons(meta, pmt.init_u8vector(n, list(data))))
        c.sendall(b"OK")
'''

TO_PY = '''"""Gives every complete received file to a Python program on this laptop, waits for the image it
sends back and passes it on. If the program is not running yet it keeps trying.

message   "GP2L" | flags u8 (1 = encrypted) | length u32 | extension (8) | bytes      (same format back, length 0 = no image)
"""
import queue
import socket
import struct
import threading
import time

import pmt
from gnuradio import gr


def recv_exact(c, n):
    b = bytearray()
    while len(b) < n:
        x = c.recv(min(65536, n - len(b)))
        if not x:
            raise ConnectionError("the program closed the connection without an answer")
        b += x
    return bytes(b)


class blk(gr.basic_block):
    """Data To Python: hands the received data to the decryption program"""

    def __init__(self, port=53002, reply_timeout_s=300.0):
        gr.basic_block.__init__(self, name="Data To Python", in_sig=None, out_sig=None)
        self.port, self.reply_timeout_s = port, reply_timeout_s
        self.message_port_register_in(pmt.intern("in"))
        self.message_port_register_out(pmt.intern("out"))
        self.set_msg_handler(pmt.intern("in"), self.handle)
        self._q, self._halt = queue.Queue(), threading.Event()

    def start(self):
        self._halt.clear()
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def stop(self):
        self._halt.set()
        return True

    def handle(self, msg):
        self._q.put(msg)

    def _run(self):
        while not self._halt.is_set():
            try:
                msg = self._q.get(timeout=0.3)
            except queue.Empty:
                continue
            try:
                self._one(msg)
            except Exception as e:  # noqa: BLE001 - report it, the radio keeps running
                print("\\nDATA TO PYTHON: %s (the received file is saved)" % e, flush=True)

    def _connect(self):
        told = False
        while not self._halt.is_set():
            try:
                return socket.create_connection(("127.0.0.1", self.port), timeout=2)
            except OSError:
                if not told:
                    told = True
                    print("\\nDATA TO PYTHON: waiting for the decryption program on port %d" % self.port, flush=True)
                time.sleep(0.5)
        raise ConnectionError("stopped before the program was ready")

    def _one(self, msg):
        meta, data = pmt.car(msg), bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        ext = pmt.symbol_to_string(pmt.dict_ref(meta, pmt.intern("ext"), pmt.intern("bin")))
        enc = pmt.to_bool(pmt.dict_ref(meta, pmt.intern("enc"), pmt.PMT_F))
        with self._connect() as c:
            c.sendall(struct.pack(">4sBI8s", b"GP2L", int(enc), len(data), ext.encode()[:8]) + data)
            print("\\nDATA TO PYTHON: sent %d bytes%s, waiting for the image" % (len(data), " (ENCRYPTED)" if enc else ""), flush=True)
            t = time.time()
            c.settimeout(self.reply_timeout_s)
            magic, _, n, rext = struct.unpack(">4sBI8s", recv_exact(c, 17))
            if magic != b"GP2L":
                raise ValueError("unexpected answer from the program")
            img = recv_exact(c, n) if n else b""
        if not img:
            print("\\nDATA TO PYTHON: the program took the data and sent no image back", flush=True)
            return
        print("\\nDATA TO PYTHON: image back after %.2f s, %d bytes" % (time.time() - t, n), flush=True)
        meta = pmt.dict_add(meta, pmt.intern("ext"), pmt.intern(rext.rstrip(b"\\0").decode("ascii", "replace") or "png"))
        self.message_port_pub(pmt.intern("out"), pmt.cons(meta, pmt.init_u8vector(len(img), list(img))))
'''

SENDER = '''"""Adds a small file header, cuts into chunks and sends them, `repeat` times (0 = forever).

file    "GP2F" | flags u8 (1 = encrypted) | length u32 | md5 (16) | extension (8) | bytes
frame   "G2" | transfer id (4) | chunk index u16 | total u16 | data
"""
import hashlib
import os
import queue
import struct
import threading
import time

import pmt
from gnuradio import gr


class blk(gr.basic_block):
    """Chunk Sender: numbers the chunks and sends them to the WiFi MAC"""

    def __init__(self, chunk=512, interval_ms=50, repeat=5, start_delay=3.0):
        gr.basic_block.__init__(self, name="Chunk Sender", in_sig=None, out_sig=None)
        self.chunk, self.interval_ms, self.repeat, self.start_delay = chunk, interval_ms, repeat, start_delay
        self.message_port_register_in(pmt.intern("in"))
        self.message_port_register_out(pmt.intern("out"))
        self.set_msg_handler(pmt.intern("in"), self.handle)
        self._halt, self._q = threading.Event(), queue.Queue()

    def start(self):
        self._halt.clear()
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def stop(self):
        self._halt.set()
        return True

    def handle(self, msg):
        self._q.put(msg)

    def _run(self):
        while not self._halt.is_set():
            try:
                msg = self._q.get(timeout=0.3)
            except queue.Empty:
                continue
            self._send(msg)

    def _send(self, msg):
        meta, data = pmt.car(msg), bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        ext = pmt.symbol_to_string(pmt.dict_ref(meta, pmt.intern("ext"), pmt.intern("bin")))
        enc = pmt.to_bool(pmt.dict_ref(meta, pmt.intern("enc"), pmt.PMT_F))
        md5, tid = hashlib.md5(data).digest(), os.urandom(4)
        blob = b"GP2F" + struct.pack(">BI", int(enc), len(data)) + md5 + ext.encode()[:8].ljust(8, b"\\0") + data
        total = (len(blob) + self.chunk - 1) // self.chunk
        if total > 65535:
            print("\\nCHUNK SENDER: file too big", flush=True)
            return
        print("\\nCHUNK SENDER: %d bytes%s, %d chunks, %d copies, about %.0f s" % (
            len(blob), " (ENCRYPTED)" if enc else "", total, self.repeat, total * self.repeat * self.interval_ms / 1000.0), flush=True)
        self._halt.wait(self.start_delay)
        n = sent = 0
        nxt = time.monotonic()
        while not self._halt.is_set() and (self.repeat == 0 or n < self.repeat):
            for i in range(total):
                if self._halt.is_set():
                    return
                p = b"G2" + tid + struct.pack(">HH", i, total) + blob[i * self.chunk:(i + 1) * self.chunk]
                self.message_port_pub(pmt.intern("out"), pmt.cons(pmt.PMT_NIL, pmt.init_u8vector(len(p), list(p))))
                sent += 1
                nxt += self.interval_ms / 1000.0
                self._halt.wait(max(0.0, nxt - time.monotonic()))
            n += 1
            print("\\nCHUNK SENDER: copy %d finished, %d frames sent" % (n, sent), flush=True)
        print("\\nCHUNK SENDER: done", flush=True)
'''

RECEIVER = '''"""Collects the chunks that passed the CRC, rebuilds the sent file and checks its MD5."""
import hashlib
import os
import struct
import threading
import time

import pmt
from gnuradio import gr


class blk(gr.basic_block):
    """Chunk Receiver: puts the chunks back together and checks the MD5 sent by the TX"""

    def __init__(self, outdir="@OUTDIR@"):
        gr.basic_block.__init__(self, name="Chunk Receiver", in_sig=None, out_sig=None)
        self.outdir = outdir
        self.message_port_register_in(pmt.intern("in"))
        self.message_port_register_out(pmt.intern("out"))
        self.set_msg_handler(pmt.intern("in"), self.handle)
        self.lock = threading.Lock()
        self.tid, self.total, self.chunks, self.done = None, 0, {}, False
        self.seqs, self.snrs, self.last = [], [], 0.0

    def handle(self, msg):
        d = bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        if len(d) <= 24 or d[10:16] != b"\\x23" * 6:
            return
        snr = pmt.dict_ref(pmt.car(msg), pmt.intern("snr"), pmt.PMT_NIL)
        snr = float("nan") if pmt.is_null(snr) else pmt.to_python(snr)
        with self.lock:
            seq, p = (d[22] | d[23] << 8) >> 4, d[24:]
            if len(p) > 10 and p[:2] == b"G2":
                tid = p[2:6]
                i, total = struct.unpack(">HH", p[6:10])
                if (tid, total) != (self.tid, self.total):   # a new file starts
                    self.report_missing()
                    self.tid, self.total, self.chunks, self.done = tid, total, {}, False
                    self.seqs, self.snrs, self.last = [], [], 0.0
                if self.seqs and seq < self.seqs[-1] - 2048:  # 12-bit counter wrapped
                    seq += 4096 * ((self.seqs[-1] - seq + 2048) // 4096)
                self.seqs.append(seq)
                self.snrs.append(snr)
                if i < total:
                    self.chunks.setdefault(i, p[10:])
                if len(self.chunks) == total and not self.done:
                    self.done = True
                    self.finish()
            if self.seqs and time.time() - self.last > 1.0:
                self.last = time.time()
                self.status()

    def status(self):
        sent, got = self.seqs[-1] - self.seqs[0] + 1, len(set(self.seqs))
        print("\\nRX: frames %d of %d (lost %.1f%%) | SNR median %.1f dB | file %d/%d chunks" % (
            got, sent, 100.0 * (1 - got / sent), sorted(self.snrs)[len(self.snrs) // 2], len(self.chunks), self.total), flush=True)

    def base(self):
        """<outdir>/<date>_<time>: every file of one reception starts with it, all in the same folder"""
        d = os.path.expanduser(self.outdir)
        os.makedirs(d, exist_ok=True)
        name = t = time.strftime("%Y%m%d_%H%M%S")
        k = 2
        while any(f.startswith(name + "_") for f in os.listdir(d)):
            name, k = "%s-%d" % (t, k), k + 1
        return os.path.join(d, name)

    def finish(self):
        blob = b"".join(self.chunks[i] for i in range(self.total))
        if blob[:4] != b"GP2F":
            print("\\nCHUNK RECEIVER: unknown file header", flush=True)
            return
        flags, n = struct.unpack(">BI", blob[4:9])
        md5, ext, data = blob[9:25], blob[25:33].rstrip(b"\\0").decode("ascii", "replace"), blob[33:33 + n]
        ok = hashlib.md5(data).digest() == md5
        base = self.base()
        path = base + ("_encrypted.bin" if flags & 1 else "_received.bin")
        with open(path, "wb") as f:
            f.write(data)
        print("\\nCHUNK RECEIVER: COMPLETE, %d bytes%s, %s -> %s" % (
            len(data), " (ENCRYPTED)" if flags & 1 else "", "MD5 MATCH" if ok else "MD5 WRONG", path), flush=True)
        if not ok:
            return
        meta = pmt.make_dict()
        for k, v in (("ext", ext), ("base", base)):
            meta = pmt.dict_add(meta, pmt.intern(k), pmt.intern(v))
        meta = pmt.dict_add(meta, pmt.intern("enc"), pmt.from_bool(bool(flags & 1)))
        self.message_port_pub(pmt.intern("out"), pmt.cons(meta, pmt.init_u8vector(len(data), list(data))))

    def stop(self):
        with self.lock:
            if self.seqs:
                self.status()
            self.report_missing()
        return True

    def report_missing(self):
        if self.chunks and not self.done:
            miss = sorted(set(range(self.total)) - set(self.chunks))
            print("\\nCHUNK RECEIVER: INCOMPLETE, %d of %d chunks missing: %s. Not given to the program." % (
                len(miss), self.total, miss[:20]), flush=True)
'''

VIEWER = '''"""Saves the decrypted image, compares it with the original picture and opens it."""
import io
import os
import subprocess

import pmt
from gnuradio import gr


class blk(gr.basic_block):
    """Image Viewer: saves the decrypted image, compares it with the original and opens it"""

    def __init__(self, original="@REF@", open_image=True):
        gr.basic_block.__init__(self, name="Image Viewer", in_sig=None, out_sig=None)
        self.original, self.open_image = original, open_image
        self.message_port_register_in(pmt.intern("in"))
        self.set_msg_handler(pmt.intern("in"), self.handle)

    def compare(self, data):
        """(is it an image, text)"""
        try:
            import numpy as np
            from PIL import Image
        except ImportError:
            return True, "(Pillow/numpy missing: not checked)"
        try:
            a = np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))
        except Exception:  # noqa: BLE001 - any decoder error means it is not an image
            return False, "NOT A VALID IMAGE (wrong key or still encrypted?)"
        try:
            ref = open(os.path.expanduser(self.original), "rb").read()
            b = np.asarray(Image.open(io.BytesIO(ref)).convert("RGB"))
        except Exception:  # noqa: BLE001
            return True, "%dx%d (no original to compare with)" % a.shape[1::-1]
        if a.shape != b.shape:
            return True, "size %dx%d, original %dx%d" % (a.shape[1::-1] + b.shape[1::-1])
        mse = float(((a.astype(float) - b.astype(float)) ** 2).mean())
        if mse == 0:
            return True, "100%% of the pixels equal to the original%s" % (" (file identical too)" if data == ref else "")
        return True, "PSNR %.2f dB against the original (the AI codec is lossy, so not 100%% equal)" % (10 * np.log10(255.0 ** 2 / mse))

    def handle(self, msg):
        meta, data = pmt.car(msg), bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        get = lambda k, d: pmt.symbol_to_string(pmt.dict_ref(meta, pmt.intern(k), pmt.intern(d)))
        path = get("base", "/tmp/received") + "_image." + (get("ext", "png") or "png")
        with open(path, "wb") as f:
            f.write(data)
        valid, text = self.compare(data)
        print("\\nIMAGE VIEWER: %s -> %s" % (text, path), flush=True)
        if self.open_image and valid:
            try:
                subprocess.Popen(["xdg-open", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError as e:
                print("\\nIMAGE VIEWER: could not open it: %s" % e, flush=True)
'''

def block(d, name):
    return next(b for b in d["blocks"] if b["name"] == name)


def epy(name, label, code, params, pin, pout, coord):
    doc = code.split('"""')[3]
    cache = repr((label, "blk", [(k, repr(v)) for k, v in params.items()],
                  [(p, "message", 1) for p in pin], [(p, "message", 1) for p in pout], doc, []))
    q = {"_source_code": code, "_io_cache": cache, "affinity": "", "alias": "", "comment": "", "maxoutbuf": "0", "minoutbuf": "0"}
    q.update({k: repr(v) for k, v in params.items()})
    return {"name": name, "id": "epy_block", "parameters": q,
            "states": {"bus_sink": False, "bus_source": False, "bus_structure": None, "coordinate": coord, "rotation": 0, "state": "enabled"}}


def save(d, fn):
    with open(os.path.join(HERE, fn), "w") as f:
        yaml.safe_dump(d, f, default_flow_style=None, sort_keys=False, width=10 ** 6)


def without(d, name):
    d["blocks"] = [b for b in d["blocks"] if b["name"] != name]
    d["connections"] = [c for c in d["connections"] if name not in c]


# ---- transmitter
d = yaml.safe_load(open(os.path.join(BASE, "wifi_tx_image.grc")))
without(d, "image_source")
d["options"]["parameters"]["id"] = "wifi_tx_secure"
d["blocks"] += [
    epy("data_from_python", "Data From Python", FROM_PY, dict(port=53001), [], ["out"], [16, 820]),
    epy("chunk_sender", "Chunk Sender", SENDER, dict(chunk=512, interval_ms=50, repeat=5, start_delay=3.0), ["in"], ["out"], [280, 820])]
d["connections"] += [["data_from_python", "out", "chunk_sender", "in"], ["chunk_sender", "out", "ieee802_11_mac_0", "app in"]]
save(d, "wifi_tx_secure.grc")
# ---- receiver
d = yaml.safe_load(open(os.path.join(BASE, "wifi_rx.grc")))
without(d, "image_sink")
d["options"]["parameters"]["id"] = "wifi_rx_secure"
out, ref = os.path.join(HERE, "received"), os.path.join(HERE, "input.png")
d["blocks"] += [
    epy("chunk_receiver", "Chunk Receiver", RECEIVER.replace("@OUTDIR@", out), dict(outdir=out), ["in"], ["out"], [1096, 780]),
    epy("data_to_python", "Data To Python", TO_PY, dict(port=53002, reply_timeout_s=300.0), ["in"], ["out"], [1096, 900]),
    epy("image_viewer", "Image Viewer", VIEWER.replace("@REF@", ref), dict(original=ref, open_image=True), ["in"], [], [1360, 900])]
d["connections"] += [["ieee802_11_decode_mac_0", "out", "chunk_receiver", "in"], ["chunk_receiver", "out", "data_to_python", "in"],
                     ["data_to_python", "out", "image_viewer", "in"]]
save(d, "wifi_rx_secure.grc")
for f in ("wifi_phy_hier.grc", "input.png"):
    shutil.copy(os.path.join(BASE, f), HERE)
print("built:", ", ".join(sorted(f for f in os.listdir(HERE) if f.endswith(".grc"))))
