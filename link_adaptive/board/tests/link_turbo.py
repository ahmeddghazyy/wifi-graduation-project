"""link_fast.py with the work moved out of the sending time. Stays running, commands come through /dev/shm/link/cmd.

    python3 link_turbo.py rx [--aes]          python3 link_turbo.py tx [--aes]
TX commands:  load <slot> <file>      encrypt, parity, FPGA IQ, scaling: everything that can be done before (LOADED {json})
              send <slot>[,<slot>...]  only the radio: all packets of these files in one train (TIMES {json})
Differences to link_fast.py (which stays as it is):
  1. a file is prepared once and can be sent any number of times; several files go out in one train with one answer
  2. spare parity packets are prepared too: a second round needs no preparation, and the answer only says how many
     packets are still needed (any will do), so it fits one short packet for many files
  3. the radio program is C on UHD (turbo_radio.c), copy and erasure code are C (fastops.c); short DMA descriptor set-up, only used memory is synchronised
"""
import argparse
import hashlib
import json
import math
import os
import pickle
import signal
import struct
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

import fastops
import link
import link_fast as L
from link import WORK, log

PKT, FEED, POLL, HELLO = b"TD", b"TF", b"TP", b"TH"       # POLL, HELLO, FEED: followed by the number of the send ("job")
JOBS, LOST = 4, 255                       # job numbers 0..3 in turn; LOST in an answer: a train came, nothing of it was readable
H_PKT = struct.Struct(">2sB3sBBBBI")      # type, slot, hash, group, groups, number in group, K of group, bytes in blob
ENTRY = struct.Struct(">B3sBB")           # slot, hash, group (255 = all complete), packets still needed
GROUP = 200


