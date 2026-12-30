"""link_turbo.py, unchanged, with a quick start and quick preparation. Same options, same transmission, same packets. Differences:
  1. commands are accepted from the first moment on: files can be copied and queued while the FPGA is still being loaded
  2. the USRP is opened while PYNQ and the bitstream are loaded; PYNQ without its installation tools (2 s of import)
  3. FPGA packets -> IQ with fewer copies (2.5 instead of 6.4 ms per packet; the same bytes: checks/board_make_same.py)
  4. groups of 128 instead of 200 packets: a group can have 255 with its parity, so there is room for parity kept in reserve
     (--reserve). Without it a second round sent whole groups again: 1507 packets, 2.6 s (27 Dec 2026)
  5. the samples for the report are put away while they arrive (class Early)
  6. a prepared file stays in RAM (--cache <key>): after stop + prepare it is ready at once. Key = everything the result depends on
Extra command:  cached <slot> <entry>      take a prepared file from the cache"""
import os
import sys

CMD = "/dev/shm/link/cmd"
if __name__ == "__main__":
    os.makedirs("/dev/shm/link", exist_ok=True)
    if os.path.exists(CMD):
        os.unlink(CMD)
    if "tx" in sys.argv[1:2]:
        os.mkfifo(CMD)
        FIFO = os.fdopen(os.open(CMD, os.O_RDWR), "rb", 0)       # open for writing too: never "end of file", nothing gets lost

import argparse
import hashlib
import json
import pickle
import shutil
import subprocess
import threading
import time
import types
from pathlib import Path

import numpy as np

import link_turbo as T

T.GROUP = 128
CACHE, LIMIT = Path("/dev/shm/link_cache"), 150 << 20             # bytes of RAM for prepared files


def light_pynq():
    """pynq.utils imports pkg_resources and setuptools only to install notebooks and to look for add-on packages."""
    if "pkg_resources" in sys.modules:
        return
    from distutils.command.build_py import build_py
    r, s, c, b = (types.ModuleType(n) for n in ("pkg_resources", "setuptools", "setuptools.command", "setuptools.command.build_py"))
    r.iter_entry_points, r.cleanup_resources, b.build_py = lambda *a, **k: iter(()), lambda *a, **k: None, build_py
    s.command, c.build_py = c, b
    sys.modules.update({m.__name__: m for m in (r, s, c, b)})


