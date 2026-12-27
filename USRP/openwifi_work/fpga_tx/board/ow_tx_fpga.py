#!/usr/bin/env python3
"""ZC702 + PYNQ: the openwifi transmitter PHY (openofdm_tx) in the FPGA, without the AD9361 RF board.

  file -> packets (the same .mem layout as image_to_mem.py) -> FPGA (ow_tx.bit) -> IQ samples
  -> iq.bin (int16 I,Q interleaved, all packets one after the other, 20 MS/s) + iq_info.json

Run on the board as root (loading an overlay needs it). Python 3.6 / PYNQ 2.6:
  sudo -i python3 /home/xilinx/jupyter_notebooks/ow_tx/ow_tx_fpga.py --file /home/xilinx/jupyter_notebooks/ow_tx/input.png
Options: --mcs 0..7 (default 7, short GI: the graduation-fpga spec), --chunk bytes per packet (1024), --mem-dir DIR (send ready .mem files instead).
The program prints a SHA-256 of all samples; the laptop compares it with the Verilog simulation.
"""
import argparse
import glob
import hashlib
import json
import math
import os
import struct
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------- packets, as image_to_mem.py
NDBPS = [26, 52, 78, 104, 156, 208, 234, 260]
MAC = bytes([0x08, 0x00, 0x00, 0x00]) + b"\xff" * 6 + bytes.fromhex("001122334455") * 2   # = graduation-fpga pynq_tx_image.MAC_HDR


def ht_sig_crc(bits34):
    c = 0xFF
    for b in bits34:
        fb = ((c >> 7) & 1) ^ b
        c = (c << 1) & 0xFF
        if fb:
            c ^= 0x07
    return c ^ 0xFF


def ht_sig(mcs, length, sgi, flags):
    v = mcs | (length << 8)
    v |= (flags | (sgi << 7)) << 24
    crc = ht_sig_crc([(v >> i) & 1 for i in range(34)])
    for i in range(8):
        v |= ((crc >> (7 - i)) & 1) << (34 + i)
    return v


def n_sym(mcs, length):
    return math.ceil((16 + 8 * length + 6) / NDBPS[mcs])


def l_sig(mcs, length, sgi):
    t = n_sym(mcs, length) * (3.6 if sgi else 4.0)
    txtime = 20 + 8 + 4 + 4 + 4 * math.ceil(round(t / 4, 6))
    v = 0b1011 | ((math.ceil((txtime - 20) / 4) * 3 - 3) << 5)
    v |= (bin(v).count("1") & 1) << 17
    return v | (1 << 24)


def packets(data, mcs=4, sgi=0, chunk=512):
    """[(64-bit words, expected number of samples)] for every chunk of data"""
    total = math.ceil(len(data) / chunk)
    out = []
    for k in range(total):
        body = MAC + struct.pack("<H", (k & 0xFFF) << 4) + struct.pack("<HH", k, total) + data[k * chunk:(k + 1) * chunk]
        length = len(body) + 4
        words = [l_sig(mcs, length, sgi), ht_sig(mcs, length, sgi, 0x07)]
        pad = body + bytes(-len(body) % 8)
        words += [int.from_bytes(pad[i:i + 8], "little") for i in range(0, len(pad), 8)]
        words.append(0)
        if len(words) > 1024:
            raise ValueError("packet too long for the 1024-word TX memory")
        out.append((words, 720 + n_sym(mcs, length) * (72 if sgi else 80)))
    return out


def read_mem_dir(d):
    return [([int(x, 16) for x in open(f).read().split()], None) for f in sorted(glob.glob(os.path.join(d, "*.mem")))]


