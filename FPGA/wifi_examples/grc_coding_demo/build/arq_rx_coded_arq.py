
import hashlib
import os
import struct
import subprocess
import threading
import time

import pmt
from gnuradio import gr

NDBPS = (24, 36, 48, 72, 96, 144, 192, 216)   # data bits per OFDM symbol, encodings 0..7
MAC_OVERHEAD = 24 + 4                          # MAC header + CRC
MIN_PAD = 18     # fewer pad bits: the RX Viterbi decoder loses good frames (measured in grc_5ghz, all encodings)

DATA, POLL, FEED, ACK, HELLO, REPLY = b"AD", b"AP", b"AF", b"AA", b"AH", b"AR"
F_POLL, F_ACK_EACH = 1, 2                      # DATA flags: "answer with feedback now", "stop-and-wait"
H_DATA = struct.Struct(">2s4sHHHBB")           # type, transfer id, seq, total, chunk length, round, flags
H_POLL = struct.Struct(">2s4sHB")              # type, transfer id, total, round
H_FEED = struct.Struct(">2s4sHBB")             # type, transfer id, total, round, complete; + bitmap
H_ACK = struct.Struct(">2s4sH")                # type, transfer id, seq
H_HELLO = struct.Struct(">2sId")               # type, number, send time
H_REPLY = struct.Struct(">2sIdf")              # type, number, send time (echo), SNR seen by the receiver
FILE_MAGIC = b"AQF1"                           # file header: magic, size u32, md5 (16), extension (8)


def safe(n):
    return all(-(22 + 8 * (n + MAC_OVERHEAD)) % d >= MIN_PAD for d in NDBPS)


def padded(p):
    """zeros at the end until the frame has enough pad bits (every frame type has its own length field)"""
    n = len(p)
    while not safe(n):
        n += 1
    return p + bytes(n - len(p))


