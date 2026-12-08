#!/usr/bin/env python3
"""Makes the encrypted-link GRC files from grc_5ghz (only read). Radio settings are not touched.

TX  File Reader -> Encrypt -> Chunk Sender -> WiFi MAC
RX  Decode MAC -> Chunk Receiver -> Decrypt -> Image Viewer
"""
import os
import shutil
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.join(os.path.dirname(HERE), "grc_5ghz")

READER = '''"""Reads the file once and hands its bytes to the next block."""
import os
import threading
import time

import pmt
from gnuradio import gr


class blk(gr.basic_block):
    """File Reader: reads the image that will be sent"""

    def __init__(self, path="~/grc_secure/input.png"):
        gr.basic_block.__init__(self, name="File Reader", in_sig=None, out_sig=None)
        self.path = path
        self.message_port_register_out(pmt.intern("out"))

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def _run(self):
        time.sleep(1.0)
        data = open(os.path.expanduser(self.path), "rb").read()
        ext = os.path.splitext(self.path)[1].lstrip(".") or "bin"
        print("\\nFILE READER: %s, %d bytes" % (self.path, len(data)), flush=True)
        meta = pmt.dict_add(pmt.make_dict(), pmt.intern("ext"), pmt.intern(ext))
        self.message_port_pub(pmt.intern("out"), pmt.cons(meta, pmt.init_u8vector(len(data), list(data))))
'''

# Encrypt and Decrypt share everything except the direction
CRYPT = '''"""@WORD@ step. mode:
  off      pass the bytes through unchanged
  test     stand-in cipher to try the path (NOT secure, only for testing)
  command  run the real system:  command = "program {in} {out}"  ({in} and {out} are files)
"""
import hashlib
import os
import shlex
import subprocess
import tempfile
import threading
import time

import pmt
from gnuradio import gr


class blk(gr.basic_block):
    """@WORD@: off, test, or command (the real system)"""

    def __init__(self, mode="off", key="test-key", command="", timeout_s=120.0):
        gr.basic_block.__init__(self, name="@WORD@", in_sig=None, out_sig=None)
        self.mode, self.key, self.command, self.timeout_s = mode, key, command, timeout_s
        self.message_port_register_in(pmt.intern("in"))
        self.message_port_register_out(pmt.intern("out"))
        self.set_msg_handler(pmt.intern("in"), self.handle)

    def handle(self, msg):
        threading.Thread(target=self._work, args=(msg,), daemon=True).start()

    def _work(self, msg):
        meta, data = pmt.car(msg), bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        t = time.time()
        try:
            out = self.process(data)
        except Exception as e:  # noqa: BLE001 - report it, do not stop the radio
            print("\\n@UPPER@: FAILED: %s" % e, flush=True)
            return
        print("\\n@UPPER@: mode %s, %d bytes in, %d bytes out, %.2f s" % (self.mode, len(data), len(out), time.time() - t), flush=True)
@META@
        self.message_port_pub(pmt.intern("out"), pmt.cons(meta, pmt.init_u8vector(len(out), list(out))))

    def process(self, data):
        if self.mode == "off":
            return data
        if self.mode == "test":                      # XOR with a key stream, same operation both ways
            ks = b"".join(hashlib.sha256(self.key.encode() + i.to_bytes(8, "big")).digest()
                          for i in range(len(data) // 32 + 1))
            return bytes(a ^ b for a, b in zip(data, ks))
        if self.mode == "command":
            with tempfile.TemporaryDirectory() as d:
                fi, fo = os.path.join(d, "in.bin"), os.path.join(d, "out.bin")
                with open(fi, "wb") as f:
                    f.write(data)
                args = [a.replace("{in}", fi).replace("{out}", fo) for a in shlex.split(os.path.expanduser(self.command))]
                r = subprocess.run(args, capture_output=True, text=True, timeout=self.timeout_s)
                if r.returncode != 0:
                    raise RuntimeError("program returned %d: %s" % (r.returncode, (r.stderr or r.stdout)[-300:]))
                with open(fo, "rb") as f:
                    return f.read()
        raise ValueError("unknown mode %r" % self.mode)
'''

