#!/usr/bin/env python3
"""Builds the ARQ (ACK/NACK) image link: arq_tx.grc (TX laptop) and arq_rx.grc (RX laptop). Safe to run again.

The image is sent once; only lost packets are sent again (the two methods of X. Chen, "Coding in 802.11 WLANs"):
  Block ACK      (thesis 2.4.2): all packets, then one feedback frame with one ACK/NACK bit per packet,
                 then only the NACKed packets, until every packet is ACKed.
  Stop-and-wait  (802.11 DCF, thesis fig. 1.1): one packet, wait for its ACK, retry after a timeout.
                 Kept in the code (mode 1) for comparisons, but not in the GUI: Block ACK is the one we use
                 (faster, and it never gives a packet up).
  Link check     HELLO every 200 ms, both directions, prints SNR and round-trip time.

Both flowgraphs are transceivers on one USRP (one antenna on TX/RX, half duplex). Radio settings are the ones
measured in ../grc_5ghz (read only, never changed by this script).
"""
import os
import zipfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
G5 = os.path.join(os.path.dirname(HERE), "grc_5ghz")
TX_ADDR, RX_ADDR = "192.168.10.101", "192.168.10.100"
TX_MAC, RX_MAC = "23:23:23:23:23:23", "42:42:42:42:42:42"

COMMON = r'''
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
'''

