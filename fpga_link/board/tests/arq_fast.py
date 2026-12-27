"""arq.py, but the FPGA is loaded once and the USRP is opened once (radio.py inside jammy).

    RX board first:  python3 arq_fast.py rx --addr <RX USRP IP>
    TX board:        python3 arq_fast.py tx photo.png --addr <TX USRP IP>
Run as root in /opt/jammy/root/tests, next to arq.py, radio.py, rx_trigger.py, ow_tx_headless.py, ow_rx_headless.py.
"""
import argparse
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

import arq
import ow_rx_headless as cutter

WORK = arq.WORK
BLOCK = 1 << 19          # samples cut and decoded at a time
LONGEST = 4600           # a packet starting in a block may run this far past it


def log(*text):
    print(time.strftime("%H:%M:%S"), *text, flush=True)


class Radio:
    def __init__(self, a):
        cmd = ("cd /root/tests && exec python3 -u radio.py --addr %s --freq %s --rate %s --tx-gain %s "
               "--rx-gain %s --thresh %d" % (a.addr, a.freq, a.rate, a.tx_gain, a.rx_gain, a.thresh))
        env = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root"}
        self.p = subprocess.Popen(["chroot", arq.JAMMY, "/bin/bash", "-c", cmd], env=env, universal_newlines=True,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.result()

    def result(self):
        for line in iter(self.p.stdout.readline, ""):
            if "## done" in line:
                return int(line.split("## done")[1])
            if line.strip():
                print(line.rstrip(), flush=True)
        sys.exit("radio.py stopped: see the messages above")

    def call(self, *words):
        self.p.stdin.write(" ".join(map(str, words)) + "\n")
        self.p.stdin.flush()
        return self.result()

    def close(self):
        if self.p.poll() is None:
            self.p.stdin.close()
            self.p.wait()


class Fpga:
    """Loads the bitstream once; make() = pynq_tx.py, decode() = pynq_rx.py."""

    def __init__(self, fc):
        sys.path.insert(0, str(arq.fpga_dir()))
        import pynq_common as c
        import pynq_rx
        import pynq_tx
        from decode_rx_dma import decode
        from pynq import MMIO
        self.c, self.rx, self.tx, self.parse, self.fc = c, pynq_rx, pynq_tx, decode, fc
        self.mm, self.d0, alloc = c.open_board(c.DMA0)
        self.d1 = MMIO(c.DMA1, 0x1000)
        self.dma_tx = c.SgDma(self.d0, False, 8192, alloc)
        self.dma_sc = c.SgDma(self.d0, True, 8 * 4096, alloc)
        self.dma_in = c.SgDma(self.d1, False, pynq_rx.SEG * 8, alloc)
        self.dma_rx = pynq_rx.Slots(self.d1, True, pynq_rx.SLOTS * pynq_rx.Slots.MAXLEN, alloc)

    def reset(self, dma):
        dma.write(0x00, 4)
        while dma.read(0x00) & 4:
            pass

    def make(self, data, mcs, out_dir):
        """File bytes -> out_dir/tx_iq.bin + packets.csv; returns the number of packets."""
        self.reset(self.d0)
        self.c.init_hw(self.mm)
        packets = self.tx.make_packets(data, self.tx.max_chunk(mcs))
        out_dir.mkdir(parents=True, exist_ok=True)
        gap = np.zeros((self.tx.GAP, 2), np.int16)
        with open(str(out_dir / "tx_iq.bin"), "wb") as f_iq, open(str(out_dir / "packets.csv"), "w") as f_csv:
            f_csv.write("index,psdu_bytes,iq_samples\n")
            for i, p in enumerate(packets):
                iq = self.tx.send(self.mm, self.dma_tx, self.dma_sc, p, mcs)
                f_iq.write(iq.tobytes())
                f_iq.write(gap.tobytes())
                f_csv.write("%d,%d,%d\n" % (i, len(p), len(iq)))
        return len(packets)

    def decode(self, path, enough):
        """Cut and decode block by block; stop as soon as enough(chunks) is true. -> {seq: (seq, total, data)}"""
        rx, good, frames = self.rx, {}, 0
        self.reset(self.d1)
        self.c.init_hw(self.mm)
        self.mm[self.c.RX_INTF].write(4 * 11, 0)
        self.mm[self.c.XPU].write(4 * 4, (1 << 16) | self.fc)
        for iq in cut_blocks(path):
            for s in rx.segments(iq):
                self.reset(self.d1)
                self.dma_rx.start(rx.SLOTS * rx.Slots.MAXLEN)
                self.dma_in.buf[:len(s) * 8] = rx.iq_to_words(s)
                self.dma_in.start(len(s) * 8)
                self.dma_in.wait(len(s) / 20e6 + 1)
                time.sleep(0.002)
                for fr in rx.frames(self.dma_rx):
                    d = self.parse(fr)
                    frames += 1
                    ch = rx.chunk_of(d["mpdu"], d["len"]) if d["fcs_ok"] else None
                    if ch:
                        good[ch[0]] = ch
            if enough(good):
                break
        log("decoded %d frames, %d different good packets" % (frames, len(good)))
        return good


def cut_blocks(path, block=BLOCK):
    """Recording -> for each block, the packets that start in it, scaled and zero-separated (like 'cut')."""
    iq = np.memmap(str(path), np.int16, mode="r").reshape(-1, 2)
    thr = None
    for s in range(0, len(iq), block):
        first = max(s - 16, 0)
        x = np.asarray(iq[first:s + block + LONGEST], np.float32)
        cs = np.concatenate([[0.0], np.cumsum(x[:, 0] ** 2 + x[:, 1] ** 2, dtype=np.float64)])
        m = (cs[16:] - cs[:-16]) / 16.0                     # m[i] = mean power of samples i .. i+15
        if thr is None:
            floor = max(float(np.percentile(m, 20)), 1.0)
            thr = floor * 10.0
        e = np.flatnonzero(np.diff(np.concatenate([[0], (m > thr).astype(np.int8), [0]])))
        runs = []
        for b0, b1 in zip(e[::2] + 15, e[1::2] + 15):
            if runs and b0 - runs[-1][1] < cutter.QUIET:
                runs[-1][1] = b1
            else:
                runs.append([b0, b1])
        packets = [(first + b0, first + b1) for b0, b1 in runs if b1 - b0 >= 400 and s <= first + b0 < s + block]
        if packets:
            yield cutter.cut(iq, packets, floor)[0]


def listen(radio, fpga, timeout, enough):
    raw = WORK / "raw.bin"
    if radio.call("listen", raw, max(timeout, 1)) < 4096:
        return {}
    log("recorded, decoding")
    return fpga.decode(raw, enough)


def run_tx(a, radio, fpga):
    data = Path(a.file).read_bytes()
    total = fpga.make(data, a.mcs, WORK / "tx")
    skip = {int(x) for x in a.skip.split(",") if x}
    wanted = [i for i in range(total) if i not in skip]
    for r in range(1, a.rounds + 1):
        arq.write_subset(WORK / "tx", wanted, WORK / "round")
        time.sleep(a.turnaround)
        log("== round %d: sending %d of %d packets" % (r, len(wanted), total))
        radio.call("send", WORK / "round", max(a.repeat, -(-100 // len(wanted))), 1.2)
        end = time.time() + a.reply_timeout
        answer = None
        while answer is None and time.time() < end:
            good = listen(radio, fpga, end - time.time(), lambda g: arq.parse_reply(g, total) is not None)
            answer = arq.parse_reply(good, total)
        if answer == []:
            log("ACK: done. sha256", hashlib.sha256(data).hexdigest())
            return True
        if answer:
            wanted = answer
        else:
            log("no reply: sending the same packets again")
    log("gave up after %d rounds" % a.rounds)
    return False


def run_rx(a, radio, fpga):
    have, total, saved = {}, None, False
    end = time.time() + a.wait

    def complete(good):
        chunks = [c for c in good.values() if not c[2].startswith(arq.MAGIC.encode())]
        return bool(chunks) and len(set(have) | {c[0] for c in chunks}) >= (total or chunks[0][1])

    while time.time() < end:
        good = listen(radio, fpga, end - time.time(), complete)
        data = {s: c for s, c in good.items() if not c[2].startswith(arq.MAGIC.encode())}
        if not data:
            continue
        total = total or next(iter(data.values()))[1]
        have.update((s, c[2]) for s, c in data.items() if c[1] == total and s < total)
        log("== have %d of %d packets" % (len(have), total))
        if len(have) == total and not saved:
            blob = b"".join(have[i] for i in range(total))
            ext = ".png" if blob[:4] == b"\x89PNG" else ".jpg" if blob[:3] == b"\xff\xd8\xff" else ".bin"
            path = arq.fpga_dir() / ("received" + ext)
            path.write_bytes(blob)
            saved = True
            log("saved %s, sha256 %s" % (path, hashlib.sha256(blob).hexdigest()))
        fpga.make(arq.reply_text(total, have).ljust(200).encode(), 4, WORK / "reply")
        time.sleep(a.turnaround)
        radio.call("send", WORK / "reply", 100, 1.2)
        log("reply sent")
        end = time.time() + (a.reply_timeout + 15 if saved else a.wait)
    return saved


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("side", choices=("tx", "rx"))
    ap.add_argument("file", nargs="?")
    ap.add_argument("--addr", required=True)
    ap.add_argument("--freq", type=float, default=2400e6)
    ap.add_argument("--rate", type=float, default=10e6)
    ap.add_argument("--tx-gain", type=float, default=0.9)
    ap.add_argument("--rx-gain", type=float, default=0.7)
    ap.add_argument("--thresh", type=int, default=500)
    ap.add_argument("--mcs", type=int, default=4)
    ap.add_argument("--repeat", type=int, default=2)
    ap.add_argument("--rounds", type=int, default=10)
    ap.add_argument("--turnaround", type=float, default=1.0)
    ap.add_argument("--reply-timeout", type=float, default=30)
    ap.add_argument("--wait", type=float, default=900)
    ap.add_argument("--skip", default="")
    ap.add_argument("--fpga-dir")
    a = ap.parse_args()
    if a.side == "tx" and not a.file:
        ap.error("tx needs a file")
    if a.fpga_dir:
        os.environ["ARQ_FPGA_DIR"] = str(Path(a.fpga_dir).resolve())
    WORK.mkdir(exist_ok=True)
    arq.mount_jammy()
    fpga = Fpga(int(round(a.freq / 1e6 * 20e6 / a.rate)))
    log("FPGA loaded from", arq.fpga_dir())
    radio = Radio(a)
    log("USRP open")
    try:
        ok = (run_tx if a.side == "tx" else run_rx)(a, radio, fpga)
    finally:
        radio.close()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
