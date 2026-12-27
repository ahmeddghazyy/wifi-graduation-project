"""Fast version of link.py: same FPGA + USRP chain, stays running, needs one round on a normal link.

    python3 link_fast.py rx                 receiver: runs until stopped, one received file after the other
    python3 link_fast.py tx                 transmitter: waits for commands in /dev/shm/link/cmd ("send <file>")
    python3 link_fast.py tx <file>          send one file and leave
Differences to link.py (which stays as it is):
  1. parity packets (fec.py): some lost packets need no second round
  2. FPGA decodes the pieces of a train while the rest is still on the air (link_fast_radio.py)
  3. samples go to the receiver without a multiply: 32-bit copy + the hardware shift rx_intf reg11 (bb_gain)
  4. bitstream, USRP and programs stay loaded between files
Protocol: the file (32-byte AQF1 header, as in grc_arq) is cut into groups of up to 200 packets plus parity. RX answers
once per round: complete, or which packets of which group it has; TX then sends what is missing plus a few spare ones.
"""
import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

import fec
import link
from link import WORK, log

PKT, FEED = b"FD", b"FF"
H_PKT = struct.Struct(">2s4sBBBBI")       # type, transfer id, group, groups, number in group, K of group, bytes in blob
H_FEED = struct.Struct(">2s4sBBBB")       # type, transfer id, round, complete, groups, entries; + (group, 32-byte bitmap)*
GROUP = 200
SEALED = b"AESC"                          # encrypted blob: SEALED + 12-byte IV + AES-128-CTR(whole AQF1 blob)


class Aes:
    """The AES core of the combined bitstream (wifi_aes_small / wifi_aes). CTR only: it hides the image; a changed
    bit is noticed through the MD5 inside, which is a check against errors, not against an attacker."""

    def __init__(self, limit=2 << 20):
        import aes_ctr_model
        import board_test
        from pynq import MMIO, allocate
        self.m, self.limit = aes_ctr_model, limit
        self.e = board_test.Encryptor(MMIO(board_test.DMA_BASE, 0x1000), MMIO(board_test.AES_BASE, 0x1000), allocate, limit)
        if self.e.aes.read(board_test.VERSION) != 0xAE5C0101:
            sys.exit("no AES core in this bitstream: use the combined design (wifi_aes_small)")
        data = bytes(range(256)) * 5 + b"end"
        iv = self.m.derive_iv(data)
        if self.e.crypt(data, iv)[0] != self.m.ctr_crypt(data, iv, self.m.session_key()):
            sys.exit("AES self test failed: hardware and software model differ")

    def seal(self, blob):
        if len(blob) > self.limit:
            raise ValueError("file too large for the AES buffer (%d bytes)" % self.limit)
        iv = self.m.derive_iv(blob)
        out, dt = self.e.crypt(blob, iv)
        return SEALED + iv + out, dt

    def open(self, blob):
        return self.e.crypt(blob[16:], blob[4:16])


