"""Collects the chunks that passed the CRC, rebuilds the sent file and checks its MD5."""
import hashlib
import os
import struct
import threading
import time

import pmt
from gnuradio import gr


class blk(gr.basic_block):
    """Chunk Receiver: puts the chunks back together and checks the MD5 sent by the TX"""

    def __init__(self, outdir="/home/ahmed/Graduation Project 2/wifi_examples/grc_secure/received"):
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
        if len(d) <= 24 or d[10:16] != b"\x23" * 6:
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
        print("\nRX: frames %d of %d (lost %.1f%%) | SNR median %.1f dB | file %d/%d chunks" % (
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
            print("\nCHUNK RECEIVER: unknown file header", flush=True)
            return
        flags, n = struct.unpack(">BI", blob[4:9])
        md5, ext, data = blob[9:25], blob[25:33].rstrip(b"\0").decode("ascii", "replace"), blob[33:33 + n]
        ok = hashlib.md5(data).digest() == md5
        base = self.base()
        path = base + ("_encrypted.bin" if flags & 1 else "_received.bin")
        with open(path, "wb") as f:
            f.write(data)
        print("\nCHUNK RECEIVER: COMPLETE, %d bytes%s, %s -> %s" % (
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
            print("\nCHUNK RECEIVER: INCOMPLETE, %d of %d chunks missing: %s. Not given to the program." % (
                len(miss), self.total, miss[:20]), flush=True)
