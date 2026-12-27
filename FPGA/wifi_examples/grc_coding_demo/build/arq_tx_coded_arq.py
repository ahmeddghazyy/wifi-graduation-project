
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
