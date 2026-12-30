"""Image link over two ZC702 + USRP, Block ACK like wifi_examples/grc_arq. Run on PYNQ (not inside jammy), as root.

    RX board first:  python3 link.py rx
    TX board:        python3 link.py tx /home/xilinx/jupyter_notebooks/input.png

Protocol (same packet formats as grc_arq): the file gets a 32-byte header (AQF1, size, MD5, extension) and is cut
into DATA packets (transfer id, number, total). TX sends every packet once, then listens. RX answers with a FEED
packet (bitmap of the packets it has, sent twice). TX sends only the missing packets again, until RX says complete
(all packets and the MD5 matches). If no answer comes, TX sends the same packets again.

Chain: PS -> FPGA openofdm_tx (pynq_tx.py) -> IQ -> link_radio.py in jammy -> USRP -> air -> USRP -> recording in
RAM -> FPGA openofdm_rx (pynq_rx.py), fed with the raw recording (no software packet cutting) -> packets.
"""
import argparse
import hashlib
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent          # /opt/jammy/root/tests
JAMMY = "/opt/jammy"
NOTEBOOKS = Path("/home/xilinx/jupyter_notebooks")
WORK = Path("/dev/shm/standalone")                    # RAM; the same path inside jammy
USRPS = ("192.168.10.100", "192.168.10.101")

DATA, FEED = b"AD", b"AF"
H_DATA = struct.Struct(">2s4sHHHBB")            # type, transfer id, seq, total, chunk length, round, flags
H_FEED = struct.Struct(">2s4sHBB")              # type, transfer id, total, round, complete; + bitmap
FILE_MAGIC = b"AQF1"                            # file header: magic, size u32, md5 (16), extension (8)
T0 = time.time()


def log(*text):
    print("%8.3f" % (time.time() - T0), *text, flush=True)


# ---------- board setup ----------
def setup_board():
    """What usrp_net.sh and enter_jammy.sh do by hand after every boot."""
    out = subprocess.run(["ip", "-br", "addr", "show", "eth0"], stdout=subprocess.PIPE, universal_newlines=True).stdout
    if "192.168.10.1/" not in out:
        subprocess.run(["pkill", "dhclient"])
        subprocess.run(["ip", "addr", "replace", "192.168.10.1/24", "brd", "+", "dev", "eth0"], check=True)
        log("eth0: added 192.168.10.1/24")
    subprocess.run(["sysctl", "-q", "-w", "net.core.rmem_max=50000000", "net.core.wmem_max=50000000"])
    for target, args in [("proc", ["-t", "proc", "proc"]), ("sys", ["-t", "sysfs", "sys"]), ("dev", ["--bind", "/dev"]),
                         ("dev/pts", ["--bind", "/dev/pts"]), ("dev/shm", ["--bind", "/dev/shm"])]:
        path = "%s/%s" % (JAMMY, target)
        if subprocess.run(["mountpoint", "-q", path]).returncode:
            subprocess.run(["mount"] + args + [path], check=True)


def find_usrp():
    for _ in range(5):
        for addr in USRPS:
            if not subprocess.run(["ping", "-c1", "-W1", addr], stdout=subprocess.DEVNULL).returncode:
                return addr
    sys.exit("no USRP answers on %s: is it on, and its cable in this board?" % " / ".join(USRPS))


def fpga_dir(given):
    if given:
        return Path(given).resolve()
    found = sorted(set(p.parent for p in NOTEBOOKS.rglob("sys_stage5.bit")))
    if len(found) != 1:
        sys.exit("found sys_stage5.bit in %d folders %s: use --fpga-dir" % (len(found), [str(p) for p in found]))
    return found[0]