SENDER = COMMON + r'''

class blk(Link, gr.basic_block):
    """ARQ Sender: sends the file once and repeats only what the receiver did not ACK"""

    def __init__(self, path="~/grc_arq/input.png", mode=0, chunk=1433, interval_ms=6, fb_timeout_ms=250,
                 ack_timeout_ms=150, retry_limit=7, start_delay=1.0, send=0, encoding=2, samp_rate=10e6,
                 peer="42:42:42:42:42:42", log="~/grc_arq/results_tx.csv"):
        self._init_link("ARQ Sender", peer)
        self.path, self.mode, self.chunk, self.interval_ms = path, mode, chunk, interval_ms
        self.fb_timeout_ms, self.ack_timeout_ms, self.retry_limit = fb_timeout_ms, ack_timeout_ms, retry_limit
        self.start_delay, self.encoding, self.samp_rate, self.log = start_delay, encoding, samp_rate, log
        self._send, self._want = send, threading.Event()
        self._halt = threading.Event()
        self.tid, self.fb, self.acks, self.ack_t, self.replies = None, None, set(), {}, {}
        self.last_result = None

    # GUI "Send image" button: starts a new transfer when pressed
    @property
    def send(self):
        return self._send

    @send.setter
    def send(self, v):
        if v and not self._send:
            self._want.set()
        self._send = v

    def start(self):
        self._halt.clear()
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def stop(self):
        self._halt.set()
        self._want.set()
        with self.cv:
            self.cv.notify_all()
        return True

    def on_frame(self, p, snr):
        with self.cv:
            t = time.monotonic()
            if p[:2] == FEED and len(p) >= H_FEED.size:
                _, tid, total, rnd, done = H_FEED.unpack_from(p)
                if tid == self.tid:
                    self.fb = (rnd, done, p[H_FEED.size:H_FEED.size + (total + 7) // 8], t, snr)
            elif p[:2] == ACK and len(p) >= H_ACK.size:
                _, tid, seq = H_ACK.unpack_from(p)
                if tid == self.tid:
                    self.acks.add(seq)
                    self.ack_t.setdefault(seq, t)
            elif p[:2] == REPLY and len(p) >= H_REPLY.size:
                _, n, _, rx_snr = H_REPLY.unpack_from(p)
                self.replies[n] = (t, rx_snr, snr)
            self.cv.notify_all()

    def _wait(self, cond, timeout):
        end = time.monotonic() + timeout
        with self.cv:
            while not cond():
                left = end - time.monotonic()
                if left <= 0 or self._halt.is_set():
                    return cond()
                self.cv.wait(left)
            return True

    def _run(self):
        self._halt.wait(self.start_delay)
        if int(self.mode) != 2:
            self._want.set()                       # first transfer starts by itself
        while not self._halt.is_set():
            if int(self.mode) == 2:
                self._link_check()
                continue
            if not self._want.wait(0.2):
                continue
            self._want.clear()
            if not self._halt.is_set() and int(self.mode) != 2:
                try:
                    self._transfer()
                except Exception as e:  # noqa: BLE001 - report, keep the flowgraph running
                    print("ARQ TX: FAILED: %s: %s" % (type(e).__name__, e), flush=True)

    # ------------------------------------------------------------------ transfer
    def _frames(self):
        with open(os.path.expanduser(self.path), "rb") as f:
            data = f.read()
        ext = os.path.splitext(self.path)[1].lstrip(".").encode()[:8]
        blob = FILE_MAGIC + struct.pack(">I", len(data)) + hashlib.md5(data).digest() + ext.ljust(8, b"\0") + data
        c = max(64, min(int(self.chunk), 1500))
        while len(padded(bytes(H_DATA.size + c))) > 1500:           # the MAC takes at most 1500 bytes
            c -= 1
        total = (len(blob) + c - 1) // c
        return data, [blob[i * c:(i + 1) * c] for i in range(total)], c

    def _gap(self, n):
        return max(self.interval_ms / 1000.0, 1.1 * air_s(n, self.encoding, self.samp_rate) + 0.0002)

    def _transfer(self):
        data, chunks, c = self._frames()
        total, mode = len(chunks), int(self.mode)
        with self.cv:
            self.tid, self.fb, self.acks, self.ack_t = os.urandom(4), None, set(), {}
        self.stats = dict(sent=0, polls=0, rounds=0, rtt=[], timeouts=0)
        name = ("BLOCK ACK", "STOP-AND-WAIT")[mode]
        print("ARQ TX: %s, %d bytes, %d packets of %d bytes, encoding %d" % (name, len(data), total, c, int(self.encoding)),
              flush=True)
        self._next = self._t0 = time.monotonic()
        ok, missing = (self._block if mode == 0 else self._stop_and_wait)(chunks)
        dt = time.monotonic() - self._t0
        s = self.stats
        rtt = sorted(s["rtt"])
        med = 1000 * rtt[len(rtt) // 2] if rtt else float("nan")
        print("ARQ TX: %s in %.3f s | %d packets, %d frames sent (%d sent again), %d rounds, %d polls, %d timeouts | "
              "round trip median %.0f ms" % ("COMPLETE, all packets ACKed" if ok else "INCOMPLETE, missing %s" % missing[:20],
                                            dt, total, s["sent"], s["sent"] - total, s["rounds"], s["polls"],
                                            s["timeouts"], med), flush=True)
        self.last_result = dict(ok=ok, seconds=dt, total=total, **s)
        append_csv(self.log, "time,mode,encoding,packets,frames_sent,sent_again,rounds,polls,timeouts,seconds,rtt_median_ms,result",
                   [time.strftime("%Y-%m-%d %H:%M:%S"), name, int(self.encoding), total, s["sent"], s["sent"] - total,
                    s["rounds"], s["polls"], s["timeouts"], "%.3f" % dt, "%.0f" % med, "OK" if ok else "INCOMPLETE"])

    def _data(self, chunks, seq, rnd, flags, pace=True):
        p = H_DATA.pack(DATA, self.tid, seq, len(chunks), len(chunks[seq]), rnd & 255, flags) + chunks[seq]
        if pace:                                  # not faster than the frames can leave the antenna
            now = time.monotonic()
            self._next = max(self._next, now - 0.05)
            if self._next > now:
                self._halt.wait(self._next - now)
            self._next += self._gap(len(padded(p)))
        self._tx(p)
        self.stats["sent"] += 1
        return time.monotonic()

    def _too_long(self):
        return time.monotonic() - self._t0 > 30.0 or self._halt.is_set()

    def _fb_wait(self):
        """feedback timeout: fb_timeout_ms until a round trip is measured, then 2.5 x the measured one (>= 80 ms)"""
        rtt = sorted(self.stats["rtt"])
        if not rtt:
            return self.fb_timeout_ms / 1000.0
        return min(self.fb_timeout_ms / 1000.0, max(0.08, 2.5 * rtt[len(rtt) // 2]))

    def _block(self, chunks):
        total, pending, rnd = len(chunks), list(range(len(chunks))), 0
        while not self._too_long():
            rnd += 1
            self.stats["rounds"] = rnd
            with self.cv:
                self.fb = None
            for k, seq in enumerate(pending):
                t_ask = self._data(chunks, seq, rnd, F_POLL if k == len(pending) - 1 else 0)
            # the last frame asks for feedback; it still has to go through the TX chain and the Burst Timer
            wait = self._fb_wait() + max(0.0, self._next - time.monotonic())
            polls = 0
            while not self._wait(lambda: self.fb is not None and self.fb[0] == (rnd & 255), wait):
                if self._too_long() or polls >= 20:
                    return False, pending
                self.stats["timeouts"] += 1
                polls += 1
                self.stats["polls"] += 1
                self._tx(H_POLL.pack(POLL, self.tid, total, rnd & 255))
                t_ask, wait = time.monotonic(), self._fb_wait()
            rnd_fb, done, bitmap, t_fb, _ = self.fb
            self.stats["rtt"].append(t_fb - t_ask)
            if done:
                return True, []
            pending = [i for i in range(total) if not bitmap[i // 8] >> (i % 8) & 1] or list(range(total))
            print("ARQ TX: round %d: NACK for %d packets %s" % (rnd, len(pending), pending[:12]), flush=True)
        return False, pending

    def _stop_and_wait(self, chunks):
        total, missing = len(chunks), []
        for seq in range(total):
            tries = 0
            while True:
                if self._too_long():
                    return False, list(range(seq, total)) + missing
                rtt = sorted(self.stats["rtt"][-8:])
                rto = self.ack_timeout_ms / 1000.0 if not rtt else max(self.ack_timeout_ms / 1000.0, 2.0 * rtt[len(rtt) // 2])
                if not self.stats["rtt"]:
                    rto *= 3                       # the first frame also waits for the TX chain to start
                t = self._data(chunks, seq, 0, F_ACK_EACH, pace=False)
                if self._wait(lambda: seq in self.acks, rto):
                    self.stats["rtt"].append(self.ack_t[seq] - t)
                    break
                tries += 1
                self.stats["timeouts"] += 1
                if tries > int(self.retry_limit):  # like the 802.11 retry limit: give the packet up
                    missing.append(seq)
                    print("ARQ TX: packet %d dropped after %d tries" % (seq, tries), flush=True)
                    break
            self.stats["rounds"] = max(self.stats["rounds"], tries + 1)
        return not missing, missing

    # ------------------------------------------------------------------ link check
    def _link_check(self):
        n, t_print, sent = 0, time.monotonic(), {}
        print("ARQ TX: LINK CHECK, a HELLO every 200 ms (choose another mode to stop)", flush=True)
        while int(self.mode) == 2 and not self._halt.is_set():
            n += 1
            sent[n] = time.monotonic()
            self._tx(H_HELLO.pack(HELLO, n, time.time()))
            self._halt.wait(0.2)
            if time.monotonic() - t_print >= 1.0:
                t_print = time.monotonic()
                with self.cv:
                    got = [(k, self.replies[k]) for k in sorted(self.replies) if k in sent]
                last = [g for g in got if g[0] > n - 5]
                if last:
                    rtt = sorted(1000 * (r[0] - sent[k]) for k, r in last)
                    print("LINK: %d of the last 5 HELLOs answered | SNR at RX %.1f dB | SNR at TX %.1f dB | round trip %.0f ms"
                          % (len(last), last[-1][1][1], last[-1][1][2], rtt[len(rtt) // 2]), flush=True)
                else:
                    print("LINK: no answer to the last 5 HELLOs (%d sent)" % n, flush=True)
'''

