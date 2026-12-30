"""Adaptive link: the transmission follows the signal by itself. New program; link_turbo.py and the others stay as they are.

    python3 link_adaptive.py rx [--aes]          python3 link_adaptive.py tx [--aes]

1. BLOCK ACK EVERY 64 PACKETS.  A block = 64 packets on the air (K data + P parity), then the receiver answers with one
   short packet: a 64-bit bitmap as in the 802.11n compressed Block ACK, how many packets are still needed, and what it
   measured (SNR, level).
2. MCS (modulation + convolutional code rate) is chosen again for every block: BPSK 1/2 ... 64-QAM 5/6 (class Rate).
   --mode auto = MCS0..7;  --mode 16qam = only 16-QAM with FEC, code rate 1/2 or 3/4 (MCS3, MCS4);  --mode 5 = always MCS5
3. GAIN: both receivers bring the received level to about -13 dBFS (class Agc). When the receiver gain is at its end, the
   transmitters change their power.
4. FEC: the convolutional code comes with the MCS. The Reed-Solomon parity per block follows the measured packet loss
   (class Parity): any K of the packets of a block give the block back.
5. LINK LOST: no answer -> ask again, full power, lowest MCS, and both receivers search with full gain.
6. CHANNEL: `noise` and `freq` commands on both boards; the laptop chooses the quietest channel before the transmission.

Speed (30 Dec 2026, second version; the first one needed 290 ms per block of 64):
  SNR in C instead of numpy (half of the receiver's time went there); shorter pieces, but one long piece when the decoder is behind;
  the answer starts 2.5 ms after the last packet; no small rest blocks; the transmitter does not receive while it makes packets;
  prepared files stay in RAM (CACHE). The receiver keeps all samples of a transmission (Tape) for measure_adaptive.py.

Commands (one per line in /dev/shm/standalone/cmd_tx and cmd_rx):
  tx:  probe | load <slot> <file> | send <slot>[,<slot>...] | scan <ms> <Hz>,<Hz>... | freq <Hz> | mode <mode> | quit
  rx:  scan <ms> <Hz>,<Hz>... | freq <Hz> | quit
"""
import argparse
import hashlib
import json
import math
import os
import pickle
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

import fastops
import link
import link_fast as L
import link_turbo as T
import link_turbo_quick as Q
import measure as M
from link import WORK, log

BLOCK = 64                                # packets per Block ACK
DATA, HELLO, POLL, ACK = b"BD", b"BH", b"BP", b"BA"
H_DATA = struct.Struct(">2sB3sHBBBII")    # type, slot, hash, block, number in block, K, packets of the first round, offset of the block in the blob, bytes in blob
H_CALL = struct.Struct(">2sHB")           # HELLO / POLL: type, job, files in this job
H_ACK = struct.Struct(">2sHBHB8sBbbbBbB")  # type, job, slot, block, need, bitmap, flags, SNR median, SNR low, level dBFS, rx gain dB, tx step dB, files done
DONE, BAD, LOST, TUNED, NOBLOCK = 1, 2, 4, 8, 16   # flags: file complete | MD5 wrong, send it again | nothing readable | gain was changed after this train | hello / poll without a block
NDBPS = (26, 52, 78, 104, 156, 208, 234, 260)
NAMES = ("BPSK 1/2", "QPSK 1/2", "QPSK 3/4", "16-QAM 1/2", "16-QAM 3/4", "64-QAM 2/3", "64-QAM 3/4", "64-QAM 5/6")
MODES = {"auto": tuple(range(8)), "16qam": (3, 4)}
CACHE, CACHE_LIMIT = Path("/dev/shm/standalone_cache"), 80 << 20      # prepared files in RAM
SETS = 24                                 # places in the radio program for packets made during the transmission


def allowed_mcs(mode):
    return MODES[mode] if mode in MODES else (int(mode),)


def dbfs(level):
    """seg level (mean |I| on the 16-bit scale) -> power in dB below the full scale of the 8-bit samples."""
    return 20 * math.log10(max(level, 1e-3) * 1.77 / 256 / 127)


# ---------- decisions ----------
class Agc:
    """Receiver gain. Measured on the boards on 30 Dec 2026: -12.8 dBFS good (PER 1 %), -3.6 dBFS clipped (MCS5: PER 99 %)."""
    TARGET, WINDOW, CLIPPED = -13.0, 3.0, 0.002

    def __init__(self, gain, low, high, tx_gain, tx_low, tx_high):
        self.gain, self.low, self.high, self.tx, self.tx_low, self.tx_high = gain, low, high, tx_gain, tx_low, tx_high

    def update(self, level, clip=0.0):
        """level in dBFS, clip: share of samples at full scale -> (new gain or None, step in dB that the transmitter should make)"""
        err = self.TARGET - level
        if clip > self.CLIPPED:
            err = min(err, 0) - 3                                # the true level is higher than the measured one
        elif abs(err) <= self.WINDOW:
            # in the window: with this path the full transmit power is only needed when the gain is near its end
            return None, 0
        want = self.gain + err
        new = min(self.high, max(self.low, want))
        step = int(round(want - new)) if abs(want - new) >= 1 else 0
        if abs(new - self.gain) < 0.5:
            return None, step
        self.gain = new
        return new, step

    def power(self, step):
        """Transmit power step from the other side -> new gain or None"""
        new = min(self.tx_high, max(self.tx_low, self.tx + step))
        if abs(new - self.tx) < 0.5:
            return None
        self.tx = new
        return new