class Radio(link.Radio):
    """turbo_radio.c, compiled inside jammy when it is new or changed (about 10 s, kept next to the source)."""

    def __init__(self, a, addr):
        src = Path(link.JAMMY) / "root/tests/turbo_radio.c"
        exe = "turbo_radio_" + hashlib.md5(src.read_bytes()).hexdigest()[:8]
        env = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root"}
        if not (src.parent / exe).exists():
            subprocess.run(["chroot", link.JAMMY, "/bin/bash", "-c", "cd /root/tests && gcc -O3 -std=gnu99 -mcpu=cortex-a9 -mfpu=neon -Wall "
                            "-o %s.new turbo_radio.c -luhd -lpthread -lm && mv %s.new %s" % (exe, exe, exe)], env=env, check=True)
        opts = " ".join("--%s %s" % (k, v) for k, v in (("addr", addr), ("freq", a.freq), ("rate", a.rate), ("tx-gain", a.tx_gain), ("rx-gain", a.rx_gain),
                        ("quiet-ms", a.quiet_ms), ("lead", a.lead), ("scale", a.scale), ("period-ms", a.interval), ("work", WORK),
                        ) + ((("min-ms", 1), ("min-pairs", 1)) if a.side == "tx" else ()))
        self.p = subprocess.Popen(["chroot", link.JAMMY, "/bin/bash", "-c", "cd /root/tests && exec %s./%s %s" % ("taskset -c 0 " if a.side == "rx" and a.pin == 2 else "", exe, opts)],
                                  env=env, universal_newlines=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.info = self.answer()

    def listen(self, timeout, piece_ms):
        """-> ("ring", first, end, level, last, time of the train's first sample) or None."""
        w = self.call("more", "%.3f" % max(timeout, 0.01), piece_ms)
        return None if w[3] == "0" else (w[1], int(w[2]), int(w[3]), float(w[4]), w[5] == "1", float(w[6]))

    def send(self, interval, copies, what):
        """what: [(folder, None = all | [numbers])]"""
        w = self.call("send", interval, copies, ";".join("%s=%s" % (d, "all" if i is None else ",".join(map(str, i))) for d, i in what))
        return int(w[1]), float(w[2]), float(w[3])


class Fpga(L.Fpga):
    """decode() without the fixed costs: descriptors are built once, caches are synchronised only where data is."""

    broken = []                                                  # frames with a wrong checksum since the train began (for measure.py)
    ring = None                                                  # the radio's samples (turbo_radio.c)

    def __init__(self, folder, fc):
        L.Fpga.__init__(self, folder, fc)
        n = self.rx.SLOTS
        self.t_rx, self.t_in = self.table(self.dma_rx, n), self.table(self.dma_in, len(self.dma_in.d) // 16)
        self.t_in[6] |= 1 << 27                                  # first descriptor: start of the transfer
        for ch in (self.dma_rx, self.dma_in):                    # plain views: slicing a PynqBuffer is slow
            ch.vd, ch.vbuf = ch.d.view(np.ndarray), ch.buf.view(np.ndarray)

    @staticmethod
    def table(ch, n):
        d = np.zeros(n * 16, np.uint32)
        i = np.arange(n, dtype=np.uint32)
        d[0::16] = ch.d.physical_address + 64 * ((i + 1) % n)
        d[2::16] = ch.buf.physical_address + i * ch.MAXLEN
        d[6::16] = ch.MAXLEN
        return d

    @staticmethod
    def sync(buf, nbytes, to_device):
        (buf.device.flush if to_device else buf.device.invalidate)(buf.bo, buf.offset, buf.virtual_address, nbytes)

    def go(self, ch, table, k, last=None):
        ch.vd[:16 * k] = table[:16 * k]
        if last is not None:
            ch.vd[16 * (k - 1) + 6] = last
        self.sync(ch.d, 64 * k, True)
        ch.k, da = k, ch.d.physical_address
        ch.r.write(ch.o + 0x08, da)                              # the channel is halted: decode() has just reset it
        ch.r.write(ch.o, 1)
        ch.r.write(ch.o + 0x10, da + 64 * (k - 1))

    def frames(self):
        ch, out, cur = self.dma_rx, [], b""
        self.sync(ch.d, 64 * ch.k, False)
        st = ch.vd[7:16 * ch.k:16].copy()
        n = int(np.argmin(st >> 31)) if not (st >> 31).all() else ch.k
        if n:
            self.sync(ch.buf, n * ch.MAXLEN, False)
        for i in range(n):
            cur += ch.vbuf[i * ch.MAXLEN:i * ch.MAXLEN + (int(st[i]) & 0x3FFFFFF)].tobytes()
            if int(st[i]) & (1 << 26):
                out.append(cur)
                cur = b""
        return out

    def decode(self, seg):
        _, start, end, level = seg[:4]
        if self.ring is None:
            self.ring = np.memmap(str(WORK / "ring.bin"), np.int8, mode="r")
        rx, size = self.rx, self.dma_in.MAXLEN
        if self.mode != "rx":
            self.reset(self.d1)
            self.c.init_hw(self.mm)
            self.mm[self.c.XPU].write(4 * 4, (1 << 16) | self.fc)
            self.mode = "rx"
        self.mm[self.c.RX_INTF].write(4 * 11, int(np.clip(np.floor(np.log2(self.LEVEL / max(level * 1.77, 1.0))), 0, 7)))
        out, seen, bad = [], 0, 0
        for s in range(start, end, rx.SEG - self.OVERLAP):
            n = min(rx.SEG, end - s)
            fastops.widen8(self.ring, s, n, self.w64)
            self.sync(self.dma_in.buf, n * 8, True)
            self.reset(self.d1)
            self.go(self.dma_rx, self.t_rx, rx.SLOTS)
            k = -(-n * 8 // size)
            self.go(self.dma_in, self.t_in, k, (n * 8 - (k - 1) * size) | (1 << 26) | ((1 << 27) if k == 1 else 0))
            t, sr = time.time(), 0
            while not sr & 2:
                sr = self.d1.read(0x04)
                if sr & 0x770 or time.time() - t > n / 20e6 + 1:
                    raise RuntimeError("receive DMA: DMASR 0x%08x" % sr)
            time.sleep(0.0005)
            for fr in self.frames():
                d = self.parse(fr)
                seen += 1
                m, ln = d["mpdu"], d["len"]
                if not d["fcs_ok"]:
                    bad += 1
                    self.broken.append(bytes(m[24:ln - 4]))
                elif ln >= 30 and bytes(m[10:22]) == self.mac:
                    out.append(bytes(m[24:ln - 4]))
            if s + rx.SEG >= end:
                break
        return out, seen, bad


def heard(seg, got):
    log("    heard %.1f ms, samples %d..%d, level %.0f, last %d, %.0f ms ago: %d frames, %d bad FCS, %d ours" % ((seg[2] - seg[1]) / 5e3, seg[1], seg[2], seg[3],
        seg[4], (time.time() - seg[5]) * 1e3, got[1], got[2], len(got[0])))


# ---------- packets ----------
def split(blob, size, spare, reserve):
    """blob -> ([(group, number, K, payload)], count of the first round): data, parity, then the parity kept in reserve."""
    n = -(-len(blob) // size)
    a = np.frombuffer(blob.ljust(n * size, b"\0"), np.uint8).reshape(n, size)
    groups = [a[i:i + GROUP] for i in range(0, n, GROUP)]
    data, par, res = [], [], []
    for g, d in enumerate(groups):
        k = len(d)
        m1 = max(3, int(math.ceil(k * spare)))
        m = min(m1 + max(4, int(math.ceil(k * reserve))), 255 - k)
        data += [(i, g, k, d[i]) for i in range(k)]
        for j, p in enumerate(fastops.parity(d, m)):
            (par if j < m1 else res).append((k + j, g, k, p))
    order = []
    for part in (data, par, res):
        order += sorted(part, key=lambda x: (x[0], x[1]))
    return [(g, i, k, p.tobytes()) for i, g, k, p in order], len(data) + len(par), len(groups)


def pack_feed(states, job):
    """states: {(slot, hash): State} heard for this job -> payload: job, files heard, files complete, what is missing first,
    then the complete ones as far as there is room (16 entries fit an MCS0 packet)."""
    miss, done = [], []
    for (slot, h), s in sorted(states.items()):
        if s.done:
            done.append(ENTRY.pack(slot, h, 255, 0))
            continue
        for g in range(s.groups):
            need = s.ks[g] - len(s.got[g]) if g in s.ks else 255
            if need > 0:
                miss.append(ENTRY.pack(slot, h, g, min(need, 255)))
    return FEED + bytes([job, len(states), len(done)]) + b"".join((miss + done)[:16])


def parse_feed(payloads, keys, job):
    """keys: the files of this job -> {key: {group: need}} ({} = complete, None = the receiver heard nothing of it),
    or None when there is no answer to this job in `payloads`."""
    for p in payloads:
        if p[:2] != FEED or len(p) < 5 or p[2] not in (job, LOST):
            continue
        if p[2] == LOST:
            return dict.fromkeys(keys)
        r = {}
        for i in range(5, len(p) - ENTRY.size + 1, ENTRY.size):
            slot, h, g, need = ENTRY.unpack_from(p, i)
            r.setdefault((slot, h), {})
            if g != 255:
                r[(slot, h)][g] = need
        missing = sum(bool(v) for v in r.values())
        rest = {} if p[3] == len(keys) and missing == p[3] - p[4] else None      # not listed: no room, but complete
        return {k: r.get(k, rest) for k in keys}
    return None


# ---------- transmitter ----------
class Item:
    """One prepared file."""

    def __init__(self, a, radio, fpga, slot, path, aes):
        t0 = time.time()
        blob, data = link.pack_file(path)
        enc = None
        if aes:
            blob, enc = aes.seal(blob)
        t1 = time.time()
        self.key, self.name, self.bytes = (slot, hashlib.md5(blob).digest()[:3]), Path(path).name, len(data)
        self.pk, self.first, groups = split(blob, fpga.max_payload(a.mcs) - H_PKT.size, a.spare, a.reserve)
        self.dir = WORK / ("set%d" % slot)
        t2 = time.time()
        fpga.make([H_PKT.pack(PKT, slot, self.key[1], g, groups, i, k, len(blob)) + p for g, i, k, p in self.pk], a.mcs, self.dir)
        t3 = time.time()
        radio.call("load", self.dir)
        for f in self.dir.iterdir():                             # the radio program holds them in its memory now
            f.unlink()
        self.times = dict(slot=slot, name=self.name, bytes=len(data), encrypt=enc, parity=t2 - t1, iq=t3 - t2, scale=time.time() - t3,
                          total=time.time() - t0, packets=self.first, reserve=len(self.pk) - self.first)
        self.pk = [(g, i, k) for g, i, k, _ in self.pk]

    def restart(self):
        self.spare = {}
        for j in range(self.first, len(self.pk)):
            self.spare.setdefault(self.pk[j][0], []).append(j)

    def more(self, need):
        """{group: packets still needed} -> packet numbers: unused parity first, then everything of the group again."""
        out = []
        for g, n in need.items():
            n = n + 1 + n // 4
            take = self.spare.get(g, [])[:n]
            self.spare[g] = self.spare.get(g, [])[n:]
            if len(take) < n:
                take = take + [j for j in range(self.first) if self.pk[j][0] == g]
            out += take
        return out


def make_calls(a, radio, fpga):
    """The short packets of every job number, ready in the radio program: 0 = poll, 1 = hello."""
    for j in range(JOBS):
        fpga.make([POLL + bytes([j]), HELLO + bytes([j])], a.fb_mcs, WORK / ("job%d" % j))
        radio.call("load", WORK / ("job%d" % j))


def send_items(a, radio, fpga, items, job):
    t0 = time.time()
    call = WORK / ("job%d" % job)
    for x in items:
        x.restart()
    todo, sent, air = {x.key: None for x in items}, 0, 0.0        # None = the whole first round
    by, silent, trace = {x.key: x for x in items}, 0, []
    for rnd in range(1, a.rounds + 1):
        poll = silent in (1, 2)
        what = [(call, [0])]
        if not poll:                                             # the job number first (twice) and last: MCS0, the easiest to receive
            what = [(call, [1, 1])] + [(by[k].dir, list(range(by[k].first)) if v is None else v) for k, v in todo.items()] + [(call, [1])]
        n = sum(len(v) for _, v in what)
        n, on, wait = radio.send(a.interval, max(1, -(-a.min_bursts // n)), what)
        sent, air, t1 = sent + n, air + on, time.time()
        end, answer = time.time() + (0.2 if poll else a.fb_timeout + 2.5 * on), None    # a longer train takes longer to decode
        while answer is None and time.time() < end:
            seg = radio.listen(end - time.time(), 1.5)
            if seg is None:
                break
            got = fpga.decode(seg)
            answer = parse_feed(got[0], list(by), job)
            if a.debug:
                heard(seg, got)
        t2 = time.time()
        trace.append(dict(packets=n, start=round(wait, 4), air=round(on, 4), answer=round(t2 - t1, 4)))
        if answer is None:
            silent += 1                                          # ask twice for the lost answer, then send again
            if silent == 3:
                silent, todo = 0, {k: None for k in todo}
            log("  round %d: %d packets, no answer in %.2f s" % (rnd, n, t2 - t1))
            continue
        silent = 0
        left = {}
        for k in todo:
            need = answer[k]
            if need:
                left[k] = by[k].more(need)
            elif need is None:
                left[k] = None
        log("  round %d: %d packets, first one after %.0f ms, %.0f ms on the air, answer %.0f ms later: %s" % (rnd, n, wait * 1e3, on * 1e3,
            (t2 - t1) * 1e3, "complete" if not left else ", ".join("%s needs %s" % (by[k].name, answer[k] or "all") for k in left)))
        todo = left
        if not todo:
            dt, size = time.time() - t0, sum(x.bytes for x in items)
            log("DONE %d file(s), %d bytes in %.3f s, command to final ACK (%d packets, %.0f ms on the air, %d round(s)): %.2f Mbit/s"
                % (len(items), size, dt, sent, air * 1e3, rnd, size * 8 / dt / 1e6))
            log("TIMES " + json.dumps(dict(total=dt, air=air, rounds=rnd, packets=sent, files=len(items), bytes=size, trace=trace)))
            return True
    log("FAILED: gave up after %d rounds" % a.rounds)
    return False


def run_tx(a, radio, fpga, aes=None):
    items, job = {}, 0
    fifo = str(WORK / "cmd")
    if os.path.exists(fifo):
        os.unlink(fifo)
    os.mkfifo(fifo)
    make_calls(a, radio, fpga)
    log("READY tx")
    while True:
        with open(fifo) as f:
            lines = f.read().splitlines()
        for line in lines:
            w = line.split(None, 2)
            try:
                if w and w[0] == "quit":
                    return True
                if len(w) == 3 and w[0] == "load":
                    items[int(w[1])] = x = Item(a, radio, fpga, int(w[1]), w[2].strip(), aes)
                    log("LOADED " + json.dumps(x.times))
                elif len(w) == 2 and w[0] == "send":
                    job = (job + 1) % JOBS
                    send_items(a, radio, fpga, [items[int(s)] for s in w[1].split(",")], job)
            except (OSError, ValueError, KeyError) as e:
                log("FAILED %s: %r" % (line, e))


# ---------- receiver ----------
class State:
    def __init__(self, groups, size, t):
        self.got, self.ks, self.groups, self.size, self.t = {g: {} for g in range(groups)}, {}, groups, size, t
        self.done, self.blob = False, None

    def ready(self):
        return len(self.ks) == self.groups and all(len(self.got[g]) >= self.ks[g] for g in self.ks)


def finish(a, key, s, aes, out_dir):
    """All packets needed are here -> repaired, decrypted, checked, saved. Returns the result dict or None (MD5 wrong)."""
    t0 = time.time()
    lost = sum(s.ks[g] - sum(i < s.ks[g] for i in s.got[g]) for g in s.ks)
    blob = b"".join(fastops.recover(s.got[g], s.ks[g], len(next(iter(s.got[g].values())))).tobytes() for g in range(s.groups))[:s.size]
    t1, dec, sent = time.time(), None, blob
    if blob[:4] == L.SEALED:
        (out_dir / ("over_the_air_%d.bin" % key[0])).write_bytes(blob[16:])
        if aes:
            blob, dec = aes.open(blob)
    res = link.unpack_file(blob)
    if res is None:
        return None
    s.blob = sent
    path = out_dir / ("received_%d.%s" % (key[0], res[1]))
    tmp = out_dir / ".part"
    tmp.write_bytes(res[0])
    os.replace(str(tmp), str(path))
    return dict(slot=key[0], path=str(path), bytes=len(res[0]), md5=hashlib.md5(res[0]).hexdigest(), repaired=lost, repair=t1 - t0, decrypt=dec,
                after=time.time() - s.t)


def keep(a, fpga, trains, st):
    """After the last ACK: everything measure.py needs. Costs nothing of the transmission time."""
    ring = np.memmap(str(WORK / "ring.bin"), np.int8, mode="r")
    size, newest = len(ring) // 2, trains[-1]["end"]
    for i, t in enumerate(trains):
        t["samples"] = None
        if newest - t["first"] < size * 3 // 4:                  # still in the radio's memory
            x = np.take(ring, np.arange(2 * t["first"], 2 * t["end"]), mode="wrap") if t["first"] // size != t["end"] // size else \
                ring[2 * (t["first"] % size):2 * (t["end"] % size)]
            t["samples"] = str(WORK / ("train%d.bin" % i))
            x.tofile(t["samples"])
    tmp = WORK / "job.part"
    tmp.write_bytes(pickle.dumps(dict(trains=trains, blobs={k[0]: (k[1], x.blob) for k, x in st.items()}, args=vars(a), payload=fpga.max_payload(a.mcs) - H_PKT.size), 2))
    os.replace(str(tmp), str(WORK / "job.pkl"))


def run_rx(a, radio, fpga, aes=None, once=False):
    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    st, files, job, trains = {}, [], None, []                    # everything about the present job; job None: number not heard yet
    open_train, stat, answers = False, [0, 0, 0, 0.0], {}
    fpga.make([FEED], a.fb_mcs, WORK / "fb")                     # warms everything up
    log("READY rx")
    while True:
        seg = radio.listen(a.wait, a.piece_ms)
        if seg is None:
            if once:
                return True
            continue
        t = time.time()
        if not open_train:
            open_train, stat, good, named, first = True, [0, 0, 0, 0.0], 0, False, True
            trains.append(dict(first=seg[1], end=seg[2], got=[], calls=0, seen=0, broken=[]))
            fpga.broken = trains[-1]["broken"]
        payloads, seen, bad = fpga.decode(seg)
        if a.debug:
            heard(seg, (payloads, seen, bad))
        touched = set()
        trains[-1].update(end=seg[2], seen=trains[-1]["seen"] + seen)
        for p in payloads:
            kind = p[:2]
            if kind in (HELLO, POLL) and len(p) > 2:
                named, good = True, good + 1
                trains[-1]["calls"] += 1
                if job is None and kind == HELLO:                # its first hellos were lost, the last one tells the number
                    job = p[2]
                elif p[2] != job:                                # a new send: nothing of the one before may answer for it
                    st, files, job, touched, trains = {}, [], p[2], set(), trains[-1:]
            if kind != PKT or len(p) < H_PKT.size:
                continue
            _, slot, h, g, gs, i, k, n = H_PKT.unpack_from(p)
            key = (slot, h)
            if first and not named and job is not None and st and all(x.done for x in st.values()):
                st, files, job, trains = {}, [], None, trains[-1:]   # data after a finished job, the hello was lost
            first, good = False, good + 1
            trains[-1]["got"].append((slot, g, i))
            s = st.get(key)
            if s is None:
                s = st[key] = State(gs, n, seg[5])
            if not s.done:
                s.got[g][i] = np.frombuffer(p, np.uint8, offset=H_PKT.size)
                s.ks[g] = k
                touched.add(key)
        stat = [stat[0] + 1, stat[1] + seen, stat[2] + bad, stat[3] + time.time() - t]
        for key in sorted(touched):
            s = st[key]
            if s.ready():
                r = finish(a, key, s, aes, out_dir)
                if r is None:
                    log("all packets of file %d are here but the MD5 is wrong: asking for all again" % key[0])
                    st[key] = State(s.groups, s.size, s.t)
                    continue
                s.done, s.got = True, {}
                files.append(r)
                log("COMPLETE %s: %d bytes, md5 %s, %.0f ms after its first sample; %d packets repaired in %.1f ms%s" % (r["path"], r["bytes"], r["md5"],
                    r["after"] * 1e3, r["repaired"], r["repair"] * 1e3, "" if r["decrypt"] is None else ", decrypted in %.1f ms" % (r["decrypt"] * 1e3)))
        if not seg[4]:
            continue
        open_train = False
        if not good and stat[1] < 10:                            # not from our transmitter
            trains.pop()
            continue
        t, busy = time.time(), any(not x.done for x in st.values())
        if job is None or not (good or busy):                    # which send was it? "please again" is always a safe answer
            feed = FEED + bytes([LOST, 0, 0])
            if job is None:
                st, files, trains = {}, [], []
        else:
            feed = pack_feed(st, job)
        if feed not in answers:                                  # the usual answer ("complete") is built only once
            if len(answers) == 32:
                answers.clear()
            answers[feed] = WORK / ("fb%d" % len(answers))
            fpga.make([feed], a.fb_mcs, answers[feed])
            radio.call("load", answers[feed])
        t2 = time.time()
        _, _, wait = radio.send(a.interval, a.fb_copies, [(answers[feed], None)])
        done, known = sum(x.done for x in st.values()), feed[2] != LOST
        log("  answer (%s): built in %.0f ms, on the air %.0f ms later; %d pieces decoded in %.0f ms, %d frames, %d bad FCS"
            % ("%d of %d complete" % (done, len(st)) if known else "nothing readable, send again", (t2 - t) * 1e3, wait * 1e3, stat[0], stat[3] * 1e3, stat[1], stat[2]))
        if known and done == len(st) and files:
            log("TIMES " + json.dumps(dict(files=files, decode=stat[3], frames=stat[1], bad=stat[2], build=t2 - t)))
            files = []
            if a.measure:
                keep(a, fpga, trains, st)


def cma_free():
    with open("/proc/meminfo") as f:
        return next((int(x.split()[1]) for x in f if x.startswith("CmaFree")), 0) // 1024


def free_dma_memory():
    """Programs that were killed leave their DMA buffers reserved; after about ten starts nothing was left
    ("Failed to allocate Memory!", 27 Dec 2026). Only one program can use the FPGA, so everything reserved is a leftover."""
    from pynq import Xlnk
    before = cma_free()
    Xlnk().xlnk_reset()
    log("DMA memory: %d MB free, %d MB after releasing leftovers" % (before, cma_free()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("side", choices=("tx", "rx"))
    for name, kind, value in (("addr", str, "auto"), ("freq", float, 2400e6), ("rate", float, 5e6), ("tx-gain", float, 1.0), ("rx-gain", float, 0.85),
                              ("scale", float, 0.9), ("mcs", int, 7), ("fb-mcs", int, 0), ("fb-copies", int, 8), ("spare", float, 0.3),
                              ("reserve", float, 0.12), ("interval", float, 1.0), ("min-bursts", int, 6), ("rounds", int, 20),
                              ("fb-timeout", float, 0.35), ("wait", float, 600), ("quiet-ms", float, 5.0), ("lead", float, 0.01), ("piece-ms", float, 15.0)):
        ap.add_argument("--" + name, type=kind, default=value)
    ap.add_argument("--pin", type=int, choices=(0, 1, 2), default=2, help="receiver: 0 = no fixed cores, 1 = decoder on core 1, 2 = also the radio on core 0")
    ap.add_argument("--measure", action="store_true", help="receiver: keep samples and damaged frames of a finished job for measure.py")
    ap.add_argument("--debug", action="store_true", help="log every signal that was decoded")
    ap.add_argument("--fpga-dir")
    ap.add_argument("--aes", action="store_true", help="encrypt / decrypt on the FPGA (needs the combined bitstream)")
    ap.add_argument("--out-dir", default="/dev/shm/link_out")
    a = ap.parse_args()
    WORK.mkdir(exist_ok=True)
    for f in WORK.glob("raw*.bin"):                              # recordings of link.py / link_fast.py: up to 100 MB of RAM
        f.unlink()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))        # pkill: leave through the normal exit
    free_dma_memory()
    link.setup_board()
    addr = link.find_usrp() if a.addr == "auto" else a.addr
    folder = link.fpga_dir(a.fpga_dir)
    fpga = Fpga(folder, int(round(a.freq / 1e6 * 20e6 / a.rate)))
    log("FPGA loaded from", folder)
    aes = None
    if a.aes:
        aes = L.Aes()
        log("AES core: self test passed")
    radio = Radio(a, addr)
    log("USRP", addr, "open")
    if a.side == "rx" and a.pin:                                 # network interrupts are on core 0: decode on core 1
        os.sched_setaffinity(0, {1})
    try:
        ok = (run_tx if a.side == "tx" else run_rx)(a, radio, fpga, aes)
    finally:
        radio.close()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