# ---------------------------------------------------------------- the FPGA
class TxFpga:
    """ow_tx.bit: packet RAM, IQ RAM, ctrl/status GPIO, openofdm_tx registers"""

    def __init__(self, bitfile):
        from pynq import MMIO, Overlay
        ol = Overlay(bitfile)
        try:                                 # PYNQ copies the divisors of the .hwh; ask for 100 MHz explicitly
            from pynq import Clocks
            Clocks.fclk0_mhz = 100.0
            print("PL clock FCLK0: %.2f MHz" % Clocks.fclk0_mhz, flush=True)
        except Exception as e:  # noqa: BLE001 - the design also works with a slower clock
            print("could not set FCLK0 (%s); the design works up to 100 MHz" % e, flush=True)
        ips = ol.ip_dict

        def mmio(name):
            keys = [k for k in ips if k == name or k.startswith(name + "/")]
            if not keys:
                raise KeyError("%s not in the overlay: %s" % (name, sorted(ips)))
            return MMIO(ips[keys[0]]["phys_addr"], ips[keys[0]]["addr_range"])

        self.pkt, self.iq, self.gpio, self.regs = mmio("pkt_bram"), mmio("iq_bram"), mmio("ctrl_gpio"), mmio("core")
        self.gpio.write(0x0, 0)
        self.regs.write(0x04, 0x7F)          # pilot scrambler start state (as dot11_tx_tb.v)
        self.regs.write(0x08, 0x7F)          # data scrambler start state
        self.used = 1024                     # zero the whole packet RAM before the first packet

    def send(self, words, timeout=1.0):
        for k, w in enumerate(words):
            self.pkt.write(8 * k, w & 0xFFFFFFFF)
            self.pkt.write(8 * k + 4, (w >> 32) & 0xFFFFFFFF)
        for k in range(len(words), min(1024, self.used + 8)):   # old words after the packet -> 0
            self.pkt.write(8 * k, 0)
            self.pkt.write(8 * k + 4, 0)
        self.used = len(words)
        self.gpio.write(0x0, 0)
        self.gpio.write(0x0, 1)              # rising edge = start
        t0 = time.time()
        while not (self.gpio.read(0x8) >> 16) & 1:
            if time.time() - t0 > timeout:
                raise RuntimeError("the FPGA did not finish the packet (status 0x%08x)" % self.gpio.read(0x8))
        self.gpio.write(0x0, 0)
        st = self.gpio.read(0x8)
        if (st >> 18) & 1:
            raise RuntimeError("IQ RAM full")
        n = st & 0xFFFF
        raw = np.array(self.iq.array[:n], dtype=np.uint32)
        iq = np.empty((n, 2), np.int16)
        iq[:, 0] = (raw & 0xFFFF).astype(np.uint16).view(np.int16)     # I in the low half
        iq[:, 1] = (raw >> 16).astype(np.uint16).view(np.int16)
        return iq


def main():
    ap = argparse.ArgumentParser(description="openofdm_tx in the FPGA: file -> IQ samples")
    ap.add_argument("--file", help="file to send (cut into packets on the board)")
    ap.add_argument("--mem-dir", help="send these ready .mem files instead")
    ap.add_argument("--mcs", type=int, default=7, choices=range(8))       # graduation-fpga: HT MCS7, short GI
    ap.add_argument("--sgi", type=int, default=1, choices=(0, 1))
    ap.add_argument("--chunk", type=int, default=1024)
    ap.add_argument("--bit", default=os.path.join(HERE, "ow_tx.bit"))
    ap.add_argument("--out", default=HERE, help="folder for iq.bin and iq_info.json")
    a = ap.parse_args()
    if a.file:
        data = open(a.file, "rb").read()
        pk = packets(data, a.mcs, a.sgi, a.chunk)
        info = {"file": os.path.basename(a.file), "bytes": len(data), "md5": hashlib.md5(data).hexdigest(),
                "total": len(pk), "packets": len(pk), "chunk": a.chunk, "mcs": a.mcs, "sgi": a.sgi}
    elif a.mem_dir:
        pk = read_mem_dir(a.mem_dir)
        info = {"mem_dir": a.mem_dir, "packets": len(pk)}
    else:
        sys.exit("give --file or --mem-dir")
    print("%d packets, loading %s" % (len(pk), a.bit), flush=True)
    fpga = TxFpga(a.bit)
    t0 = time.time()
    all_iq, counts, expected, sha = [], [], [], hashlib.sha256()
    for k, (words, exp) in enumerate(pk):
        iq = fpga.send(words)
        all_iq.append(iq)
        counts.append(len(iq))
        expected.append(exp)
        sha.update(iq.tobytes())
        if exp is not None and len(iq) != exp:
            print("packet %d: %d samples, expected %d" % (k, len(iq), exp), flush=True)
    dt = time.time() - t0
    iq = np.concatenate(all_iq)
    os.makedirs(a.out, exist_ok=True)
    iq.tofile(os.path.join(a.out, "iq.bin"))
    # tx_iq.bin = what graduation-fpga pynq_tx_image.py writes: the tx_intf output (openofdm_tx * bb_gain 250 >> 7,
    # tx_iq_intf.v), int16 I,Q interleaved, 400 zero samples between packets
    gap = np.zeros((400, 2), np.int16)
    txi = [np.right_shift(p.astype(np.int32) * 250, 7).astype(np.int16) for p in all_iq]
    np.concatenate([x for p in txi for x in (p, gap)]).tofile(os.path.join(a.out, "tx_iq.bin"))
    info.update(samples=counts, expected=expected, sha256=sha.hexdigest(),
                peak=int(np.abs(iq.astype(np.int32)).max()))
    json.dump(info, open(os.path.join(a.out, "iq_info.json"), "w"))
    good = all(e is None or c == e for c, e in zip(counts, expected))
    print("FPGA TX: %d packets, %d samples in %.2f s, sample counts %s, peak %d" % (
        len(pk), len(iq), dt, "all as expected" if good else "WRONG", info["peak"]), flush=True)
    print("SHA-256 of all samples: %s" % info["sha256"], flush=True)
    print("written: %s/iq.bin, tx_iq.bin and iq_info.json" % a.out, flush=True)
    print("RESULT: %s" % ("PASS" if good else "FAIL"), flush=True)


if __name__ == "__main__":
    main()
