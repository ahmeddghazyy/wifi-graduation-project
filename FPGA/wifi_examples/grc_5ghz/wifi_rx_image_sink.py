"""Collects the image chunks that passed the CRC, rebuilds the file and checks it."""
import hashlib
import os
import subprocess
import threading
import time

import pmt
from gnuradio import gr


class blk(gr.basic_block):
    """Image sink: rebuilds the file, saves it and compares the MD5"""

    def __init__(self, outdir="/home/ahmed/Graduation Project 2/wifi_examples/grc_5ghz/received", md5="56c46dbae27c8f040a9cbebb2abe1787", open_image=True):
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
        if len(d) <= 24 or d[10:16] != b"\x23" * 6:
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