RECEIVER = COMMON + r'''

class blk(Link, gr.basic_block):
    """ARQ Receiver: ACK/NACK for every packet, rebuilds the file, checks its MD5, saves and opens it"""

    def __init__(self, outdir="~/grc_arq/received", open_image=True, peer="23:23:23:23:23:23",
                 log="~/grc_arq/received/results_rx.csv"):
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
'''

METRICS = r'''"""Link Metrics: after every image that arrived complete, computes BER, the bit stream, the rates, SNR,
packet error rate, frequency offset ... and shows them in a report window next to the image.

inputs  frames  = Decode MAC output (every good frame, with SNR and frequency offset)
        done    = ARQ Receiver, when a file is complete and saved
output  report_<time>.png, report_<time>.txt, bitstream_<time>.txt next to the image, a line in metrics.csv,
        the window opens by itself
"""
import collections
import hashlib
import io
import math
import os
import struct
import subprocess
import threading
import time

import numpy as np
import pmt
from gnuradio import gr

NDBPS = (24, 36, 48, 72, 96, 144, 192, 216)
BPSC = (1, 1, 2, 2, 4, 4, 6, 6)
NAMES = ("BPSK 1/2", "BPSK 3/4", "QPSK 1/2", "QPSK 3/4", "16-QAM 1/2", "16-QAM 3/4", "64-QAM 2/3", "64-QAM 3/4")
H_DATA = struct.Struct(">2s4sHHHBB")
MAC_OVERHEAD = 24 + 4


def qfunc(x):
    return 0.5 * math.erfc(x / math.sqrt(2))


def ber_from_snr(snr_db, bpsc):
    """uncoded bit error rate of Gray-mapped BPSK/QPSK/QAM in AWGN, at this SNR per subcarrier (before the Viterbi)"""
    g = 10 ** (snr_db / 10.0)
    if bpsc == 1:
        return qfunc(math.sqrt(2 * g))
    m = 2 ** bpsc
    return min(0.5, 4.0 / bpsc * (1 - 1 / math.sqrt(m)) * qfunc(math.sqrt(3 * g / (m - 1))))


def slicer(s, bpsc):
    """nearest ideal point; constellations of 802.11a with average power 1"""
    if bpsc == 1:
        return np.sign(s.real) + 0j
    m = int(round(math.sqrt(2 ** bpsc)))
    k = math.sqrt(2 * (m * m - 1) / 3.0)            # 1/sqrt(2), 1/sqrt(10), 1/sqrt(42) scaling
    lv = lambda x: np.clip(2 * np.floor(x * k / 2) + 1, -(m - 1), m - 1) / k
    return lv(s.real) + 1j * lv(s.imag)


def air_s(n, enc, samp_rate):
    sym = -(-(22 + 8 * (n + MAC_OVERHEAD)) // NDBPS[enc])
    return (400 + 80 * sym + 1100) / float(samp_rate)


class blk(gr.basic_block):
    """Link Metrics: BER, bit stream, rates, SNR, PER, CFO after every image; opens a report window"""

    def __init__(self, reference="", samp_rate=10e6, freq=5.18e9, peer="23:23:23:23:23:23", open_report=True):
        gr.basic_block.__init__(self, name="Link Metrics", in_sig=None, out_sig=None)
        self.reference, self.samp_rate, self.freq, self.peer, self.open_report = reference, samp_rate, freq, peer, open_report
        # no per-symbol input on purpose: on the air it is thousands of messages per image (noise detections
        # too) and it slowed the receiver down to 22 s per image
        for p, h in (("frames", self._frame), ("done", self._done)):
            self.message_port_register_in(pmt.intern(p))
            self.set_msg_handler(pmt.intern(p), h)
        self.frames = collections.deque(maxlen=5000)      # (time, mac seq, snr, cfo, encoding, payload)
        self.lock = threading.Lock()

    def _frame(self, msg):
        d = bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        if len(d) < 26 or d[10:16] != bytes(int(x, 16) for x in self.peer.split(":")):
            return
        meta = pmt.car(msg)
        get = lambda k, dflt: pmt.to_python(pmt.dict_ref(meta, pmt.intern(k), pmt.from_double(dflt)))
        with self.lock:
            self.frames.append((time.monotonic(), (d[22] | d[23] << 8) >> 4, float(get("snr", float("nan"))),
                                float(get("frequency offset", float("nan"))), int(get("encoding", 0)), d[24:]))

    def _done(self, msg):
        meta, data = pmt.car(msg), bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        info = {k: pmt.to_python(pmt.dict_ref(meta, pmt.intern(k), pmt.PMT_NIL))
                for k in ("tid", "path", "t_first", "t_done", "frames", "dups", "total")}
        threading.Thread(target=self._report, args=(info, data), daemon=True).start()

    # ---------------------------------------------------------------- numbers
    def _measure(self, info, data):
        t0, t1, tid = info["t_first"], info["t_done"], bytes.fromhex(info["tid"])
        time.sleep(0.05)                                  # the last frames are still on their way
        with self.lock:
            fr = [f for f in self.frames if t0 - 0.02 <= f[0] <= t1 + 0.02]
        data_fr = [(f, H_DATA.unpack_from(f[5])) for f in fr if f[5][:2] == b"AD" and len(f[5]) >= H_DATA.size
                   and f[5][2:6] == tid]
        enc = max(set(f[4] for f, _ in data_fr), key=[f[4] for f, _ in data_fr].count) if data_fr else 2
        dt = max(t1 - t0, 1e-6)
        n_bits = 8 * len(data)
        r = dict(file_bytes=len(data), md5=hashlib.md5(data).hexdigest(), seconds=dt, packets=info["total"],
                 encoding=enc, mode="stop-and-wait" if any(h[6] & 2 for _, h in data_fr) else "block ACK")
        r["phy_rate"] = NDBPS[enc] * self.samp_rate / 80.0
        r["goodput"] = n_bits / dt
        r["rx_bits"] = 8 * sum(len(f[5]) + MAC_OVERHEAD for f in fr)
        r["throughput"] = r["rx_bits"] / dt
        r["efficiency"] = r["goodput"] / r["phy_rate"]
        # packet error rate from the 802.11 sequence numbers of the TX frames (12 bits, wraps)
        seqs, base, prev = [], 0, None
        for f in fr:
            s = f[1] + base
            if prev is not None and s < prev - 2048:
                base += 4096
                s += 4096
            seqs.append(s)
            prev = s
        r["frames_rx"] = len(set(seqs))
        r["frames_tx"] = (max(seqs) - min(seqs) + 1) if seqs else 0
        r["per"] = 1 - r["frames_rx"] / r["frames_tx"] if r["frames_tx"] else float("nan")
        r["rounds"] = max((h[5] for _, h in data_fr), default=0)
        r["resent"] = sum(1 for _, h in data_fr if h[5] > 1)
        r["airtime"] = sum(air_s(len(f[5]), f[4], self.samp_rate) for f in fr) / dt
        snr = np.array([f[2] for f in fr if f[2] == f[2]])
        cfo = np.array([f[3] for f in fr if f[3] == f[3]])
        r["snr"] = (float(snr.min()), float(np.median(snr)), float(snr.max())) if len(snr) else (float("nan"),) * 3
        r["cfo_hz"] = float(np.median(cfo)) if len(cfo) else float("nan")
        r["snr_points"] = [(f[0] - t0, f[2], h[5]) for f, h in data_fr]
        bpsc = BPSC[enc]
        r["ber_snr"] = ber_from_snr(r["snr"][1], bpsc) if r["snr"][1] == r["snr"][1] else float("nan")
        # exact BER of the image: after ARQ, and what it would have been with the first transmission only
        ref = None
        if self.reference and os.path.exists(os.path.expanduser(self.reference)):
            ref = open(os.path.expanduser(self.reference), "rb").read()
        if ref is not None and len(ref) == len(data):
            rb = np.frombuffer(ref, np.uint8)
            r["ber_after"] = int(np.unpackbits(np.frombuffer(data, np.uint8) ^ rb).sum()) / n_bits
            r["ber_after_how"] = "measured, compared bit by bit with %s" % os.path.basename(self.reference)
            first = {}
            for f, h in data_fr:
                if h[5] == 1:
                    first.setdefault(h[2], f[5][H_DATA.size:H_DATA.size + h[4]])
            if first and r["mode"] == "block ACK":
                c = max(len(v) for v in first.values())
                blob = b"".join(first.get(i, bytes(c)) for i in range(info["total"]))
                one = np.frombuffer(blob[32:32 + len(data)].ljust(len(data), b"\0"), np.uint8)
                r["ber_first"] = int(np.unpackbits(one ^ rb).sum()) / n_bits
                r["lost_first"] = info["total"] - len(first)
        else:
            r["ber_after"] = 0.0
            r["ber_after_how"] = "MD5 of the whole image matched (no reference file to compare bit by bit)"
        r.setdefault("ber_first", float("nan"))
        r.setdefault("lost_first", -1)
        r["bits_head"] = "".join(format(b, "08b") for b in data[:32])
        return r

    # ---------------------------------------------------------------- report
    def _text(self, r, info):
        f = lambda x, d=1: "n/a" if x != x else "%.*f" % (d, x)
        e = lambda x: "n/a" if x != x else ("0" if x == 0 else "< 1e-12" if x < 1e-12 else "%.2e" % x)
        lines = [
            "TRANSFER  COMPLETE, MD5 MATCH  (%s)" % r["mode"],
            "  image             %d bytes = %d bits, md5 %s" % (r["file_bytes"], 8 * r["file_bytes"], r["md5"]),
            "  time              %.3f s (first packet to last needed packet)" % r["seconds"],
            "RATES",
            "  PHY rate          %.2f Mbit/s  (%s at %.0f MS/s)" % (r["phy_rate"] / 1e6, NAMES[r["encoding"]], self.samp_rate / 1e6),
            "  goodput           %.3f Mbit/s  (image bits / time)" % (r["goodput"] / 1e6),
            "  received bits     %.3f Mbit/s  (all frames incl. headers and resends)" % (r["throughput"] / 1e6),
            "  efficiency        %.1f %% of the PHY rate, air busy %.0f %% of the time" % (100 * r["efficiency"], 100 * r["airtime"]),
            "BIT ERRORS",
            "  BER after ARQ     %s  (%s)" % (e(r["ber_after"]), r["ber_after_how"]),
            "  BER without ARQ   %s  (first transmission only, %s packets lost; measured)" % (
                e(r["ber_first"]), r["lost_first"] if r["lost_first"] >= 0 else "n/a"),
            "  channel BER       %s  (before the Viterbi decoder, estimated from the median equalizer SNR)" % e(r["ber_snr"]),
            "PACKETS",
            "  packets           %d, received frames %d of %d sent by the TX -> PER %s %%" % (
                r["packets"], r["frames_rx"], r["frames_tx"], f(100 * r["per"])),
            "  ARQ               %d rounds, %d packets sent again, %d duplicates" % (r["rounds"], r["resent"], info["dups"]),
            "CHANNEL",
            "  SNR               min %s / median %s / max %s dB (equalizer)" % (f(r["snr"][0]), f(r["snr"][1]), f(r["snr"][2])),
            "  frequency offset  %s Hz" % f(r["cfo_hz"], 0),
            "  carrier           %.1f MHz, %.0f MS/s" % (self.freq / 1e6, self.samp_rate / 1e6),
            "BIT STREAM (first 256 bits of the image)",
        ] + ["  " + r["bits_head"][i:i + 64] for i in range(0, 256, 64)]
        return "\n".join(lines)

    def _report(self, info, data):
        try:
            r = self._measure(info, data)
            text = self._text(r, info)
            run = os.path.dirname(info["path"])                    # same folder as the image, no sub-folders
            stamp = os.path.splitext(os.path.basename(info["path"]))[0].replace("received_", "")
            print("\n" + text + "\n", flush=True)
            with open(os.path.join(run, "report_%s.txt" % stamp), "w") as fh:
                fh.write(text + "\n")
            with open(os.path.join(run, "bitstream_%s.txt" % stamp), "w") as fh:
                bits = "".join(format(b, "08b") for b in data)
                fh.write("\n".join(bits[i:i + 64] for i in range(0, len(bits), 64)) + "\n")
            self._csv(os.path.join(run, "metrics.csv"), r, info)
            png = os.path.join(run, "report_%s.png" % stamp)
            self._figure(r, text, data, png, stamp)
            print("LINK METRICS: report -> %s" % png, flush=True)
            if self.open_report:
                subprocess.Popen(["xdg-open", png], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
        except Exception as ex:  # noqa: BLE001 - a report problem must not stop the radio
            print("LINK METRICS: could not make the report: %s: %s" % (type(ex).__name__, ex), flush=True)

    def _csv(self, path, r, info):
        head = ("time,mode,encoding,phy_rate_mbps,seconds,goodput_mbps,efficiency,ber_after_arq,ber_without_arq,"
                "ber_channel_snr,per,frames_rx,frames_tx,rounds,resent,snr_min,snr_median,snr_max,cfo_hz")
        row = [time.strftime("%Y-%m-%d %H:%M:%S"), r["mode"], NAMES[r["encoding"]], "%.3f" % (r["phy_rate"] / 1e6),
               "%.3f" % r["seconds"], "%.4f" % (r["goodput"] / 1e6), "%.4f" % r["efficiency"], "%.3g" % r["ber_after"],
               "%.3g" % r["ber_first"], "%.3g" % r["ber_snr"], "%.4f" % r["per"],
               r["frames_rx"], r["frames_tx"], r["rounds"], r["resent"]] + ["%.1f" % x for x in r["snr"]] + ["%.0f" % r["cfo_hz"]]
        new = not os.path.exists(path)
        with open(path, "a") as fh:
            if new:
                fh.write(head + "\n")
            fh.write(",".join(str(x) for x in row) + "\n")

    def _figure(self, r, text, data, png, title):
        from matplotlib.figure import Figure                  # no pyplot: safe next to the Qt GUI of GRC
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        import matplotlib.image as mpimg
        fig = Figure(figsize=(15, 9), dpi=100)
        FigureCanvasAgg(fig)
        gs = fig.add_gridspec(2, 3, height_ratios=[1, 1.15])
        fig.suptitle("%s   |   COMPLETE, MD5 MATCH   |   %.3f s   |   goodput %.2f Mbit/s   |   BER after ARQ %s" % (
            title, r["seconds"], r["goodput"] / 1e6, "0" if r["ber_after"] == 0 else "%.2e" % r["ber_after"]),
            fontsize=12, fontweight="bold")
        ax = fig.add_subplot(gs[0, 0])
        try:
            ax.imshow(mpimg.imread(io.BytesIO(data)))
        except Exception:  # noqa: BLE001 - not an image the viewer knows
            ax.text(0.5, 0.5, "(not a PNG image)", ha="center")
        ax.set_title("received image")
        ax.axis("off")
        ax = fig.add_subplot(gs[0, 1])
        pts = r["snr_points"]
        if pts:
            for rnd in sorted(set(p[2] for p in pts)):
                xs = [1000 * p[0] for p in pts if p[2] == rnd]
                ys = [p[1] for p in pts if p[2] == rnd]
                ax.scatter(xs, ys, s=14, label="round %d" % rnd if rnd else "packets")
            ax.legend(fontsize=8)
        ax.set_xlabel("time since first packet (ms)")
        ax.set_ylabel("SNR (dB)")
        ax.set_title("SNR of every packet")
        ax.grid(alpha=0.3)
        ax = fig.add_subplot(gs[0, 2])
        rounds = sorted(set(p[2] for p in pts)) if pts else []
        got = [sum(1 for p in pts if p[2] == k) for k in rounds]
        ax.bar([str(k) for k in rounds], got, color="tab:green")
        for i, g in enumerate(got):
            ax.text(i, g, str(g), ha="center", va="bottom")
        ax.set_xlabel("ARQ round (1 = first transmission)")
        ax.set_ylabel("packets received")
        ax.set_title("packets received per round (%d packets, PER %.1f %%)" % (r["packets"], 100 * r["per"]))
        ax.grid(alpha=0.3, axis="y")
        ax = fig.add_subplot(gs[1, :])
        ax.axis("off")
        ax.text(0.0, 1.0, text, family="monospace", fontsize=9.5, va="top")
        fig.savefig(png)
'''