class Rate:
    """MCS choice from two things: the SNR says which MCS are possible (table NEED), and the share of packets that really arrived
    says which of them carries the most (as Minstrel does in Linux WiFi drivers). So the table does not have to be exact, and with
    interference, where a slower MCS loses just as much, it goes back to the fast one."""
    NEED = (5.0, 9.0, 12.0, 16.0, 20.0, 25.0, 27.5, 30.0)          # dB, SNR of the training symbols. Start values: see README
    UP, FORGET, NEW = 1.5, 0.03, 3.0                              # dB to spare for a faster MCS; how fast old losses are forgotten; dB more SNR = try again
    TURN, MAKE = 0.080, 0.0035                                    # s: Block ACK turnaround; FPGA time per packet that is not prepared

    def __init__(self, mode, pay):
        self.pay, self.snr, self.now, self.ok = pay, None, None, {}      # ok: MCS -> [share that arrived, SNR then]
        self.set_mode(mode)

    def set_mode(self, mode):
        self.allowed = allowed_mcs(mode)
        if self.now not in self.allowed:
            self.now = None

    def heard(self, snr, fine=False):
        """fine: the packets of this train arrived, so a lower SNR is no emergency; without them it counts at once."""
        old = self.snr
        self.snr = snr if old is None else 0.7 * snr + 0.3 * old if snr > old else 0.5 * (snr + old) if fine else snr

    def result(self, mcs, sent, got):
        """The outcome of `sent` packets at this MCS."""
        s = got / float(sent)
        for m, x in self.ok.items():
            x[0] += self.FORGET * (1 - x[0]) if m != mcs else 0
        old = self.ok.get(mcs)
        self.ok[mcs] = [s if old is None else 0.5 * (old[0] + s), -99 if self.snr is None else self.snr]

    def share(self, m):
        x = self.ok.get(m)
        return 1.0 if x is None or self.snr is not None and self.snr > x[1] + self.NEW else x[0]

    def lost(self):
        """No answer at all: lowest MCS until the next answer brings a new SNR."""
        self.now, self.snr = self.allowed[0], None

    def best(self, ready=None):
        """The MCS with the most bytes per second. ready: MCS of a block whose IQ is prepared already; any other takes FPGA time first."""
        if self.snr is None:
            return self.now if self.now is not None else self.allowed[0]
        can = [m for m in self.allowed if self.snr >= self.NEED[m] + (self.UP if self.now is not None and m > self.now else 0)] or [self.allowed[0]]
        return max(can, key=lambda m: (self.pay[m] * self.share(m) * (1.05 if m == self.now else 1) / (BLOCK * 1e-3 + self.TURN + (0 if m == ready or ready is None else BLOCK * self.MAKE)), m))

    def choose(self, ready=None):
        self.now = self.best(ready)
        return self.now


class Parity:
    """Parity packets per block of 64, from the measured loss."""

    def __init__(self, top=24, start=0.04):
        self.per, self.top = start, top

    def result(self, sent, got):
        self.per += 0.3 * (1 - got / float(sent) - self.per)

    def count(self):
        return int(min(self.top, max(4, math.ceil(BLOCK * 1.4 * self.per) + 2)))