class Fpga(T.Fpga):
    def make(self, payloads, mcs, out_dir):
        """Same result as link.Fpga.make(): plain numpy views, only used memory is synchronised, one copy per packet."""
        c, X, mm, d0 = self.c, self.tx, self.mm, self.d0
        if self.mode != "tx":
            self.reset(d0)
            c.init_hw(mm)
            self.mode = "tx"
        out_dir.mkdir(parents=True, exist_ok=True)
        txi, sc, a, s, M = mm[c.TX_INTF], mm[c.SIDE_CH], self.dma_tx, self.dma_sc, self.dma_tx.MAXLEN
        ab, ad, sb, sd = (x.view(np.ndarray) for x in (a.buf, a.d, s.buf, s.d))
        a_d, s_d = a.d.physical_address, s.d.physical_address
        ad[:16] = 0
        ad[0], ad[2] = a_d, a.buf.physical_address
        sd[:32] = 0
        sd[0], sd[2], sd[16], sd[18] = s_d + 64, s.buf.physical_address, s_d, s.buf.physical_address + M
        gap = bytes(4 * X.GAP)

        def go(ch, first, k):
            d0.write(ch.o, 0)
            t = time.time()
            while not d0.read(ch.o + 4) & 1:
                if time.time() - t > 1:
                    raise TimeoutError("DMA channel 0x%x does not halt" % ch.o)
            d0.write(ch.o + 8, first)
            d0.write(ch.o, 1)
            d0.write(ch.o + 16, first + 64 * (k - 1))

        def idle(ch):
            t = time.time()
            while True:
                sr = d0.read(ch.o + 4)
                if sr & 0x770:
                    raise RuntimeError("DMA channel 0x%x error, DMASR=0x%08x" % (ch.o, sr))
                if sr & 2:
                    return
                if time.time() - t > 1:
                    raise TimeoutError("DMA channel 0x%x not idle, DMASR=0x%08x" % (ch.o, sr))
        tmp = out_dir / "tx_iq.tmp"
        with open(str(tmp), "wb", 1 << 20) as f_iq, open(str(out_dir / "packets.csv"), "w") as f_csv:
            f_csv.write("index,psdu_bytes,iq_samples\n")
            for i, p in enumerate(payloads):
                psdu = c.MAC_HDR + ((i & 0xFFF) << 4).to_bytes(2, "little") + p
                n = -(-len(psdu) // 8) * 8
                if n > M:
                    raise ValueError("packet of %d bytes" % len(psdu))
                ab[:n] = np.frombuffer(psdu.ljust(n, b"\0"), np.uint8)
                ad[6], ad[7] = n | 3 << 26, 0
                self.sync(a.buf, n, True)
                self.sync(a.d, 64, True)
                txi.write(4 * 4, 0)
                txi.write(4 * 8, n // 8)
                txi.write(4 * 17, (mcs << 16) | (1 << 15) | (1 << 14) | len(psdu))
                go(a, a_d, 1)
                idle(a)
                t, w, prev = time.time(), 0, -1
                while w < c.IQ_LEN + 1 or w != prev:             # as pynq_tx.send(): until side_ch stops filling
                    prev, w = w, sc.read(4 * 20)
                    if time.time() - t > 1:
                        raise TimeoutError("side_ch has %d words, expected %d" % (w, c.IQ_LEN + 1))
                if not M < w * 8 <= 2 * M:
                    raise RuntimeError("side_ch has %d words" % w)
                sd[6], sd[7], sd[22], sd[23] = M, 0, w * 8 - M, 0
                self.sync(s.d, 128, True)
                go(s, s_d, 2)
                sc.write(4 * 2, w)
                idle(s)
                self.sync(s.buf, w * 8, False)
                iq = sb[8:w * 8].view(np.uint32)[0::2].copy()    # I,Q of the first antenna; word 0 is the time stamp
                nz = np.flatnonzero(iq)
                k = int(nz[-1]) + 1 if len(nz) else 0
                if k >= c.IQ_LEN:
                    raise RuntimeError("packet of %d bytes did not fit side_ch's %d-sample capture" % (len(psdu), c.IQ_LEN))
                f_iq.write(iq[:k].tobytes())
                f_iq.write(gap)
                f_csv.write("%d,%d,%d\n" % (i, len(psdu), k))
        os.replace(str(tmp), str(out_dir / "tx_iq.bin"))


# ---------- prepared files in RAM ----------
def size_of(folder):
    return sum(f.stat().st_size for f in folder.iterdir())


class Keep:
    """Stands in for the radio while an Item is made: keeps a second name (hard link) of its files before Item deletes them."""

    def __init__(self, radio, entry):
        self.radio, self.entry = radio, entry

    def call(self, word, folder):
        r = self.radio.call(word, folder)
        self.entry.mkdir(parents=True)
        for f in folder.iterdir():
            os.link(str(f), str(self.entry / f.name))
        return r


def make_item(a, radio, fpga, slot, path, aes):
    if not a.cache:
        return T.Item(a, radio, fpga, slot, path, aes)
    entry = CACHE / a.cache / ("%s.%d%s" % (hashlib.md5(Path(path).read_bytes()).hexdigest(), slot, Path(path).suffix.lower()))
    if (entry / "item").exists():
        return cached_item(radio, slot, entry)
    shutil.rmtree(str(entry), ignore_errors=True)
    x = T.Item(a, Keep(radio, entry), fpga, slot, path, aes)
    (entry / "item").write_bytes(pickle.dumps(x.__dict__, 2))    # written last: an entry without it is not complete
    old = sorted((e for e in entry.parent.iterdir() if e != entry), key=lambda e: e.stat().st_mtime)
    total = size_of(entry) + sum(map(size_of, old))
    while old and total > LIMIT:
        total -= size_of(old[0])
        shutil.rmtree(str(old.pop(0)))
    return x


def cached_item(radio, slot, entry):
    t0 = time.time()
    x = object.__new__(T.Item)
    x.__dict__.update(pickle.loads((entry / "item").read_bytes()))
    if x.key[0] != slot:
        raise ValueError("cached for slot %d" % x.key[0])
    x.dir.mkdir(parents=True, exist_ok=True)
    for name in ("tx_iq.bin", "packets.csv"):                    # the radio program knows a set by its folder: put it back there
        os.link(str(entry / name), str(x.dir / name))
    n = int(radio.call("load", x.dir)[1])
    for name in ("tx_iq.bin", "packets.csv"):
        (x.dir / name).unlink()
    if n != len(x.pk):
        raise ValueError("cache entry has %d packets instead of %d" % (n, len(x.pk)))
    x.times = dict(x.times, total=time.time() - t0, cached=True)
    return x


def run_tx(a, radio, fpga, aes=None):
    """T.run_tx with the queue that is open since the start, and the cache."""
    items, job = {}, 0
    T.make_calls(a, radio, fpga)
    T.log("READY tx")
    while True:
        line = FIFO.readline().decode().rstrip("\n")
        w = line.split(None, 2)
        try:
            if w and w[0] == "quit":
                return True
            if len(w) == 3 and w[0] in ("load", "cached"):
                slot = int(w[1])
                for f in (T.WORK / ("set%d" % slot)).glob("*"):   # left over from a program that was stopped
                    f.unlink()
                items[slot] = x = make_item(a, radio, fpga, slot, w[2].strip(), aes) if w[0] == "load" else cached_item(radio, slot, CACHE / a.cache / w[2].strip())
                T.log("LOADED " + json.dumps(x.times))
            elif len(w) == 2 and w[0] == "send":
                job = (job + 1) % T.JOBS
                T.send_items(a, radio, fpga, [items[int(s)] for s in w[1].split(",")], job)
        except (OSError, ValueError, KeyError) as e:
            T.log("FAILED %s: %r" % (line, e))


WRITER = r"""
import mmap, os, sys
os.sched_setaffinity(0, {1})
f = at = ring = None
spare = sys.argv[1] + ".spare"
for line in sys.stdin:
    w = line.split()
    if w[0] == "new":
        at = int(w[2])
        if os.path.exists(spare):
            os.rename(spare, w[1])
            f = open(w[1], "r+b", 0)
        else:
            f = open(w[1], "wb", 0)
        if ring is None:
            r = open(sys.argv[1], "rb")
            ring = memoryview(mmap.mmap(r.fileno(), 0, prot=mmap.PROT_READ))
            size = len(ring) // 2
    elif w[0] == "to":
        end = int(w[1])
        while at < end:
            n = min(end - at, size - at % size, 1 << 19)
            f.write(ring[2 * (at % size):2 * (at % size + n)])
            at += n
    elif w[0] == "close":
        f.truncate()
        f.close()
    elif w[0] == "spare" and not os.path.exists(spare):
        with open(spare + ".new", "wb", 0) as g:
            for i in range(24):
                g.write(bytes(1 << 20))
        os.rename(spare + ".new", spare)
    elif w[0] == "rm":
        os.unlink(w[1])
    elif w[0] == "sync":
        print("ok", flush=True)
"""


class Early:
    """Receiver with --measure: a small program of its own copies every train out of the ring while it is being decoded. (A thread in
    here, or a program on the radio's core 0, was up to 3 s late.) It writes into 24 MB of RAM that are there already ("spare"). After a 2 s train + answer its beginning was
    already overwritten, and after a second round all of it: no SNR in the report.
    The first long train of a send is kept whole; later ones only when they are short (the report has 28 s for everything)."""
    LONG = 2500000                                               # samples: 0.5 s
    now = None

    def __init__(self, radio):
        self.listen0, self.first, self.trains, self.count, self.last = radio.listen, None, [], 0, 0.0
        self.p = subprocess.Popen([sys.executable, "-S", "-u", "-c", WRITER, str(T.WORK / "ring.bin")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, universal_newlines=True, bufsize=1)
        self.tell("spare")
        radio.listen = self.listen
        Early.now = self

    def tell(self, *w):
        self.p.stdin.write(" ".join(map(str, w)) + "\n")

    def listen(self, *a):
        seg = self.listen0(*a)
        if seg is not None and Early.now:
            try:
                self.note(seg[1], seg[2], seg[4])
            except (OSError, ValueError) as e:                   # only the report needs this
                Early.now = None
                T.log("  samples for the report: %r" % e)
        return seg

    def note(self, start, end, is_last):
        if self.first is None:
            if time.time() - self.last > 10 or len(self.trains) > 24:      # left over from a send that never became complete
                self.clear()
            self.first, self.count = start, self.count + 1
            self.path = str(T.WORK / ("early%d.bin" % self.count))
            self.tell("new", self.path, start)
        self.tell("to", end)
        if is_last:
            self.tell("close")
            size, self.last = end - self.first, time.time()
            if size > self.LONG and any(e - f > self.LONG for f, e, _ in self.trains):
                self.tell("rm", self.path)
            else:
                self.trains.append((self.first, end, self.path))
            self.first = None

    def clear(self):
        for t in self.trains:
            self.tell("rm", t[2])
        self.trains = []

    def wait(self):
        self.tell("sync")
        if not self.p.stdout.readline():
            raise OSError("the program that keeps the samples stopped")

    def take(self, first, end, path):
        """The train first..end -> file path. False: not there."""
        for t in self.trains:
            if t[:2] == (first, end):
                os.replace(t[2], path)
                self.trains.remove(t)
                return True
        return False


def copy(ring, f, at, end):
    size = len(ring) // 2
    while at < end:                                              # straight from the ring, in pieces
        n = min(end - at, size - at % size, 1 << 19)
        f.write(memoryview(ring[2 * (at % size):2 * (at % size + n)]))
        at += n


def keep(a, fpga, trains, st):
    """T.keep with the same files. A train across the ring's end needed 144 MB of index numbers there: the receiver was deaf for
    up to 4.5 s, and the next transmission needed up to 13 rounds (27 Dec 2026)."""
    t0, e = time.time(), Early.now
    try:
        if e:
            e.wait()
    except OSError as x:
        T.log("  samples for the report: %r" % x)
        e = Early.now = None
    ring = np.memmap(str(T.WORK / "ring.bin"), np.int8, mode="r")
    size, newest = len(ring) // 2, trains[-1]["end"]
    for i, t in enumerate(trains):
        path, t["samples"] = str(T.WORK / ("train%d.bin" % i)), None
        if e:
            t["samples"] = path if e.take(t["first"], t["end"], path) else None
        elif newest - t["first"] < size * 3 // 4:                # still in the radio's memory
            t["samples"] = path
            with open(path, "wb", 0) as f:
                copy(ring, f, t["first"], t["end"])
    if e:
        e.clear()
        e.tell("spare")
    tmp = T.WORK / "job.part"
    tmp.write_bytes(pickle.dumps(dict(trains=trains, blobs={k[0]: (k[1], x.blob) for k, x in st.items()}, args=vars(a), payload=fpga.max_payload(a.mcs) - T.H_PKT.size), 2))
    os.replace(str(tmp), str(T.WORK / "job.pkl"))
    T.log("  samples kept for the report in %.0f ms" % ((time.time() - t0) * 1e3))


# ---------- start ----------
def main():
    box, real_radio, real_parse, real_free, setup = {}, T.Radio, argparse.ArgumentParser.parse_args, T.free_dma_memory, T.link.setup_board

    def parse(parser, *args, **kw):                               # T.main() with one more option, then the radio starts at once
        parser.add_argument("--cache", default="")
        a = real_parse(parser, *args, **kw)
        for d in CACHE.glob("*") if CACHE.is_dir() else ():       # made with other settings or programs
            if d.name != a.cache:
                shutil.rmtree(str(d))

        def radio():
            try:
                setup()
                a.addr = T.link.find_usrp() if a.addr == "auto" else a.addr
                box["radio"] = real_radio(a, a.addr)
                if a.side == "rx" and a.measure:
                    for f in list(T.WORK.glob("early*.bin")) + list(T.WORK.glob("ring.bin.spare*")):
                        f.unlink()
                    Early(box["radio"])
            except BaseException as e:
                box["error"] = e
        box["thread"] = threading.Thread(target=radio, daemon=True)
        box["thread"].start()
        if a.side == "rx" and a.pin:                              # core 0 belongs to the radio, from the start
            os.sched_setaffinity(0, {1})
        return a

    def radio_ready(a, addr):
        box["thread"].join()
        if "error" in box:
            raise box["error"]
        return box["radio"]

    def free():
        light_pynq()
        real_free()
    argparse.ArgumentParser.parse_args = parse
    T.free_dma_memory, T.link.setup_board, T.Radio, T.Fpga, T.run_tx = free, lambda: None, radio_ready, Fpga, run_tx

    def keep_apart(a, fpga, trains, st):
        """Several transmissions belong together (the laptop made the folder "jobs"): each one's samples stay until all are measured."""
        keep(a, fpga, trains, st)
        jobs = T.WORK / "jobs"
        if jobs.is_dir():
            d = jobs / str(min(k[0] for k in st))
            shutil.rmtree(str(d), ignore_errors=True)
            (jobs / "new").mkdir(exist_ok=True)
            for f in [T.WORK / "job.pkl"] + [Path(t["samples"]) for t in trains if t["samples"]]:
                os.replace(str(f), str(jobs / "new" / f.name))
            os.replace(str(jobs / "new"), str(d))
    T.keep = keep_apart
    T.main()


if __name__ == "__main__":
    main()