# ---------- radio (link_radio.py inside jammy) ----------
class Radio:
    def __init__(self, a, addr):
        opts = "--addr %s --freq %s --rate %s --tx-gain %s --rx-gain %s --quiet-ms %s --lead %s --thresh %s --scale %s --period-ms %s --work %s" % (
            addr, a.freq, a.rate, a.tx_gain, a.rx_gain, a.quiet_ms, a.lead, a.thresh, a.scale, a.interval, WORK)
        cmd = "cd /root/tests && exec python3 -u link_radio.py " + opts
        env = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root"}
        self.p = subprocess.Popen(["chroot", JAMMY, "/bin/bash", "-c", cmd], env=env, universal_newlines=True,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.info = self.answer()

    def answer(self):
        for line in iter(self.p.stdout.readline, ""):
            if line.startswith("## "):
                return line.split()[1:]
            if line.strip():
                print("         " + line.rstrip(), flush=True)
        sys.exit("link_radio.py stopped: see the messages above")

    def call(self, *words):
        self.p.stdin.write(" ".join(str(w) for w in words) + "\n")
        self.p.stdin.flush()
        return self.answer()

    def listen(self, timeout, more=False):
        """-> (file, first sample, end sample, level) of the next burst train, or None after `timeout` s of silence."""
        w = self.call("more" if more else "listen", "%.3f" % max(timeout, 0.05))
        return None if w[3] == "0" else (w[1], int(w[2]), int(w[3]), float(w[4]))

    def send(self, folder, interval, repeat, which):
        w = self.call("send", folder, interval, repeat, "all" if which is None else ",".join(str(i) for i in which))
        return int(w[1]), float(w[2])

    def close(self):
        if self.p.poll() is None:
            try:
                self.p.stdin.write("quit\n")
                self.p.stdin.close()
                self.p.wait(10)
            except Exception:
                self.p.kill()


# ---------- FPGA ----------
class Fpga:
    """Bitstream loaded once. make(): payloads -> IQ through openofdm_tx. decode(): recording -> payloads."""
    LEVEL = 7000.0           # packet RMS the receiver is fed with (the board's own TX samples: 7463)
    OVERLAP = 8192           # samples repeated between two DMA transfers: no packet is lost at the cut

    def __init__(self, folder, fc):
        sys.path.insert(0, str(folder))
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
        self.dma_in.buf[:] = 0
        self.words = self.dma_in.buf.view(np.int16).reshape(-1, 4)      # per sample: I, Q, 0, 0
        self.mac = c.MAC_HDR[10:22]
        self.mode = None

    @staticmethod
    def reset(dma):
        dma.write(0x00, 4)
        while dma.read(0x00) & 4:
            pass

    def max_payload(self, mcs):
        """Largest payload (after the 24-byte MAC header) whose packet fits side_ch's capture."""
        return self.tx.max_chunk(mcs) + self.tx.HDR - 24

    def make(self, payloads, mcs, out_dir):
        """payloads -> out_dir/tx_iq.bin + packets.csv (the files ow_tx_headless.load_packets reads)."""
        if self.mode != "tx":
            self.reset(self.d0)
            self.c.init_hw(self.mm)
            self.mode = "tx"
        out_dir.mkdir(parents=True, exist_ok=True)
        gap = np.zeros((self.tx.GAP, 2), np.int16)
        tmp = out_dir / "tx_iq.tmp"
        with open(str(tmp), "wb") as f_iq, open(str(out_dir / "packets.csv"), "w") as f_csv:
            f_csv.write("index,psdu_bytes,iq_samples\n")
            for i, p in enumerate(payloads):
                psdu = self.c.MAC_HDR + ((i & 0xFFF) << 4).to_bytes(2, "little") + p
                iq = self.tx.send(self.mm, self.dma_tx, self.dma_sc, psdu, mcs)
                f_iq.write(iq.tobytes())
                f_iq.write(gap.tobytes())
                f_csv.write("%d,%d,%d\n" % (i, len(psdu), len(iq)))
        os.replace(str(tmp), str(out_dir / "tx_iq.bin"))

    def decode(self, seg):
        """One burst train of a recording -> (payloads of our good frames, frames seen, frames with a bad FCS)."""
        path, start, end, level = seg
        raw = np.memmap(path, np.int16, mode="r").reshape(-1, 2)
        end = min(end, len(raw))
        rx = self.rx
        gain = int(min(max(round(self.LEVEL / max(level * 1.77, 1.0)), 1), 64))   # level = mean |I|: RMS = 1.77 x
        if self.mode != "rx":
            self.reset(self.d1)
            self.c.init_hw(self.mm)
            self.mm[self.c.RX_INTF].write(4 * 11, 0)
            self.mm[self.c.XPU].write(4 * 4, (1 << 16) | self.fc)
            self.mode = "rx"
        out, seen, bad, step = [], 0, 0, rx.SEG - self.OVERLAP
        for s in range(start, end, step):
            x = raw[s:min(s + rx.SEG, end)]
            n = len(x)
            np.multiply(x, np.int16(gain), out=self.words[:n, :2], casting="unsafe")
            self.reset(self.d1)
            self.dma_rx.start(rx.SLOTS * rx.Slots.MAXLEN)
            self.dma_in.start(n * 8)
            self.dma_in.wait(n / 20e6 + 1)
            time.sleep(0.002)                                  # last frame: decode + RX DMA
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


# ---------- protocol ----------
def pack_file(path):
    data = Path(path).read_bytes()
    ext = Path(path).suffix.lstrip(".").encode()[:8]
    return FILE_MAGIC + struct.pack(">I", len(data)) + hashlib.md5(data).digest() + ext.ljust(8, b"\0") + data, data


def unpack_file(blob):
    """-> (data, extension) or None if the header or the MD5 is wrong."""
    if blob[:4] != FILE_MAGIC or len(blob) < 32:
        return None
    n, = struct.unpack(">I", blob[4:8])
    data = blob[32:32 + n]
    if len(data) != n or hashlib.md5(data).digest() != blob[8:24]:
        return None
    return data, blob[24:32].rstrip(b"\0").decode("ascii", "replace") or "bin"


def bitmap(have, total):
    b = bytearray((total + 7) // 8)
    for i in have:
        b[i // 8] |= 1 << (i % 8)
    return bytes(b)


def parse_feed(payloads, tid, total):
    """-> (complete, set of packets the receiver has) from the newest valid FEED, or None."""
    best = None
    for p in payloads:
        if p[:2] == FEED and len(p) >= H_FEED.size + (total + 7) // 8:
            _, t, tot, rnd, done = H_FEED.unpack_from(p)
            if t == tid and tot == total:
                bm = p[H_FEED.size:]
                have = {i for i in range(total) if bm[i // 8] >> (i % 8) & 1}
                if best is None or len(have) >= len(best[1]):
                    best = (bool(done), have)
    return best


def run_tx(a, radio, fpga):
    blob, data = pack_file(a.file)
    chunk = fpga.max_payload(a.mcs) - H_DATA.size
    parts = [blob[i:i + chunk] for i in range(0, len(blob), chunk)]
    total, tid = len(parts), os.urandom(4)
    t = time.time()
    fpga.make([H_DATA.pack(DATA, tid, i, total, len(p), 0, 0) + p for i, p in enumerate(parts)], a.mcs, WORK / "tx")
    log("file %s: %d bytes, md5 %s -> %d packets of up to %d bytes (MCS%d); FPGA made the IQ in %.2f s"
        % (Path(a.file).name, len(data), hashlib.md5(data).hexdigest(), total, chunk, a.mcs, time.time() - t))
    skip = {int(x) for x in a.skip.split(",") if x}
    pending = [i for i in range(total) if i not in skip]
    sent = heard = 0
    t_start = time.time()
    for rnd in range(1, a.rounds + 1):
        # a train shorter than --min-bursts would be taken for Bluetooth / other WiFi by the receiver: repeat it
        n, air = radio.send(WORK / "tx", a.interval, max(a.repeat, -(-a.min_bursts // len(pending))), pending)
        sent += n
        log("round %d: sent %d packets (%.0f ms on the air)" % (rnd, n, air * 1e3))
        deadline, answer, more = time.time() + a.fb_timeout, None, False
        while answer is None and time.time() < deadline:
            seg = radio.listen(deadline - time.time(), more)
            more = True
            if seg is None:
                break
            payloads, seen, bad = fpga.decode(seg)
            heard += 1
            answer = parse_feed(payloads, tid, total)
            if answer is None:
                log("   heard %.0f ms of signal, level %.0f: %d frames, %d bad FCS, no answer in it"
                    % ((seg[2] - seg[1]) / a.rate * 1e3, seg[3], seen, bad))
        radio.call("stop")
        if answer is None:
            log("   no answer in %.1f s: sending the same %d packets again" % (a.fb_timeout, len(pending)))
            continue
        done, have = answer
        pending = [i for i in range(total) if i not in have]
        log("   answer: receiver has %d of %d%s%s" % (len(have), total, ", COMPLETE" if done else "",
                                                     "; missing " + ",".join(map(str, pending)) if pending else ""))
        if done:
            dt = time.time() - t_start
            log("DONE: %d bytes delivered in %.3f s (first packet to the final ACK), %d rounds, %d packets sent, "
                "%d sent again, goodput %.2f Mbit/s" % (len(data), dt, rnd, sent, sent - total + len(skip),
                                                        len(data) * 8 / dt / 1e6))
            return True
        if not pending:
            pending = list(range(total))            # all there but the MD5 was wrong: the receiver starts again
    log("gave up after %d rounds: receiver still misses %d packets" % (a.rounds, len(pending)))
    return False


def run_rx(a, radio, fpga):
    tid, total, chunks, done, saved = None, 0, {}, False, None
    t_first = t_done = 0.0
    out_dir = Path(a.out_dir) if a.out_dir else fpga_dir(a.fpga_dir)
    log("READY: waiting for packets (up to %.0f s)" % a.wait)
    deadline = time.time() + a.wait
    seg, rnd = radio.listen(a.wait), 0
    while seg is not None:
        t_seg = time.time()
        payloads, seen, bad = fpga.decode(seg)
        got = 0
        for p in payloads:
            if p[:2] != DATA or len(p) < H_DATA.size:
                continue
            _, t, seq, tot, clen, _, _ = H_DATA.unpack_from(p)
            if t != tid:                                      # a new transfer
                tid, total, chunks, done, saved, rnd, t_first = t, tot, {}, False, None, 0, t_seg
            if tot == total and seq < total and len(p) >= H_DATA.size + clen:
                chunks[seq] = p[H_DATA.size:H_DATA.size + clen]
                got += 1
        log("heard %.0f ms of signal, level %.0f: %d frames, %d bad FCS, %d of ours (decode %.2f s)"
            % ((seg[2] - seg[1]) / a.rate * 1e3, seg[3], seen, bad, got, time.time() - t_seg))
        if not got:
            seg = radio.listen(deadline - time.time(), more=True) if time.time() < deadline else None
            continue
        rnd += 1
        if len(chunks) == total and not done:
            res = unpack_file(b"".join(chunks[i] for i in range(total)))
            if res is None:
                log("all packets here but the MD5 is wrong: asking for all again")
                chunks = {}
            else:
                done, t_done = True, time.time()
                saved = out_dir / ("received." + res[1])
                saved.write_bytes(res[0])
                (out_dir / ("received_%s.%s" % (time.strftime("%Y%m%d_%H%M%S"), res[1]))).write_bytes(res[0])
                log("COMPLETE: saved %s, %d bytes, md5 %s, MD5 MATCH, %.3f s from the first packet"
                    % (saved, len(res[0]), hashlib.md5(res[0]).hexdigest(), t_done - t_first))
        feed = H_FEED.pack(FEED, tid, total, rnd & 255, int(done)) + bitmap(chunks, total)
        radio.call("stop")
        fpga.make([feed] * a.fb_copies, a.fb_mcs, WORK / "fb")   # grc_arq sends it twice; 4 here, so the train is
                                                                  # longer than the Bluetooth / WiFi bursts the radio ignores
        radio.send(WORK / "fb", a.interval, 1, None)
        log("answer sent: have %d of %d%s" % (len(chunks), total, ", complete" if done else ""))
        # after the last answer stay a little: if it was lost, the sender repeats and gets it again
        deadline = time.time() + (a.linger if done else a.wait)
        seg = radio.listen(deadline - time.time())
    radio.call("stop")
    if not done:
        log("nothing more heard: %d of %d packets, file not complete" % (len(chunks), total))
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("side", choices=("tx", "rx"))
    ap.add_argument("file", nargs="?", help="file to send (tx only)")
    ap.add_argument("--addr", default="auto", help="this board's USRP (default: the one that answers)")
    ap.add_argument("--freq", type=float, default=2400e6)
    ap.add_argument("--rate", type=float, default=5e6, help="USRP samples/s; the board loses samples above 5e6")
    ap.add_argument("--tx-gain", type=float, default=1.0, help="USRP normalized 0..1")
    ap.add_argument("--rx-gain", type=float, default=0.85, help="high on purpose: 8-bit samples on the wire need a strong signal (1.0 clipped at 30 cm)")
    ap.add_argument("--scale", type=float, default=0.9, help="TX sample scale (board peak 28000 x 0.9 stays under full scale)")
    ap.add_argument("--thresh", type=float, default=0, help="activity level; 0 = measured from the noise")
    ap.add_argument("--mcs", type=int, default=4, choices=range(8), help="data packets (HT MCS)")
    ap.add_argument("--fb-mcs", type=int, default=0, choices=range(8), help="answer packets: MCS0 is the most robust")
    ap.add_argument("--fb-copies", type=int, default=4, help="copies of the answer packet")
    ap.add_argument("--interval", type=float, default=1.5, help="ms between packet starts (1.2 lost packets at the start of long trains)")
    ap.add_argument("--repeat", type=int, default=1, help="copies of each data packet per round")
    ap.add_argument("--min-bursts", type=int, default=6, help="a round is at least this many packets on the air")
    ap.add_argument("--rounds", type=int, default=20)
    ap.add_argument("--fb-timeout", type=float, default=3.0, help="s TX waits for the answer")
    ap.add_argument("--wait", type=float, default=600, help="s RX waits for data")
    ap.add_argument("--linger", type=float, default=4.0, help="s RX stays after the file is complete")
    ap.add_argument("--quiet-ms", type=float, default=15.0)
    ap.add_argument("--lead", type=float, default=0.1, help="s from the first samples handed to UHD to the first burst")
    ap.add_argument("--skip", default="", help="test: packet numbers left out of round 1, e.g. 3,17,40")
    ap.add_argument("--fpga-dir", help="folder with sys_stage5.bit and pynq_*.py (default: search jupyter_notebooks)")
    ap.add_argument("--out-dir", help="rx: where the received file is saved (default: the FPGA folder)")
    a = ap.parse_args()
    if a.side == "tx" and not (a.file and Path(a.file).is_file()):
        ap.error("tx needs a file that exists")
    WORK.mkdir(exist_ok=True)
    setup_board()
    addr = find_usrp() if a.addr == "auto" else a.addr
    folder = fpga_dir(a.fpga_dir)
    t = time.time()
    fpga = Fpga(folder, int(round(a.freq / 1e6 * 20e6 / a.rate)))
    log("FPGA loaded from %s in %.1f s" % (folder, time.time() - t))
    t = time.time()
    radio = Radio(a, addr)
    log("USRP %s open in %.1f s: %s Msps, RX gain %s dB, TX gain %s dB, noise level %s"
        % ((addr, time.time() - t) + tuple(radio.info[1:5])))
    try:
        ok = (run_tx if a.side == "tx" else run_rx)(a, radio, fpga)
    finally:
        radio.close()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