SENDER = '''"""Adds a small file header, cuts into chunks and sends them, `repeat` times (0 = forever).

file    "GP2F" | flags u8 (1 = encrypted) | length u32 | md5 (16) | extension (8) | bytes
frame   "G2" | transfer id (4) | chunk index u16 | total u16 | data
"""
import hashlib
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
        self._halt = threading.Event()

    def start(self):
        self._halt.clear()
        return True

    def stop(self):
        self._halt.set()
        return True

    def handle(self, msg):
        threading.Thread(target=self._send, args=(msg,), daemon=True).start()

    def _send(self, msg):
        meta, data = pmt.car(msg), bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        ext = pmt.symbol_to_string(pmt.dict_ref(meta, pmt.intern("ext"), pmt.intern("bin")))
        enc = pmt.to_bool(pmt.dict_ref(meta, pmt.intern("enc"), pmt.PMT_F))
        md5 = hashlib.md5(data).digest()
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
                p = b"G2" + md5[:4] + struct.pack(">HH", i, total) + blob[i * self.chunk:(i + 1) * self.chunk]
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
            if self.seqs and seq < self.seqs[-1]:            # TX was restarted
                self.seqs, self.snrs = [], []
            self.seqs.append(seq)
            self.snrs.append(snr)
            if len(p) > 10 and p[:2] == b"G2":
                tid = p[2:6]
                i, total = struct.unpack(">HH", p[6:10])
                if (tid, total) != (self.tid, self.total):   # a different file
                    self.tid, self.total, self.chunks, self.done = tid, total, {}, False
                if i < total:
                    self.chunks.setdefault(i, p[10:])
                if len(self.chunks) == total and not self.done:
                    self.done = True
                    self.finish()
            if time.time() - self.last > 1.0:
                self.last = time.time()
                self.status()

    def status(self):
        sent, got = self.seqs[-1] - self.seqs[0] + 1, len(set(self.seqs))
        print("\\nRX: frames %d of %d (lost %.1f%%) | SNR median %.1f dB | file %d/%d chunks" % (
            got, sent, 100.0 * (1 - got / sent), sorted(self.snrs)[len(self.snrs) // 2], len(self.chunks), self.total), flush=True)

    def folder(self):
        out = os.path.join(os.path.expanduser(self.outdir), time.strftime("run_%Y%m%d_%H%M%S"))
        os.makedirs(out, exist_ok=True)
        return out

    def finish(self):
        blob = b"".join(self.chunks[i] for i in range(self.total))
        if blob[:4] != b"GP2F":
            print("\\nCHUNK RECEIVER: unknown file header", flush=True)
            return
        flags, n = struct.unpack(">BI", blob[4:9])
        md5, ext, data = blob[9:25], blob[25:33].rstrip(b"\\0").decode("ascii", "replace"), blob[33:33 + n]
        ok = hashlib.md5(data).digest() == md5
        out = self.folder()
        path = os.path.join(out, "received_encrypted.bin" if flags & 1 else "received_plain.bin")
        with open(path, "wb") as f:
            f.write(data)
        print("\\nCHUNK RECEIVER: COMPLETE, %d bytes%s, %s -> %s" % (
            len(data), " (ENCRYPTED)" if flags & 1 else "", "MD5 MATCH" if ok else "MD5 WRONG", path), flush=True)
        if not ok:
            return
        meta = pmt.make_dict()
        for k, v in (("ext", ext), ("outdir", out)):
            meta = pmt.dict_add(meta, pmt.intern(k), pmt.intern(v))
        meta = pmt.dict_add(meta, pmt.intern("enc"), pmt.from_bool(bool(flags & 1)))
        self.message_port_pub(pmt.intern("out"), pmt.cons(meta, pmt.init_u8vector(len(data), list(data))))

    def stop(self):
        with self.lock:
            if self.seqs:
                self.status()
            if self.chunks and not self.done:
                miss = sorted(set(range(self.total)) - set(self.chunks))
                print("\\nCHUNK RECEIVER: INCOMPLETE, %d of %d chunks missing: %s. Not passed to Decrypt." % (
                    len(miss), self.total, miss[:20]), flush=True)
        return True
'''