# ---------- radio and FPGA ----------
class Radio(T.Radio):
    """adaptive_radio.c, compiled inside jammy when it is new or changed."""
    FOLDER, PRE, beat = "root/standalone", 2048, None               # beat: where in the ring the last burst that was read well began

    def __init__(self, a, addr):
        src = Path(link.JAMMY) / self.FOLDER / "adaptive_radio.c"
        exe = "adaptive_radio_" + hashlib.md5(src.read_bytes()).hexdigest()[:8]
        env = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root"}
        if not (src.parent / exe).exists():
            subprocess.run(["chroot", link.JAMMY, "/bin/bash", "-c", "cd /%s && gcc -O3 -std=gnu99 -mcpu=cortex-a9 -mfpu=neon -Wall -o %s.new "
                            "adaptive_radio.c -luhd -lpthread -lm && mv %s.new %s" % (self.FOLDER, exe, exe, exe)], env=env, check=True)
        opts = " ".join("--%s %s" % (k, v) for k, v in (("addr", addr), ("freq", a.freq), ("rate", a.rate), ("tx-gain", a.tx_gain), ("rx-gain", a.rx_gain),
                        ("quiet-ms", a.quiet_ms), ("lead", a.lead), ("scale", a.scale), ("period-ms", a.interval), ("work", WORK),
                        ) + ((("min-ms", 1), ("min-pairs", 1)) if a.side == "tx" else ()))
        self.p = subprocess.Popen(["chroot", link.JAMMY, "/bin/bash", "-c", "cd /%s && exec %s./%s %s" % (self.FOLDER, "taskset -c 0 " if a.side == "rx" and a.pin else "", exe, opts)],
                                  env=env, universal_newlines=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.info = self.answer()
        self.ring, self.ref, self.rate, self.interval, self.hz = None, M.reference().astype(np.complex64), a.rate, a.interval, a.freq

    def agc(self):
        """info: ready, Msps, rx gain, tx gain, noise, rx min, rx max, tx min, tx max"""
        g = [float(x) for x in self.info[2:]]
        return Agc(g[0], g[3], g[4], g[1], g[5], g[6])

    def gain(self, side, db):
        return float(self.call("gain", side, "%.2f" % db)[1])

    def freq(self, hz):
        self.hz = float(self.call("freq", "%.0f" % hz)[1])
        return self.hz

    def scan(self, ms, channels):
        out = []
        for w in self.call("scan", ms, ",".join("%.0f" % f for f in channels))[1:]:
            f, quiet, mean, busy = w.split(":")
            out.append(dict(mhz=float(f) / 1e6, quiet=float(quiet), mean=float(mean), busy=float(busy)))
        return out

    def receiving(self, on):
        self.call("rx", "on" if on else "off")

    def open_ring(self):
        if self.ring is None:
            self.ring = np.memmap(str(WORK / "ring.bin"), np.int8, mode="r").view(np.ndarray)
        return self.ring

    def sense(self, seg, bursts=2):
        """SNR of the first bursts of a piece (from their two training symbols) and the share of clipped samples. The first burst of a
        train is searched in a whole period, so foreign WiFi in front of it does no harm; from there on our rhythm says where they are."""
        ring, period, out = self.open_ring(), int(round(self.interval * 1e-3 * self.rate)), []
        at = max(0, seg[1] + self.PRE - 100)
        if at + 600 > seg[2]:
            return out, 0.0
        first = None
        if self.beat is not None and self.beat <= at < self.beat + 60 * period:
            begin = self.beat - (self.beat - at) // period * period
            if begin + 600 < seg[2]:
                first = fastops.ltf(ring, begin, self.rate, self.ref)
        if first and first[0] > 12:
            clip = fastops.clipped(ring, first[2])
        else:                                                     # a new train, or something is on top of this burst
            first, clip = fastops.sense(ring, at, min(period + 400, seg[2] - at), self.rate, self.ref)
        if first:
            out.append(first[0])
            if first[0] > 12:
                self.beat = int(first[2])
            for i in range(1, bursts):
                x = fastops.ltf(ring, first[2] + i * period, self.rate, self.ref) if first[2] + i * period + 600 < seg[2] else None
                if x:
                    out.append(x[0])
        return out, clip


class Tape:
    """All samples of the data trains of one job, for the report: copied out of the radio's ring while they are decoded (well under a
    millisecond per piece). WORK/tape.bin, 8-bit I,Q."""
    SAMPLES = 24 << 20                                            # 48 MB: about 5000 packets; what comes later has no SNR in the report

    def __init__(self, radio):
        self.radio, self.at = radio, 0
        with open(str(WORK / "tape.bin"), "wb") as f:             # the memory is taken now, not during a transmission
            for _ in range(self.SAMPLES >> 19):
                f.write(bytes(1 << 20))
        self.mem = np.memmap(str(WORK / "tape.bin"), np.int8, mode="r+").view(np.ndarray)

    def add(self, start, end):
        """-> False when there is no room"""
        n = end - start
        if self.at + n > self.SAMPLES:
            return False
        fastops.unroll(self.radio.open_ring(), start, n, self.mem[2 * self.at:])
        self.at += n
        return True


Fpga = Q.Fpga                             # link_turbo's decode, link_turbo_quick's fast make; both unchanged


def make_set(radio, fpga, payloads, mcs, folder, keep=None):
    """payloads -> IQ in the radio program's memory, under the name of the folder. keep: folder in the cache for the same files"""
    pause = len(payloads) >= 8                                   # receiving takes most of a core: 5.5 to 7 ms per packet with it, 2.5 without
    if pause:
        radio.receiving(False)
    try:
        fpga.make(payloads, mcs, folder)
    finally:
        if pause:
            radio.receiving(True)
    radio.call("load", folder)
    if keep:
        for f in folder.iterdir():
            os.link(str(f), str(keep / f.name))
    for f in folder.iterdir():
        f.unlink()


# ---------- Block ACK packet ----------
class Answer:
    def __init__(self, **k):
        self.__dict__.update(dict(job=0, slot=255, block=0xFFFF, need=0, have=frozenset(), flags=0, snr=-99, low=-99, level=-99, gain=0, step=0, done=0), **k)

    def pack(self):
        i8 = lambda v: int(max(-127, min(127, round(v))))
        return H_ACK.pack(ACK, self.job, self.slot, self.block, min(self.need, 255), link.bitmap([i for i in self.have if i < BLOCK], BLOCK), self.flags,
                          i8(self.snr), i8(self.low), i8(self.level), int(max(0, min(255, round(self.gain)))), i8(self.step), min(self.done, 255))

    @staticmethod
    def parse(p):
        if p[:2] != ACK or len(p) < H_ACK.size:
            return None
        _, job, slot, block, need, bits, flags, snr, low, level, gain, step, done = H_ACK.unpack_from(p)
        return Answer(job=job, slot=slot, block=block, need=need, have=frozenset(i for i in range(BLOCK) if bits[i // 8] >> (i % 8) & 1),
                      flags=flags, snr=snr, low=low, level=level, gain=gain, step=step, done=done)


# ---------- transmitter ----------
class LinkLost(Exception):
    pass


class Block:
    """K data packets from byte `off` of the file on + parity. where: number -> (folder in the radio program, place in it)."""

    def __init__(self, item, no, off, k, par, mcs, pay):
        self.item, self.no, self.off, self.k, self.par, self.mcs, self.pay = item, no, off, k, par, mcs, pay
        self.where, self.next, self.tries = {}, k + par, 0       # next: first parity number that was not sent yet

    @property
    def end(self):
        return self.off + self.k * self.pay

    def payloads(self, numbers):
        first = min(255, self.k + self.par)
        d = np.frombuffer(self.item.blob[self.off:self.end].ljust(self.k * self.pay, b"\0"), np.uint8).reshape(self.k, self.pay)
        par = [n - self.k for n in numbers if n >= self.k]
        p = dict(zip(par, fastops.matmul(fastops.COEF[par, :self.k], d))) if par else {}
        return [H_DATA.pack(DATA, self.item.slot, self.item.hash, self.no, n, self.k, first, self.off, len(self.item.blob)) + (d[n] if n < self.k else p[n - self.k]).tobytes() for n in numbers]


class Item:
    """One file: encrypted once, cut into blocks for the MCS that the signal allows now, IQ made in advance (as far as PREPARE allows)."""
    PREPARE, TOTAL, RESERVE = 5000, 9000, 4      # packets with IQ in advance per file and together (16 kB of RAM each); extra parity packets per block

    def __init__(self, tx, slot, path, aes):
        t0 = time.time()
        self.mcs, self.slot, self.name, self.next_no, par = tx.rate.best(), slot, Path(path).name, 0, max(6, tx.parity.count())
        room = min(self.PREPARE, self.TOTAL - sum(x.times["packets"] for s, x in tx.items.items() if s != slot))
        # everything the packets depend on: file, slot, MCS, parity, room, encryption, this program
        md5 = hashlib.md5(Path(path).read_bytes()).hexdigest()
        entry = CACHE / tx.version / ("%s.%d.%d.%d.%d.%d%s" % (md5, slot, self.mcs, par, room, bool(aes), Path(path).suffix.lower()))
        cached = (entry / "item").exists()
        if cached:
            blob, enc, self.bytes = pickle.loads((entry / "item").read_bytes())
        else:
            blob, data = link.pack_file(path)
            enc, self.bytes = None, len(data)
            if aes:
                blob, enc = aes.seal(blob)
        self.blob, self.hash, t1 = blob, hashlib.md5(blob).digest()[:3], time.time()
        self.blocks = self.cut(0, len(blob), self.mcs, tx.pay[self.mcs], par)
        self.first_free = self.next_no
        pk, count, folder = [], 0, WORK / ("set%d" % slot)
        for b in self.blocks:
            numbers = list(range(min(b.next + self.RESERVE, 255)))
            if count + len(numbers) > room:
                break
            b.where = {n: (folder, count + n) for n in numbers}
            count += len(numbers)
            if not cached:
                pk += b.payloads(numbers)
        t2 = time.time()
        if cached and count:                                     # the radio program knows a set by its folder: put the files back there
            folder.mkdir(parents=True, exist_ok=True)
            for f in entry.iterdir():
                if f.name != "item":
                    os.link(str(f), str(folder / f.name))
            n = int(tx.radio.call("load", folder)[1])
            for f in folder.iterdir():
                f.unlink()
            if n != count:
                shutil.rmtree(str(entry), ignore_errors=True)
                raise ValueError("%d prepared packets in RAM instead of %d" % (n, count))
        elif count:
            shutil.rmtree(str(entry), ignore_errors=True)
            entry.mkdir(parents=True)
            make_set(tx.radio, tx.fpga, pk, self.mcs, folder, entry)
        if not cached and count:
            (entry / "item").write_bytes(pickle.dumps((blob, enc, self.bytes), 2))      # last: an entry without it is not complete
            self.tidy(entry)
        self.times = dict(slot=slot, name=self.name, bytes=self.bytes, encrypt=enc, parity=t2 - t1, iq=time.time() - t2, total=time.time() - t0,
                          packets=count, blocks=len(self.blocks), mcs=self.mcs, cached=cached)

    @staticmethod
    def tidy(entry):
        """Oldest entries go when the cache is too large, and everything another version of this program left."""
        for d in CACHE.iterdir():
            if d != entry.parent:
                shutil.rmtree(str(d), ignore_errors=True)
        size = lambda e: sum(f.stat().st_size for f in e.iterdir())
        old = sorted((e for e in entry.parent.iterdir() if e != entry), key=lambda e: e.stat().st_mtime)
        total = size(entry) + sum(map(size, old))
        while old and total > CACHE_LIMIT:
            total -= size(old[0])
            shutil.rmtree(str(old.pop(0)), ignore_errors=True)

    def cut(self, off, end, mcs, pay, par):
        """Blocks of equal size. A few parity packets fewer are fine when that saves a whole block (= one Block ACK, about 0.08 s)."""
        out, end = [], min(end, len(self.blob))
        n = -(-(end - off) // pay)
        low = par if par > 8 else max(4, par - 2)
        count = -(-n // (BLOCK - low))
        for i in range(count):
            k = n // count + (i < n % count)
            p = min(BLOCK - k, par, max(3, int(math.ceil(k * par / float(BLOCK - par)))))
            out.append(Block(self, self.next_no, off, k, p, mcs, pay))
            self.next_no += 1
            off += k * pay
        return out


class Transmitter:
    def __init__(self, a, radio, fpga, aes=None):
        self.a, self.radio, self.fpga, self.aes, self.agc = a, radio, fpga, aes, radio.agc()
        self.pay = [fpga.max_payload(m) - H_DATA.size for m in range(8)]
        self.mode(a.mode)
        self.items, self.job, self.sets, self.last = {}, int.from_bytes(os.urandom(2), "big"), 0, None
        here = Path(__file__).resolve().parent                    # prepared packets of another program version are not used
        self.version = hashlib.md5(b"".join((here / f).read_bytes() for f in ("link_adaptive.py", "link_turbo_quick.py", "link_fast.py", "link.py")) + repr(self.pay).encode()).hexdigest()[:12]

    def mode(self, mode):
        self.rate, self.parity = Rate(mode, self.pay), Parity(32 if mode == "16qam" else 24)

    # ----- one exchange -----
    def exchange(self, what, seconds=None, block=None):
        """Send, wait for a Block ACK of this job -> Answer or None. block: the data just sent. The receiver answers a data train only
        about that block or with LOST, so an answer about another block is an old one that came late: not for us."""
        n = sum(len(v) for _, v in what)
        sent, air, _ = self.radio.send(self.a.interval, max(1, -(-self.a.min_bursts // n)), what)
        self.sent, self.air = self.sent + sent, self.air + air
        end, ans = time.time() + (seconds or self.a.fb_timeout + 2.5 * air), None
        while ans is None and time.time() < end:
            seg = self.radio.listen(end - time.time(), 1.5)
            if seg is None:
                break
            payloads = self.fpga.decode(seg)[0]
            ans = next((x for x in map(Answer.parse, payloads) if x and x.job == self.job and
                        (block is None or x.flags & LOST or (x.slot, x.block) == (block.item.slot, block.no))), None)
            if ans:
                self.own_gain(dbfs(seg[3]), self.radio.sense(seg, 1)[1])
        if ans is None:
            return None
        if self.last and self.last.flags & TUNED:                 # measured with another gain: does not count any more
            self.rate.snr = None
        self.last = ans
        heard = not ans.flags & LOST
        fine = heard and block is not None and block.tries == 1 and len(ans.have) >= 0.9 * n
        least = max(0, Rate.NEED[block.mcs] - 5) if fine else 0 if heard and block is None else -98
        if ans.snr >= least:                                      # what arrived cannot have had less: that would be a wrong reading
            self.rate.heard(ans.snr, fine)
        self.loss = self.agc.tx - (ans.level - ans.gain)          # path loss + a constant of the two USRPs
        self.stronger = False
        if ans.step:                                             # the other receiver's gain is at its end
            g = self.agc.power(ans.step)
            if g is not None:
                self.stronger = True
                self.radio.gain("tx", g)
                log("  transmit gain %.1f dB (the receiver asked for %+d dB)" % (g, ans.step))
        return ans

    def own_gain(self, level, clip):
        g = self.agc.update(level, clip)[0]
        if g is not None:
            self.radio.gain("rx", g)
            log("  own receiver gain %.1f dB (Block ACK came with %.1f dBFS)" % (g, level))

    def call_set(self, kind, files):
        folder = WORK / ("call" + kind.decode())
        make_set(self.radio, self.fpga, [H_CALL.pack(kind, self.job, files)], 0, folder)
        return [(folder, [0])]

    def recover(self, poll, since):
        """No answer. Ask again: first as we are, then with full power and full / last gain in turn."""
        k, gains = 0, None
        while time.time() - since < self.a.patience:
            if k == 3:
                gains = [self.agc.high, self.agc.gain, self.agc.low]
                self.rate.lost()
                log("  LINK LOST: full transmit power, MCS%d, searching with the receiver gain" % self.rate.now)
            if k >= 3:
                self.agc.gain = gains[k % 3]
                self.radio.gain("rx", self.agc.gain)
                if k % 6 == 3:                                    # full power first; then little, in case the two are too close together
                    self.agc.tx = self.agc.tx_high if k % 12 == 3 else max(self.agc.tx_low, self.agc.tx_high - 20)
                    self.radio.gain("tx", self.agc.tx)
            ans = self.exchange(poll, 0.25)
            if ans:
                if k >= 3:
                    log("  link is back after %.2f s: SNR %d dB, level %d dBFS" % (time.time() - since, ans.snr, ans.level))
                return ans
            k += 1
        raise LinkLost("no answer from the receiver for %.0f s" % (time.time() - since))

    # ----- commands -----
    def start(self, files):
        """New job: both receivers get their gain right, and the SNR is known, before the first data packet."""
        self.job, self.sent, self.air, self.loss = (self.job + 1) % 65536, 0, 0.0, None
        hello = self.call_set(HELLO, files)
        t = time.time()
        for _ in range(8):
            ans = self.exchange(hello, 0.25) or self.recover(hello, t)
            if not ans.flags & TUNED and not self.stronger and self.rate.snr is not None:
                break
        return ans

    def probe(self):
        t, ans = time.time(), self.start(0)
        self.rate.now = None
        r = dict(snr=ans.snr, low=ans.low, level=ans.level, rx_gain=ans.gain, tx_gain=self.agc.tx, loss=round(self.loss, 1), mcs=self.rate.best(), seconds=time.time() - t)
        log("PROBE " + json.dumps(r))

    def make(self, b, numbers):
        numbers = [n for n in numbers if n not in b.where]
        if not numbers:
            return 0.0
        t, folder = time.time(), WORK / ("live%d" % self.sets)
        self.sets = (self.sets + 1) % SETS
        make_set(self.radio, self.fpga, b.payloads(numbers), b.mcs, folder)
        b.where.update({n: (folder, i) for i, n in enumerate(numbers)})
        return time.time() - t

    def recut(self, queue, b, off, end, mcs):
        """What is missing of b (and the blocks behind it that are still for another MCS) in packets of this MCS."""
        count = 0
        while queue and end >= b.end and count < 3 and queue[0].item is b.item and queue[0].off == b.end and queue[0].mcs != mcs:
            b = queue.popleft()
            end, count = b.end, count + 1
        for x in reversed(b.item.cut(off, end, mcs, self.pay[mcs], self.parity.count())):
            queue.appendleft(x)

    def send(self, slots):
        t0, trace = time.time(), []
        items = [self.items[s] for s in slots]
        queue, open_files, again = deque(), {x.slot: x for x in items}, {}
        for x in items:
            x.next_no = x.first_free
            for b in x.blocks:
                b.where = {n: w for n, w in b.where.items() if not w[0].name.startswith("live")}      # those places were used again
                b.tries, b.next = 0, b.k + b.par
                queue.append(b)
        ans = self.start(len(items))
        hello = time.time() - t0
        while queue:
            b = queue.popleft()
            m = self.rate.choose(b.mcs if b.where else None)
            if m != b.mcs:
                self.recut(queue, b, b.off, b.end, m)
                continue
            numbers, need = list(range(b.k + b.par)), b.k
            while True:                                           # until this block is complete or cut again
                t1 = time.time()
                made = self.make(b, numbers)
                sets = {}
                for n in numbers:
                    sets.setdefault(b.where[n][0], []).append(b.where[n][1])
                b.tries += 1
                gain, t2 = self.agc.tx, time.time()
                ans = self.exchange(list(sets.items()), block=b)
                if ans is None:
                    ans = self.recover(self.call_set(POLL, len(items)), t2)
                mine = ans.slot == b.item.slot and ans.block == b.no and not ans.flags & LOST
                have = ans.have if mine else frozenset()
                before, need = need, ans.need if mine else need
                got = max(0, min(len(numbers), len(have) if b.tries == 1 else before - need))      # later rounds: only what was still needed counts
                trace.append(dict(t=round(t2 - t0, 4), slot=b.item.slot, block=b.no, mcs=b.mcs, k=b.k, sent=len(numbers), got=got, need=need, round=b.tries, snr=ans.snr, low=ans.low,
                                  level=ans.level, rx_gain=ans.gain, tx_gain=round(gain, 1), made=round(made, 4), took=round(time.time() - t1, 4), loss=round(self.loss, 1)))
                log("  %s block %d: MCS%d %s, %d packets (%d data), %d arrived%s, SNR %d dB, level %d dBFS, gains tx %.0f rx %d%s" % (b.item.name, b.no, b.mcs, NAMES[b.mcs],
                    len(numbers), sum(n < b.k for n in numbers), got, "" if not need else ", needs %d" % need, ans.snr, ans.level, gain, ans.gain,
                    "" if made < .001 else ", made in %.0f ms" % (made * 1e3)))
                if not ans.flags & TUNED:                         # a wrong gain says nothing about the MCS
                    # after the first round "got" counts only what the block still needed: only a full round is judged
                    if b.tries == 1 or not mine:
                        self.rate.result(b.mcs, len(numbers), got)
                        self.parity.result(len(numbers), got)
                if mine and ans.flags & (DONE | BAD):
                    if ans.flags & DONE:
                        open_files.pop(ans.slot, None)
                    while queue and queue[0].item is b.item:      # complete, or everything again (below)
                        queue.popleft()
                    break
                if mine and not ans.need:
                    break
                per = 1 - got / float(len(numbers))
                m = self.rate.choose(b.mcs)
                if (per > 0.5 and m < b.mcs and not ans.flags & TUNED) or b.tries >= 8 and b.mcs > self.rate.allowed[0]:
                    m = min(m, max(x for x in self.rate.allowed if x < b.mcs))
                    self.rate.now = m
                    miss = [i for i in range(b.k) if i not in have]
                    if miss:
                        self.recut(queue, b, b.off + miss[0] * b.pay, b.off + (miss[-1] + 1) * b.pay, m)
                        break
                if b.tries >= 60:
                    raise LinkLost("block %d of %s does not arrive" % (b.no, b.item.name))
                if not mine or not have:
                    numbers = list(range(b.k + b.par))            # nothing arrived: the same again
                    continue
                want = int(min(BLOCK, max(3, math.ceil((need + 1) / max(0.2, 1 - self.parity.per)))))
                numbers = list(range(b.next, min(b.next + want, 255)))        # other parity packets: every one of them helps
                b.next += len(numbers)
                if len(numbers) < want:                           # all 255 used
                    numbers += [i for i in range(b.k) if i not in have][:want - len(numbers)]
                if not numbers:
                    numbers = list(range(b.k + b.par))
            if not (queue and queue[0].item is b.item) and b.item.slot in open_files:      # everything acknowledged, but the file is not right
                again[b.item.slot] = again.get(b.item.slot, 0) + 1
                if again[b.item.slot] > 3:
                    raise LinkLost("%s arrives with a wrong MD5" % b.item.name)
                log("  %s: MD5 not confirmed, sending the file again" % b.item.name)
                queue.extendleft(reversed(b.item.cut(0, len(b.item.blob), self.rate.best(), self.pay[self.rate.best()], self.parity.count())))
        dt, size = time.time() - t0, sum(x.bytes for x in items)
        use = {}
        for x in trace:
            use["MCS%d" % x["mcs"]] = use.get("MCS%d" % x["mcs"], 0) + 1
        log("DONE %d file(s), %d bytes in %.3f s, %d Block ACKs, %d packets: %.2f Mbit/s, blocks per MCS %s" % (len(items), size, dt, len(trace), self.sent, size * 8 / dt / 1e6, use))
        log("TIMES " + json.dumps(dict(total=dt, air=self.air, rounds=len(trace), packets=self.sent, files=len(items), bytes=size, hello=hello, use=use, trace=trace, loss=self.loss)))

    def command(self, line):
        w = line.split(None, 2)
        try:
            if not w:
                return True
            if w[0] == "quit":
                return False
            if w[0] == "probe":
                self.probe()
            elif w[0] == "load" and len(w) == 3:
                self.items[int(w[1])] = x = Item(self, int(w[1]), w[2].strip(), self.aes)
                log("LOADED " + json.dumps(x.times))
            elif w[0] == "send" and len(w) == 2:
                self.send([int(s) for s in w[1].split(",")])
            elif w[0] == "mode" and len(w) == 2:
                self.mode(w[1])
                log("MODE " + w[1])
            elif not tune(w, self.radio, self.fpga):
                raise ValueError("unknown command")
        except (OSError, ValueError, KeyError, LinkLost) as e:
            log("FAILED %s: %s" % (line, e if isinstance(e, LinkLost) else repr(e)))
        return True


def tune(w, radio, fpga):
    """scan <ms> <Hz>,<Hz>... | freq <Hz>, the same on both boards"""
    if w[0] == "scan":
        log("SCAN " + json.dumps(radio.scan(float(w[1]), [float(f) for f in w[2].split(",")])))
    elif w[0] == "freq":
        hz = radio.freq(float(w[1]))
        fpga.fc, fpga.mode = int(round(hz / 1e6 * 20e6 / radio.rate)), None      # the FPGA receiver corrects the clock with it
        log("FREQ " + json.dumps(hz))
    else:
        return False
    return True


# ---------- receiver ----------
class File:
    def __init__(self, size, t):
        self.size, self.buf, self.cov, self.blocks, self.t = size, np.zeros(size, np.uint8), np.zeros(size, bool), {}, t
        self.flags, self.repaired, self.sent = 0, 0, 0

    def put(self, off, data):
        n = min(len(data), self.size - off)
        if n > 0:
            self.buf[off:off + n] = data[:n]
            self.cov[off:off + n] = True


class Receiver:
    def __init__(self, a, radio, fpga, aes=None, commands=None):
        self.a, self.radio, self.fpga, self.aes, self.agc, self.commands = a, radio, fpga, aes, radio.agc(), commands
        self.out = Path(a.out_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        self.good_gain, self.heard = self.agc.gain, time.time()
        self.tape, self.pays = Tape(radio) if a.measure else None, [fpga.max_payload(m) - H_DATA.size for m in range(8)]
        self.new_job(None, 0)

    def new_job(self, job, count):
        self.job, self.count, self.files, self.results, self.told, self.now = job, count, {}, [], False, None       # now: (key, block) heard last
        self.stat, self.trains, self.calls, self.later, self.lag = [0, 0, 0.0], [], 0, [], []
        self.spent = dict(listen=0.0, decode=0.0, sense=0.0, packets=0.0, repair=0.0, answer=0.0)
        if self.tape:
            self.tape.at = 0

    def finish(self, key, f):
        """All bytes of a file are here -> decrypted, checked, saved."""
        t0 = time.time()
        blob, dec = f.buf.tobytes(), None
        if blob[:4] == L.SEALED:
            self.later.append((self.out / ("over_the_air_%d.bin" % key[0]), blob))        # written after the Block ACK
            if self.aes:
                blob, dec = self.aes.open(blob)
        r = link.unpack_file(blob)
        if r is None:
            log("file %d is complete but its MD5 is wrong: asking for it again" % key[0])
            f.cov[:], f.blocks, f.flags = False, {}, BAD
            return
        path = self.out / ("received_%d.%s" % (key[0], r[1]))
        tmp = self.out / ".part"
        tmp.write_bytes(r[0])
        os.replace(str(tmp), str(path))
        f.flags = DONE
        self.results.append(dict(slot=key[0], path=str(path), bytes=len(r[0]), md5=blob[8:24].hex(), repaired=f.repaired, repair=f.sent, decrypt=dec, after=time.time() - f.t))
        log("COMPLETE %s: %d bytes, md5 %s, %d packets repaired%s, saved in %.0f ms" % (path, len(r[0]), self.results[-1]["md5"], f.repaired,
            "" if dec is None else ", decrypted in %.1f ms" % (dec * 1e3), (time.time() - t0) * 1e3))

    def packet(self, p, t):
        """-> True when it is one of ours"""
        kind = p[:2]
        if kind in (HELLO, POLL) and len(p) >= H_CALL.size:
            _, job, count = H_CALL.unpack_from(p)
            self.calls += 1
            if job != self.job:
                self.new_job(job, count)
            return True
        if kind != DATA or len(p) <= H_DATA.size or self.job is None:
            return False
        _, slot, h, no, n, k, first, off, size = H_DATA.unpack_from(p)
        key = (slot, h)
        f = self.files.get(key)
        if f is None:
            if size > 4 << 20:
                return False
            f = self.files[key] = File(size, t)
        self.now = (key, no)
        self.train_got.append(n)
        self.train_info = dict(slot=slot, no=no, k=k, first=first, off=off, pay=len(p) - H_DATA.size)
        if f.flags & DONE:
            return True
        f.flags = 0
        b = f.blocks.get(no)
        if b is None:
            b = f.blocks[no] = dict(k=k, off=off, got={}, have=set(), done=False)
        if not b["done"]:
            b["got"][n] = np.frombuffer(p, np.uint8, offset=H_DATA.size)
            b["have"].add(n)
            if n < k:                                             # useful even when the rest of this block never comes
                f.put(off + n * (len(p) - H_DATA.size), b["got"][n])
        return True

    def check(self):
        """After a train: repair the block and finish the file if possible."""
        if self.now is None:
            return
        key, no = self.now
        f = self.files[key]
        b = f.blocks.get(no)
        if b and not b["done"] and len(b["got"]) >= b["k"]:
            t, lost = time.time(), sum(i not in b["got"] for i in range(b["k"]))
            if lost:
                f.put(b["off"], fastops.recover(b["got"], b["k"], len(next(iter(b["got"].values())))).reshape(-1))
                f.repaired, f.sent = f.repaired + lost, f.sent + time.time() - t
            b["done"], b["got"] = True, {}
        if not f.flags & DONE and f.cov.all():
            self.finish(key, f)

    def answer(self, good, snr, level, tuned, step):
        x = Answer(job=self.job, flags=0, level=level, gain=self.last_gain, step=step, done=len(self.results))
        if snr:
            s = sorted(snr)
            x.snr, x.low = s[len(s) * 3 // 4], s[len(s) // 4]     # upper part: interference is judged by the lost packets, not here
        if self.now:
            key, no = self.now
            f = self.files[key]
            b = f.blocks.get(no)
            x.slot, x.block, x.flags = key[0], no, f.flags
            if b:
                x.need, x.have = 0 if b["done"] else b["k"] - len(b["got"]), b["have"]
            elif not f.flags & DONE:
                x.need = 255
        else:
            x.flags |= NOBLOCK
        x.flags |= (0 if good else LOST) | (TUNED if tuned else 0)
        return x

    def search(self):
        """Nothing heard: in a job try full, last good and lowest gain in turn, otherwise listen with full gain now and then
        (the transmitter may be further away than before)."""
        quiet = time.time() - self.heard
        busy = self.count > 0 and not self.told and quiet < 30
        if quiet < (1.0 if busy else 3.0):
            return
        g = (self.agc.high, self.good_gain, self.agc.low)[int(quiet / 0.6) % 3]
        if not busy:
            g = self.agc.high if quiet % 4 >= 3 else self.good_gain
        if abs(g - self.agc.gain) > 0.4:
            self.agc.gain = g
            self.radio.gain("rx", g)
        if busy:
            t = self.agc.power(99)
            if t is not None:
                self.radio.gain("tx", t)

    def keep_train(self, x, level):
        """What measure_adaptive.py needs of a train; the samples of anything else are given up again."""
        for path, blob in self.later:
            path.write_bytes(memoryview(blob)[16:])
        self.later = []
        mine = level is not None and self.job is not None and not self.told and (self.train_got or not x["good"])
        if not mine:
            if self.tape:
                self.tape.at = x["at"] if x["job"] == self.job else 0
            return
        self.trains.append(dict(self.train_info or {}, got=self.train_got, broken=self.fpga.broken, start=x["start"], end=x["end"], at=x["at"] if x["kept"] else None, level=level))

    def leave_for_report(self):
        try:
            job = dict(trains=self.trains, calls=self.calls, blobs={k[0]: f.buf.tobytes() for k, f in self.files.items() if f.flags & DONE}, pays=self.pays, header=H_DATA.size,
                       interval=self.a.interval, rate=self.a.rate, freq=self.radio.hz, min_bursts=self.a.min_bursts, out_dir=str(self.out), pre=self.radio.PRE)
            (WORK / "job.part").write_bytes(pickle.dumps(job, 2))
            os.replace(str(WORK / "job.part"), str(WORK / "job.pkl"))
        except OSError as e:                                      # only the report needs this
            log("  no data for the report: %r" % e)

    def run(self, once=None):
        """once: end when this function says so (tests)."""
        train = None
        log("READY rx")
        while not (once and once()):
            line = self.commands() if self.commands and train is None else ""
            if line:
                w = line.split()
                if w[0] == "quit":
                    return True
                try:
                    if not tune(w, self.radio, self.fpga):
                        raise ValueError("unknown command")
                except (OSError, ValueError, IndexError) as e:
                    log("FAILED %s: %r" % (line, e))
                continue
            t0 = time.time()
            seg = self.radio.listen(0.25, self.a.piece_ms)
            if seg is None:
                train = None
                self.search()
                continue
            if train is None:
                train = dict(good=0, seen=0, bad=0, snr=[], clip=0.0, level=[], start=seg[1], end=seg[1], at=self.tape.at if self.tape else 0, kept=bool(self.tape), job=self.job)
                self.fpga.broken, self.train_got, self.train_info = [], [], None
            t = time.time()
            if train["kept"]:
                train["kept"] = self.tape.add(train["end"], seg[2])
            train["end"] = seg[2]
            payloads, seen, bad = self.fpga.decode(seg)
            t2 = time.time()
            snr, clip = self.radio.sense(seg)
            t3 = time.time()
            train["seen"], train["bad"], train["clip"] = train["seen"] + seen, train["bad"] + bad, max(train["clip"], clip)
            train["snr"] += snr
            train["level"].append((seg[2] - seg[1], seg[3]))
            train["good"] += sum([self.packet(p, seg[5]) for p in payloads])
            t4 = time.time()
            self.stat = [self.stat[0] + seen, self.stat[1] + bad, self.stat[2] + t4 - t]
            for name, dt in (("listen", t - t0), ("decode", t2 - t), ("sense", t3 - t2), ("packets", t4 - t3)):
                self.spent[name] += dt
            if not seg[4]:
                continue
            x, train = train, None
            level = dbfs(sum(n * v for n, v in x["level"]) / sum(n for n, _ in x["level"]))
            if not x["good"] and (level > -8 or x["clip"] > Agc.CLIPPED) and self.agc.gain > self.agc.low:
                self.agc.gain = max(self.agc.low, self.agc.gain - 10)      # our rhythm, far too strong to read: less gain, the transmitter asks again
                self.radio.gain("rx", self.agc.gain)
                self.heard = time.time()
                self.keep_train(x, level)
                log("  unreadable at %.1f dBFS, receiver gain now %.1f dB" % (level, self.agc.gain))
                continue
            if self.job is None or not x["good"] and (x["seen"] < 3 or self.told):      # not from our transmitter, or no job is known
                self.keep_train(x, None)
                continue
            self.heard = t5 = time.time()
            if x["good"]:
                self.check()
            t6 = time.time()
            self.last_gain = self.agc.gain
            gain, step = self.agc.update(level, x["clip"])
            ans = self.answer(x["good"], x["snr"], level, gain is not None, step)
            make_set(self.radio, self.fpga, [ans.pack()], 0, WORK / "ack")
            self.radio.send(self.a.interval, self.a.fb_copies, [(WORK / "ack", None)])
            lag = time.time() - (seg[5] + (seg[2] - x["start"]) / self.a.rate)      # end of the train -> answer handed over
            self.spent["repair"], self.spent["answer"] = self.spent["repair"] + t6 - t5, self.spent["answer"] + time.time() - t6
            self.lag.append(round(lag, 4))
            self.keep_train(x, level)
            if x["good"]:
                self.good_gain = self.agc.gain
            if gain is not None:
                self.radio.gain("rx", gain)
            if step:                                              # the way back is the same way: same change of power here
                g = self.agc.power(step)
                if g is not None:
                    self.radio.gain("tx", g)
            log("  Block ACK: %s, %d packets heard, %d damaged, SNR %d dB, level %.1f dBFS, %.0f ms%s%s" % ("nothing readable" if not x["good"] else "hello" if ans.flags & NOBLOCK else
                "file %d block %d %s" % (ans.slot, ans.block, "needs %d" % ans.need if ans.need else "complete"), x["seen"], x["bad"], ans.snr, level, lag * 1e3,
                "" if gain is None else ", receiver gain now %.1f dB" % gain, "" if not step else ", asked for %+d dB" % step))
            if self.count and len(self.results) == self.count and not self.told:
                self.told = True
                log("TIMES " + json.dumps(dict(files=self.results, decode=self.stat[2], frames=self.stat[0], bad=self.stat[1], build=0.0, lag=self.lag,
                                               spent={k: round(v, 3) for k, v in self.spent.items()})))
                self.leave_for_report()


# ---------- start ----------
def fifo(side):
    WORK.mkdir(exist_ok=True)
    path = str(WORK / ("cmd_" + side))
    if os.path.exists(path):
        os.unlink(path)
    os.mkfifo(path)
    return os.open(path, os.O_RDWR | (os.O_NONBLOCK if side == "rx" else 0))


def rx_commands(fd):
    """-> function: next complete line, or "" when there is none"""
    box = [b""]

    def next_line():
        try:
            box[0] += os.read(fd, 4096)
        except BlockingIOError:
            pass
        if b"\n" not in box[0]:
            return ""
        line, box[0] = box[0].split(b"\n", 1)
        return line.decode().strip()
    return next_line


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("side", choices=("tx", "rx"))
    for name, kind, value in (("addr", str, "auto"), ("freq", float, 2400e6), ("rate", float, 5e6), ("tx-gain", float, 1.0), ("rx-gain", float, 0.6), ("scale", float, 0.9),
                              ("fb-copies", int, 6), ("interval", float, 1.0), ("min-bursts", int, 6), ("fb-timeout", float, 0.5), ("patience", float, 15.0),
                              ("quiet-ms", float, 2.5), ("lead", float, 0.01), ("piece-ms", float, 8.0)):
        ap.add_argument("--" + name, type=kind, default=value)
    ap.add_argument("--mode", default="auto", help="auto | 16qam | 0..7")
    ap.add_argument("--pin", type=int, choices=(0, 2), default=2, help="receiver: 2 = radio on core 0, decoder on core 1")
    ap.add_argument("--fpga-dir")
    ap.add_argument("--measure", type=int, default=1, help="receiver: 1 = keep the samples of a transmission for the report")
    ap.add_argument("--aes", action="store_true")
    ap.add_argument("--out-dir", default="/dev/shm/standalone_out")
    a = ap.parse_args()
    allowed_mcs(a.mode)
    fd = fifo(a.side)                                             # commands are kept from the first moment on
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    box = {}

    def open_radio():
        try:
            link.setup_board()
            a.addr = link.find_usrp() if a.addr == "auto" else a.addr
            box["radio"] = Radio(a, a.addr)
        except BaseException as e:
            box["error"] = e
    th = threading.Thread(target=open_radio, daemon=True)
    th.start()
    if a.side == "rx" and a.pin:
        os.sched_setaffinity(0, {1})
    Q.light_pynq()
    T.free_dma_memory()
    fpga = Fpga(link.fpga_dir(a.fpga_dir), int(round(a.freq / 1e6 * 20e6 / a.rate)))
    log("FPGA loaded")
    aes = L.Aes() if a.aes else None
    if aes:
        log("AES core: self test passed")
    th.join()
    if "error" in box:
        raise box["error"]
    radio = box["radio"]
    log("USRP %s open: receiver gain %s dB (%s..%s), transmitter %s dB (%s..%s)" % (a.addr, radio.info[2], radio.info[5], radio.info[6], radio.info[3], radio.info[7], radio.info[8]))
    try:
        if a.side == "rx":
            Receiver(a, radio, fpga, aes, rx_commands(fd)).run()
        else:
            tx = Transmitter(a, radio, fpga, aes)
            log("READY tx")
            with os.fdopen(fd, "rb", 0) as f:
                while tx.command(f.readline().decode().strip()):
                    pass
    finally:
        radio.close()


if __name__ == "__main__":
    main()