class Radio(link.Radio):
    PROGRAM = "link_fast_radio.py"

    def __init__(self, a, addr):
        opts = " ".join("--%s %s" % (k, v) for k, v in (
            ("addr", addr), ("freq", a.freq), ("rate", a.rate), ("tx-gain", a.tx_gain), ("rx-gain", a.rx_gain),
            ("quiet-ms", a.quiet_ms), ("lead", a.lead), ("scale", a.scale), ("period-ms", a.interval), ("work", WORK)))
        env = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root"}
        self.p = subprocess.Popen(["chroot", link.JAMMY, "/bin/bash", "-c", "cd /root/tests && exec python3 -u " + self.PROGRAM + " " + opts],
                                  env=env, universal_newlines=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.info = self.answer()

    def listen(self, timeout, more=True):
        """-> (file, first, end, level, last) or None when nothing of ours was heard in `timeout` s."""
        w = self.call("more", "%.3f" % max(timeout, 0.01))
        return None if w[3] == "0" else (w[1], int(w[2]), int(w[3]), float(w[4]), w[5] == "1")

    def send(self, folder, interval, which):
        w = self.call("send", folder, interval, "all" if which is None else ",".join(str(i) for i in which))
        return int(w[1]), float(w[2]), float(w[3])


class Fpga(link.Fpga):
    def __init__(self, folder, fc):
        link.Fpga.__init__(self, folder, fc)
        self.w64 = self.dma_in.buf.view(np.uint64)

    def decode(self, seg):
        path, start, end, level = seg[:4]
        raw = np.memmap(path, np.uint32, mode="r")           # one sample = I (low 16 bits), Q
        end, rx = min(end, len(raw)), self.rx
        if self.mode != "rx":
            self.reset(self.d1)
            self.c.init_hw(self.mm)
            self.mm[self.c.XPU].write(4 * 4, (1 << 16) | self.fc)
            self.mode = "rx"
        shift = int(np.clip(np.floor(np.log2(self.LEVEL / max(level * 1.77, 1.0))), 0, 7))
        self.mm[self.c.RX_INTF].write(4 * 11, shift)
        out, seen, bad = [], 0, 0
        for s in range(start, end, rx.SEG - self.OVERLAP):
            n = min(rx.SEG, end - s)
            self.w64[:n] = raw[s:s + n]                      # 32 -> 64 bit words: {0, 0, Q, I}
            self.reset(self.d1)
            self.dma_rx.start(rx.SLOTS * rx.Slots.MAXLEN)
            self.dma_in.start(n * 8)
            self.dma_in.wait(n / 20e6 + 1)
            time.sleep(0.001)
            for fr in rx.frames(self.dma_rx):
                d = self.parse(fr)
                seen += 1
                m, ln = d["mpdu"], d["len"]
                if not d["fcs_ok"]:
                    bad += 1
                elif ln >= 30 and bytes(m[10:22]) == self.mac:
                    out.append(bytes(m[24:ln - 4]))
            if s + rx.SEG >= end:
                break
        return out, seen, bad


# ---------- packets ----------
def split(blob, size, spare):
    """blob -> [(group, number, K, payload)] : all data packets first, then parity, groups interleaved."""
    n = -(-len(blob) // size)
    a = np.frombuffer(blob.ljust(n * size, b"\0"), np.uint8).reshape(n, size)
    groups = [a[i:i + GROUP] for i in range(0, n, GROUP)]
    data, par = [], []
    for g, d in enumerate(groups):
        k = len(d)
        m = min(max(3, int(np.ceil(k * spare))), 255 - k)
        data += [(i, g, k, d[i]) for i in range(k)]
        par += [(k + j, g, k, p) for j, p in enumerate(fec.parity(d, m))]
    order = sorted(data, key=lambda x: (x[0], x[1])) + sorted(par, key=lambda x: (x[0], x[1]))
    return [(g, i, k, p.tobytes()) for i, g, k, p in order], len(groups)


def pack_feed(tid, rnd, done, groups, got, ks):
    miss = [g for g in range(groups) if len(got[g]) < ks.get(g, 1)][:3]          # 3 bitmaps fit one MCS0 packet
    out = H_FEED.pack(FEED, tid, rnd & 255, int(done), groups, len(miss))
    for g in miss:
        out += bytes([g]) + link.bitmap(got[g], 256)
    return out


def parse_feed(payloads, tid):
    """-> (complete, {group: set of numbers the receiver has}) or None."""
    for p in payloads:
        if p[:2] == FEED and len(p) >= H_FEED.size:
            _, t, rnd, done, groups, n = H_FEED.unpack_from(p)
            if t == tid and len(p) >= H_FEED.size + 33 * n:
                have = {}
                for k in range(n):
                    e = p[H_FEED.size + 33 * k:H_FEED.size + 33 * (k + 1)]
                    have[e[0]] = {i for i in range(256) if e[1 + i // 8] >> (i % 8) & 1}
                return bool(done), have
    return None


# ---------- transmitter ----------
def send_file(a, radio, fpga, path, aes=None):
    t0 = time.time()
    blob, data = link.pack_file(path)
    enc = None
    if aes:
        blob, enc = aes.seal(blob)
        log("  encrypted %d bytes with AES-128 on the FPGA in %.2f ms" % (len(blob), enc * 1e3))
    tid, ta = os.urandom(4), time.time()
    pk, groups = split(blob, fpga.max_payload(a.mcs) - H_PKT.size, a.spare)
    t1 = time.time()
    fpga.make([H_PKT.pack(PKT, tid, g, groups, i, k, len(blob)) + p for g, i, k, p in pk], a.mcs, WORK / "tx")
    t2 = time.time()
    radio.call("load", WORK / "tx")
    log("SEND %s: %d bytes, md5 %s, MCS%d, %d packets (%d of them parity)" % (Path(path).name, len(data), hashlib.md5(data).hexdigest(),
        a.mcs, len(pk), sum(i >= k for _, i, k, _ in pk)))
    log("  prepare %.0f ms: parity %.0f, FPGA IQ %.0f, scale %.0f" % tuple(1e3 * x for x in (time.time() - t0, t1 - ta, t2 - t1, time.time() - t2)))
    pending, sent = list(range(len(pk))), 0
    t_start = time.time()
    for rnd in range(1, a.rounds + 1):
        n, air, wait = radio.send(WORK / "tx", a.interval, pending)
        sent += n
        log("  round %d: %d packets, %.0f ms on the air, first one %.0f ms after the command" % (rnd, n, air * 1e3, wait * 1e3))
        end, answer = time.time() + a.fb_timeout, None
        while answer is None and time.time() < end:
            seg = radio.listen(end - time.time())
            if seg is None:
                break
            answer = parse_feed(fpga.decode(seg)[0], tid)
        if answer is None:
            radio.call("stop")
            log("  no answer in %.1f s: sending them again" % a.fb_timeout)
            continue
        if answer[0]:
            radio.call("stop")
            dt, whole = time.time() - t_start, time.time() - t0
            log("DONE %s: %d bytes in %.3f s (command to final ACK), %.3f s with preparation, %d round(s), %d packets, %.2f Mbit/s"
                % (Path(path).name, len(data), dt, whole, rnd, sent, len(data) * 8 / dt / 1e6))
            log("TIMES " + json.dumps(dict(encrypt=enc, prepare=t_start - t0, radio=dt, total=whole, rounds=rnd, packets=sent, bytes=len(data))))
            return True
        pending = []
        for g, have in answer[1].items():
            mine = [(j, i, k) for j, (gg, i, k, _) in enumerate(pk) if gg == g]
            need = (mine[0][2] if mine else 0) - len(have)
            pending += [j for j, i, _ in mine if i not in have][:need + 2 + need // 5]
        pending = pending or list(range(len(pk)))
        while len(pending) < a.min_bursts:
            pending += pending
        log("  answer: %s" % ", ".join("group %d has %d" % (g, len(h)) for g, h in answer[1].items()))
    log("FAILED %s: gave up after %d rounds" % (path, a.rounds))
    return False


def run_tx(a, radio, fpga, aes=None):
    if a.file:
        return send_file(a, radio, fpga, a.file, aes)
    fifo = str(WORK / "cmd")
    if os.path.exists(fifo):
        os.unlink(fifo)
    os.mkfifo(fifo)
    log("READY tx")
    while True:
        with open(fifo) as f:
            lines = f.read().splitlines()
        for line in lines:
            w = line.split(None, 1)
            if w and w[0] == "quit":
                return True
            if len(w) == 2 and w[0] == "send":
                try:
                    send_file(a, radio, fpga, w[1].strip(), aes)
                except (OSError, ValueError) as e:
                    log("FAILED %s: %s" % (w[1], e))


# ---------- receiver ----------
def run_rx(a, radio, fpga, aes=None, once=False):
    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tid, got, ks, groups, size, done, rnd, new = None, {}, {}, 0, 0, False, 0, False
    t_first = busy = 0.0
    pieces = frames = bad_fcs = 0
    log("READY rx")
    while True:
        seg = radio.listen(a.wait)
        if seg is None:
            if once:
                return done
            continue
        t = time.time()
        payloads, seen, bad = fpga.decode(seg)
        for p in payloads:
            if p[:2] != PKT or len(p) < H_PKT.size:
                continue
            _, x, g, gs, i, k, n = H_PKT.unpack_from(p)
            if x != tid:
                tid, got, ks, groups, size, done, rnd = x, {q: {} for q in range(gs)}, {}, gs, n, False, 0
                t_first, busy, pieces, frames, bad_fcs = t, 0.0, 0, 0, 0
            got[g][i] = np.frombuffer(p, np.uint8, offset=H_PKT.size)
            ks[g] = k
            new = True
        busy += time.time() - t
        pieces, frames, bad_fcs = pieces + 1, frames + seen, bad_fcs + bad
        if new and not done and len(ks) == groups and all(len(got[g]) >= ks[g] for g in ks):
            t = time.time()
            lost = sum(ks[g] - sum(i < ks[g] for i in got[g]) for g in ks)
            blob = b"".join(fec.recover(got[g], ks[g], len(next(iter(got[g].values())))).tobytes() for g in range(groups))[:size]
            dec = None
            if blob[:4] == SEALED:
                (out_dir / "over_the_air.bin").write_bytes(blob[16:])          # what an eavesdropper gets
                if aes:
                    blob, dec = aes.open(blob)
                    log("  decrypted %d bytes with AES-128 on the FPGA in %.2f ms" % (len(blob), dec * 1e3))
                else:
                    log("  this file is encrypted and this receiver runs without --aes")
            res = link.unpack_file(blob)
            if res is None:
                log("all packets here but the MD5 is wrong: asking for all again")
                got = {q: {} for q in range(groups)}
            else:
                done = True
                tmp = out_dir / ".part"
                tmp.write_bytes(res[0])
                path = out_dir / ("received." + res[1])
                os.replace(str(tmp), str(path))
                log("COMPLETE %s: %d bytes, md5 %s, %.3f s after the first packet, %d data packets repaired by parity in %.0f ms"
                    % (path, len(res[0]), hashlib.md5(res[0]).hexdigest(), time.time() - t_first, lost, 1e3 * (time.time() - t)))
                log("TIMES " + json.dumps(dict(decrypt=dec, repaired=lost, receive=time.time() - t_first)))
        if not seg[4] or not new:                             # the train goes on, or it was not ours
            continue
        new, rnd = False, rnd + 1
        t = time.time()
        radio.call("stop")
        feed = pack_feed(tid, rnd, done, groups, got, ks)
        fpga.make([feed] * a.fb_copies, a.fb_mcs, WORK / "fb")
        t2 = time.time()
        _, _, wait = radio.send(WORK / "fb", a.interval, None)
        log("  answer (%s): built in %.0f ms, on the air %.0f ms later; round: %d pieces decoded in %.0f ms, %d frames, %d bad FCS"
            % ("complete" if done else "incomplete", 1e3 * (t2 - t), 1e3 * wait, pieces, 1e3 * busy, frames, bad_fcs))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("side", choices=("tx", "rx"))
    ap.add_argument("file", nargs="?")
    ap.add_argument("--addr", default="auto")
    ap.add_argument("--freq", type=float, default=2400e6)
    ap.add_argument("--rate", type=float, default=5e6)
    ap.add_argument("--tx-gain", type=float, default=1.0)
    ap.add_argument("--rx-gain", type=float, default=0.85)
    ap.add_argument("--scale", type=float, default=0.9)
    ap.add_argument("--mcs", type=int, default=4, choices=range(8))
    ap.add_argument("--fb-mcs", type=int, default=0, choices=range(8))
    ap.add_argument("--fb-copies", type=int, default=4)
    ap.add_argument("--spare", type=float, default=0.12, help="parity packets per data packet")
    ap.add_argument("--interval", type=float, default=1.5)
    ap.add_argument("--min-bursts", type=int, default=6)
    ap.add_argument("--rounds", type=int, default=20)
    ap.add_argument("--fb-timeout", type=float, default=1.5)
    ap.add_argument("--wait", type=float, default=600)
    ap.add_argument("--quiet-ms", type=float, default=8.0)
    ap.add_argument("--lead", type=float, default=0.05)
    ap.add_argument("--fpga-dir")
    ap.add_argument("--aes", action="store_true", help="encrypt / decrypt on the FPGA (needs the combined bitstream)")
    ap.add_argument("--out-dir", default="/dev/shm/link_out")
    a = ap.parse_args()
    WORK.mkdir(exist_ok=True)
    link.setup_board()
    addr = link.find_usrp() if a.addr == "auto" else a.addr
    folder = link.fpga_dir(a.fpga_dir)
    fpga = Fpga(folder, int(round(a.freq / 1e6 * 20e6 / a.rate)))
    log("FPGA loaded from", folder)
    aes = None
    if a.aes:
        aes = Aes()
        log("AES core: self test passed")
    radio = Radio(a, addr)
    log("USRP", addr, "open")
    try:
        ok = (run_tx if a.side == "tx" else run_rx)(a, radio, fpga, aes)
    finally:
        radio.close()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