BURST_TIMER = r'''"""Gives every frame a transmit time a little in the future, so the USRP has the whole frame before it
starts sending (no underflow "U" inside a frame). Frames never overlap. Needs Sync = PC Clock in the USRP Sink."""
import time

import numpy as np
import pmt
from gnuradio import gr


class blk(gr.sync_block):
    """Burst Timer: adds a tx_time tag to every frame"""

    def __init__(self, delay=0.03, samp_rate=10e6):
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


def epy(name, code, params, ports_in, ports_out, coord, label, doc, live=None, stream=False, callbacks=None):
    """embedded Python block; live = {parameter: GRC expression} follows GUI variables while running"""
    live = live or {}
    kind = "complex" if stream else "message"
    cache = repr((label, "blk", [(k, repr(v)) for k, v in params.items()], [(p, kind, 1) for p in ports_in],
                  [(p, kind, 1) for p in ports_out], doc, sorted(callbacks if callbacks is not None else live)))
    q = {"_source_code": code, "_io_cache": cache, "affinity": "", "alias": "", "comment": "",
         "maxoutbuf": "0", "minoutbuf": "100000" if stream else "0"}
    q.update({k: repr(v) for k, v in params.items()})
    q.update(live)
    return {"name": name, "id": "epy_block", "parameters": q,
            "states": {"bus_sink": False, "bus_source": False, "bus_structure": None, "coordinate": coord,
                       "rotation": 0, "state": "enabled"}}


def var(name, block_id, coord, **params):
    return {"name": name, "id": block_id, "parameters": dict(comment="", **params),
            "states": {"bus_sink": False, "bus_source": False, "bus_structure": None, "coordinate": coord,
                       "rotation": 0, "state": "enabled"}}


def macs(s):
    return "[" + ", ".join("0x" + x for x in s.split(":")) + "]"


def build(side):
    tx = side == "tx"
    me, peer = (TX_MAC, RX_MAC) if tx else (RX_MAC, TX_MAC)
    addr = TX_ADDR if tx else RX_ADDR
    d = yaml.safe_load(open(os.path.join(G5, "wifi_tx_image.grc")))      # proven TX chain (read only)
    rx = yaml.safe_load(open(os.path.join(G5, "wifi_rx.grc")))           # proven USRP Source settings
    drop = {"image_source", "blocks_message_strobe_0_0", "network_socket_pdu_0", "blocks_vector_source_x_0", "burst_timer"}
    if not tx:
        drop |= {"pdu_length", "interval"}
    d["blocks"] = [b for b in d["blocks"] if b["name"] not in drop]
    d["connections"] = [c for c in d["connections"] if c[0] not in drop and c[2] not in drop
                        and c != ["foo_packet_pad2_0", "0", "uhd_usrp_sink_0", "0"]]
    blocks = {b["name"]: b for b in d["blocks"]}
    d["options"]["parameters"].update(id="arq_" + side, title="ARQ %s (ACK/NACK image link)" % ("TX" if tx else "RX"))
    blocks["uhd_usrp_sink_0"]["parameters"]["dev_addr"] = "addr=" + addr
    blocks["ieee802_11_mac_0"]["parameters"].update(src_mac=macs(me), dst_mac=macs(peer))
    blocks["lo_offset"]["parameters"]["value"] = "11e6"          # TX carrier leak outside the channel
    blocks["encoding"]["parameters"]["value"] = "2" if tx else "0"   # data QPSK 1/2; ACKs at the basic rate
    src = next(b for b in rx["blocks"] if b["name"] == "uhd_usrp_source_0")
    src["parameters"].update(dev_addr="addr=" + addr, gain0="rx_gain",
                             center_freq0="uhd.tune_request(freq, rf_freq = freq - rx_lo_offset, "
                                          "rf_freq_policy=uhd.tune_request.POLICY_MANUAL)")
    src["states"]["coordinate"] = [16, 500]
    d["blocks"].append(src)
    d["blocks"].append(var("rx_gain", "variable_qtgui_range", [1072, 100], gui_hint="", label="rx_gain", min_len="200",
                           orient="QtCore.Qt.Horizontal", rangeType="float", start="0", step="0.01", stop="1",
                           value="0.8", widget="counter_slider"))
    d["blocks"].append(var("rx_lo_offset", "variable", [1072, 180], value="0"))
    d["blocks"].append(epy("burst_timer", BURST_TIMER, dict(delay=0.03, samp_rate=10e6), ["0"], ["0"], [500, 580],
                           "Burst Timer", "Burst Timer: adds a tx_time tag to every frame",
                           live=dict(delay="0.06 if arq_mode == 0 else 0.015" if tx else "0.02", samp_rate="samp_rate"),
                           stream=True))
    d["connections"] += [["foo_packet_pad2_0", "0", "burst_timer", "0"], ["burst_timer", "0", "uhd_usrp_sink_0", "0"],
                         ["uhd_usrp_source_0", "0", "wifi_phy_hier_0", "0"]]
    if tx:
        blocks["pdu_length"]["parameters"].update(value="1433", label="pdu_length (bytes per packet)")
        blocks["interval"]["parameters"].update(value="6", label="interval (ms between packets)")
        d["blocks"].append(var("arq_mode", "variable_qtgui_chooser", [184, 100], gui_hint="", label="ARQ mode",
                               label0="", label1="", label2="", label3="", label4="",
                               labels='["Block ACK", "Link check"]', num_opts="0", option0="0",
                               option1="1", option2="2", option3="3", option4="4", options="[0, 2]",
                               orient="Qt.QHBoxLayout", type="int", value="0", widget="radio_buttons"))
        d["blocks"].append(var("send_image", "variable_qtgui_push_button", [312, 100], gui_hint="",
                               label="Send image", pressed="1", released="0", type="int", value="0"))
        params = dict(path="~/grc_arq/input.png", mode=0, chunk=1433, interval_ms=6, fb_timeout_ms=250,
                      ack_timeout_ms=150, retry_limit=7, start_delay=1.0, send=0, encoding=2, samp_rate=10e6,
                      peer=peer, log="~/grc_arq/results_tx.csv")
        live = dict(mode="arq_mode", chunk="pdu_length", interval_ms="interval", send="send_image",
                    encoding="encoding", samp_rate="samp_rate")
        d["blocks"].append(epy("arq", SENDER, params, ["rx"], ["tx"], [16, 820], "ARQ Sender",
                               "ARQ Sender: sends the file once and repeats only what the receiver did not ACK",
                               live=live))
    else:
        out = os.path.join(HERE, "received")                        # all images and reports here, no sub-folders
        params = dict(outdir=out, open_image=True, peer=peer, log=os.path.join(out, "results_rx.csv"))
        d["blocks"].append(epy("arq", RECEIVER, params, ["rx"], ["tx", "done"], [16, 820], "ARQ Receiver",
                               "ARQ Receiver: ACK/NACK for every packet, rebuilds the file, checks its MD5, saves and opens it",
                               callbacks=[]))
        mp = dict(reference=os.path.join(HERE, "input.png"), samp_rate=10e6, freq=5.18e9, peer=peer, open_report=True)
        d["blocks"].append(epy("metrics", METRICS, mp, ["frames", "done"], [], [300, 820], "Link Metrics",
                               "Link Metrics: BER, bit stream, rates, SNR, PER, CFO after every image; opens a report window",
                               live=dict(samp_rate="samp_rate", freq="freq")))
        d["connections"] += [["wifi_phy_hier_0", "mac_out", "metrics", "frames"],
                             ["arq", "done", "metrics", "done"]]
    d["connections"] += [["wifi_phy_hier_0", "mac_out", "arq", "rx"], ["arq", "tx", "ieee802_11_mac_0", "app in"]]
    with open(os.path.join(HERE, "arq_%s.grc" % side), "w") as f:
        yaml.safe_dump(d, f, default_flow_style=None, sort_keys=False, width=10 ** 6)


def main():
    for side in ("tx", "rx"):
        build(side)
    for fn in ("wifi_phy_hier.grc", "input.png"):
        with open(os.path.join(G5, fn), "rb") as a, open(os.path.join(HERE, fn), "wb") as b:
            b.write(a.read())
    with zipfile.ZipFile(os.path.join(HERE, "grc_arq_tx.zip"), "w", zipfile.ZIP_DEFLATED) as z:
        for fn in ("arq_tx.grc", "wifi_phy_hier.grc", "input.png"):
            z.write(os.path.join(HERE, fn), "grc_arq/" + fn)
    print("built: arq_tx.grc, arq_rx.grc, grc_arq_tx.zip")


if __name__ == "__main__":
    main()