VIEWER = '''"""Saves the final image, checks it against the original MD5 and opens it."""
import hashlib
import io
import os
import subprocess

import pmt
from gnuradio import gr


class blk(gr.basic_block):
    """Image Viewer: saves the decrypted image and opens it on the screen"""

    def __init__(self, md5="56c46dbae27c8f040a9cbebb2abe1787", open_image=True):
        gr.basic_block.__init__(self, name="Image Viewer", in_sig=None, out_sig=None)
        self.md5, self.open_image = md5, open_image
        self.message_port_register_in(pmt.intern("in"))
        self.set_msg_handler(pmt.intern("in"), self.handle)

    def handle(self, msg):
        meta, data = pmt.car(msg), bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        get = lambda k, d: pmt.symbol_to_string(pmt.dict_ref(meta, pmt.intern(k), pmt.intern(d)))
        path = os.path.join(get("outdir", "/tmp"), "image." + (get("ext", "bin") or "bin"))
        with open(path, "wb") as f:
            f.write(data)
        res = ""
        if self.md5:
            res = "same as the original (MD5 MATCH)" if hashlib.md5(data).hexdigest() == self.md5 else "DIFFERENT from the original MD5"
        try:
            from PIL import Image
            Image.open(io.BytesIO(data)).load()
            valid = True
        except ImportError:
            valid = True
        except Exception:  # noqa: BLE001 - any decoder error means it is not an image
            valid = False
        print("\\nIMAGE VIEWER: %s%s -> %s" % (res, "" if valid else " | NOT A VALID IMAGE (wrong key or still encrypted?)", path), flush=True)
        if self.open_image and valid:
            try:
                subprocess.Popen(["xdg-open", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError as e:
                print("\\nIMAGE VIEWER: could not open it: %s" % e, flush=True)
'''

META_ENC = '''        meta = pmt.dict_add(meta, pmt.intern("enc"), pmt.from_bool(self.mode != "off"))'''
META_DEC = '''        if pmt.to_bool(pmt.dict_ref(meta, pmt.intern("enc"), pmt.PMT_F)) != (self.mode != "off"):
            print("\\nDECRYPT: WARNING, the TX and this block do not agree (one is off)", flush=True)'''


def crypt(word, meta):
    return CRYPT.replace("@WORD@", word).replace("@UPPER@", word.upper()).replace("@META@", meta)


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


CP = dict(mode="off", key="test-key", command="", timeout_s=120.0)
# ---- transmitter
d = yaml.safe_load(open(os.path.join(BASE, "wifi_tx_image.grc")))
without(d, "image_source")
d["options"]["parameters"]["id"] = "wifi_tx_secure"
d["blocks"] += [
    epy("file_reader", "File Reader", READER, dict(path="~/grc_secure/input.png"), [], ["out"], [16, 820]),
    epy("encrypt", "Encrypt", crypt("Encrypt", META_ENC), dict(CP), ["in"], ["out"], [216, 820]),
    epy("chunk_sender", "Chunk Sender", SENDER, dict(chunk=512, interval_ms=50, repeat=5, start_delay=3.0), ["in"], ["out"], [440, 820])]
d["connections"] += [["file_reader", "out", "encrypt", "in"], ["encrypt", "out", "chunk_sender", "in"],
                     ["chunk_sender", "out", "ieee802_11_mac_0", "app in"]]
save(d, "wifi_tx_secure.grc")
# ---- receiver
d = yaml.safe_load(open(os.path.join(BASE, "wifi_rx.grc")))
without(d, "image_sink")
d["options"]["parameters"]["id"] = "wifi_rx_secure"
out = os.path.join(HERE, "received")
d["blocks"] += [
    epy("chunk_receiver", "Chunk Receiver", RECEIVER.replace("@OUTDIR@", out), dict(outdir=out), ["in"], ["out"], [1096, 780]),
    epy("decrypt", "Decrypt", crypt("Decrypt", META_DEC), dict(CP), ["in"], ["out"], [1096, 900]),
    epy("image_viewer", "Image Viewer", VIEWER, dict(md5="56c46dbae27c8f040a9cbebb2abe1787", open_image=True), ["in"], [], [1320, 900])]
d["connections"] += [["ieee802_11_decode_mac_0", "out", "chunk_receiver", "in"], ["chunk_receiver", "out", "decrypt", "in"],
                     ["decrypt", "out", "image_viewer", "in"]]
save(d, "wifi_rx_secure.grc")
for f in ("wifi_phy_hier.grc", "input.png"):
    shutil.copy(os.path.join(BASE, f), HERE)
print("built:", ", ".join(sorted(f for f in os.listdir(HERE) if f.endswith(".grc"))))