def air_s(n, encoding, samp_rate):
    """time on the air of a payload of n bytes, with the 100 + 1000 samples of Packet Pad2"""
    sym = -(-(22 + 8 * (n + MAC_OVERHEAD)) // NDBPS[int(encoding)])
    return (400 + 80 * sym + 1100) / float(samp_rate)


def mac_bytes(s):
    return bytes(int(x, 16) for x in s.split(":"))


def append_csv(path, header, row):
    path = os.path.expanduser(path)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        new = not os.path.exists(path)
        with open(path, "a") as f:
            if new:
                f.write(header + "\n")
            f.write(",".join(str(x) for x in row) + "\n")
    except OSError as e:
        print("could not write %s: %s" % (path, e), flush=True)


class Link:
    """mixin (not a block itself, so GRC finds blk). message ports: 'rx' = frames from Decode MAC (only the peer's are used), 'tx' = payloads to the WiFi MAC"""

    def _init_link(self, name, peer):
        gr.basic_block.__init__(self, name=name, in_sig=None, out_sig=None)
        self.peer = peer
        self.message_port_register_in(pmt.intern("rx"))
        self.message_port_register_out(pmt.intern("tx"))
        self.set_msg_handler(pmt.intern("rx"), self._rx)
        self.cv = threading.Condition()

    def _tx(self, p):
        p = padded(p)
        self.message_port_pub(pmt.intern("tx"), pmt.cons(pmt.PMT_NIL, pmt.init_u8vector(len(p), list(p))))

    def _rx(self, msg):
        d = bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        if len(d) < 26 or d[10:16] != mac_bytes(self.peer):       # our own frames or someone else's
            return
        snr = pmt.dict_ref(pmt.car(msg), pmt.intern("snr"), pmt.PMT_NIL)
        snr = float("nan") if pmt.is_null(snr) else float(pmt.to_python(snr))
        self.on_frame(d[24:], snr)

    def on_frame(self, p, snr):
        raise NotImplementedError


class blk(Link, gr.basic_block):
    """ARQ Receiver: ACK/NACK for every packet, rebuilds the file, checks its MD5, saves and opens it"""

    def __init__(self, outdir="/home/ahmed/Graduation Project 2/wifi_examples/grc_coding_demo/received", open_image=True, peer="23:23:23:23:23:23",
                 log="/home/ahmed/Graduation Project 2/wifi_examples/grc_coding_demo/received/results_rx.csv"):
        self._init_link("ARQ Receiver", peer)
        self.message_port_register_out(pmt.intern("done"))         # -> Link Metrics, after the file is saved
        self.outdir, self.open_image, self.log = outdir, open_image, log
        self.tid, self.total, self.chunks, self.done = None, 0, {}, False
        self.frames = self.dups = 0
        self.t_first = self.t_done = 0.0
        self.hellos, self.t_hello_print, self.last_file = 0, 0.0, None

    def bitmap(self):
        b = bytearray((self.total + 7) // 8)
        for i in self.chunks:
            b[i // 8] |= 1 << (i % 8)
        return bytes(b)

    def on_frame(self, p, snr):
        kind, finished = p[:2], False
        with self.cv:
            if kind == DATA and len(p) >= H_DATA.size:
                _, tid, seq, total, clen, rnd, flags = H_DATA.unpack_from(p)
                if tid != self.tid:                                # a new transfer
                    self.tid, self.total, self.chunks, self.done = tid, total, {}, False
                    self.frames = self.dups = 0
                    self.t_first = time.monotonic()
                    print("ARQ RX: new transfer, %d packets (%s)" % (total, "stop-and-wait" if flags & F_ACK_EACH else "block ACK"),
                          flush=True)
                self.frames += 1
                if seq < total and not self.done:
                    if seq in self.chunks:
                        self.dups += 1
                    self.chunks.setdefault(seq, p[H_DATA.size:H_DATA.size + clen])
                    if len(self.chunks) == total:
                        finished = self._check()
                elif self.done:
                    self.dups += 1
                if flags & F_ACK_EACH:                             # stop-and-wait: ACK this packet now
                    self._tx(H_ACK.pack(ACK, tid, seq))
                if flags & F_POLL:
                    self._feedback(tid, total, rnd)
            elif kind == POLL and len(p) >= H_POLL.size:
                _, tid, total, rnd = H_POLL.unpack_from(p)
                if tid != self.tid:
                    self.tid, self.total, self.chunks, self.done = tid, total, {}, False
                    self.frames = self.dups = 0
                    self.t_first = time.monotonic()
                self._feedback(tid, total, rnd)
            elif kind == HELLO and len(p) >= H_HELLO.size:
                _, n, t = H_HELLO.unpack_from(p)
                self._tx(H_REPLY.pack(REPLY, n, t, snr if snr == snr else 0.0))
                self.hellos += 1
                if time.monotonic() - self.t_hello_print > 1.0:
                    self.t_hello_print = time.monotonic()
                    print("LINK: HELLO %d from the TX, SNR %.1f dB (%d received)" % (n, snr, self.hellos), flush=True)
        if finished:                                               # slow work after the answer has gone out
            threading.Thread(target=self._save, daemon=True).start()

    def _feedback(self, tid, total, rnd):
        """sent twice: it is short, and the TX is silent while it waits for it (half duplex)"""
        f = H_FEED.pack(FEED, tid, total, rnd, int(self.done)) + self.bitmap()
        self._tx(f)
        self._tx(f)

    def _check(self):
        blob = b"".join(self.chunks[i] for i in range(self.total))
        ok = blob[:4] == FILE_MAGIC and len(blob) >= 32
        if ok:
            n, = struct.unpack(">I", blob[4:8])
            data = blob[32:32 + n]
            ok = len(data) == n and hashlib.md5(data).digest() == blob[8:24]
        if not ok:                                                 # should not happen (CRC): ask for everything again
            print("ARQ RX: all packets here but the MD5 is wrong, asking for all again", flush=True)
            self.chunks = {}
            return False
        self.done, self.t_done = True, time.monotonic()
        self.last_file = (data, blob[24:32].rstrip(b"\0").decode("ascii", "replace") or "bin", self.t_done - self.t_first,
                          self.frames, self.dups, self.total, self.tid, self.t_first, self.t_done)
        return True

    def _save(self):
        data, ext, dt, frames, dups, total, tid, t_first, t_done = self.last_file
        d = os.path.expanduser(self.outdir)                        # everything in one folder, no sub-folders
        os.makedirs(d, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        path, k = os.path.join(d, "received_%s.%s" % (stamp, ext)), 2
        while os.path.exists(path):                                # two images in the same second
            path, k = os.path.join(d, "received_%s-%d.%s" % (stamp, k, ext)), k + 1
        with open(path, "wb") as f:
            f.write(data)
        with open(os.path.splitext(path)[0] + ".bin", "wb") as f:  # the same bytes as a plain binary file
            f.write(data)
        print("ARQ RX: COMPLETE, MD5 MATCH, %d bytes in %.3f s (first to last packet) | %d packets, %d frames received, "
              "%d duplicates -> %s" % (len(data), dt, total, frames, dups, path), flush=True)
        append_csv(self.log, "time,bytes,packets,frames_received,duplicates,seconds,md5",
                   [time.strftime("%Y-%m-%d %H:%M:%S"), len(data), total, frames, dups, "%.3f" % dt, hashlib.md5(data).hexdigest()])
        if self.open_image:
            try:
                subprocess.Popen(["xdg-open", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError as e:
                print("ARQ RX: could not open the viewer: %s" % e, flush=True)
        meta = pmt.make_dict()
        for k, v in (("tid", pmt.intern(tid.hex())), ("path", pmt.intern(path)), ("t_first", pmt.from_double(t_first)),
                     ("t_done", pmt.from_double(t_done)), ("frames", pmt.from_long(frames)), ("dups", pmt.from_long(dups)),
                     ("total", pmt.from_long(total))):
            meta = pmt.dict_add(meta, pmt.intern(k), v)
        self.message_port_pub(pmt.intern("done"), pmt.cons(meta, pmt.init_u8vector(len(data), list(data))))
