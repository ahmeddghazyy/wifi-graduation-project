# -*- coding: utf-8 -*-
"""Shared code of the board scripts (ZC702 ARM or laptop). numpy only, Python 2.7 and 3.x.

Spec = graduation-fpga stage 5 (medhatz1/openwifi-hw, branch medhat-work):
  * 20 Msps, int16 I,Q interleaved (sc16)  -- tx_iq.bin of pynq_tx_image.py, rx_iq.bin for pynq_rx_iq.py
  * TX level = tx_intf output (openofdm_tx * 250 >> 7): peak ~18700, RMS ~7480 -> float = int16 / 32768 * tx_scale
  * RX: every packet scaled to RMS 7500 (the same tx_intf level, rx_intf bb_gain 0), 400 zeros between packets
  * carrier = openofdm_rx Fc_in_MHz = xpu slv_reg4[15:0] = 2412 in init_hw
"""
from __future__ import division, print_function

import os
import sys
import time

import numpy as np

SAMP_RATE = 20e6
FC_MHZ = 2412
TX_RMS = 7478.0          # tx_intf output RMS (graduation-fpga stage5 ref_txintf_1052.txt)
RX_RMS = 7500.0
GAP = 400                # zero samples between packets in tx_iq.bin / rx_iq.bin (pynq_tx_image.py GAP)
HERE = os.path.dirname(os.path.abspath(__file__))


def say(*a):
    print(*a)
    sys.stdout.flush()


def makedirs(d):
    if d and not os.path.isdir(d):
        os.makedirs(d)


# ------------------------------------------------------------------ reading TX samples
def read_packets(path, txt_bb_gain=250):
    """list of packets, each an int16-valued (n, 2) int32 array of I, Q.
    .txt  : one "I Q" line per sample = openofdm_tx Verilog output, one packet per file; tx_intf gain applied
    .sidech: side_ch DMA dump: 8-byte header, then 64-bit words I, Q, 0, 0
    other : sc16 (tx_iq.bin): int16 I, Q interleaved; packets split at >= 100 zero samples"""
    if path.endswith(".txt"):
        iq = np.loadtxt(path, dtype=np.int64, ndmin=2, usecols=(0, 1))
        return [np.right_shift(iq * int(txt_bb_gain), 7).astype(np.int32)]
    raw = np.fromfile(path, dtype="<i2").astype(np.int32)
    if path.endswith(".sidech"):
        raw = raw[4:]
        return [raw[:len(raw) // 4 * 4].reshape(-1, 4)[:, :2]]
    iq = raw[:len(raw) // 2 * 2].reshape(-1, 2)
    nz = np.flatnonzero(np.any(iq != 0, axis=1))
    if len(nz) == 0:
        return []
    cut = np.flatnonzero(np.diff(nz) > 100)
    starts = np.concatenate([[nz[0]], nz[cut + 1]])
    ends = np.concatenate([nz[cut], [nz[-1]]]) + 1
    return [iq[a:b] for a, b in zip(starts, ends)]


def to_complex(iq, scale):
    return ((iq[:, 0] + 1j * iq[:, 1]) * (scale / 32768.0)).astype(np.complex64)


# ------------------------------------------------------------------ cutting received packets
class PacketCutter(object):
    """Streaming packet finder (same algorithm as the OpenWiFi IQ Sink of build_ow_grc.py).
    feed(complex64 chunk) any number of times, then finish(). Every packet found is written to rx_iq.bin
    (int16 I,Q, RMS rx_rms, pre/post samples around it, GAP zeros after) and, if txt_dir is given, as an
    openofdm_rx simulation file pkt_NNNN.txt with the header line "0 0 0 0 0 0 0 <fc_mhz> 1"."""
    QUIET = 100

    def __init__(self, out_bin, fc_mhz=FC_MHZ, thresh_db=10.0, pre=100, post=600, min_len=400, max_len=30000,
                 rx_rms=RX_RMS, txt_dir=None, verbose=True):
        self.fc_mhz, self.thresh_db, self.pre, self.post = fc_mhz, thresh_db, pre, post
        self.min_len, self.max_len, self.rx_rms, self.txt_dir, self.verbose = min_len, max_len, rx_rms, txt_dir, verbose
        makedirs(os.path.dirname(os.path.abspath(out_bin)))
        if txt_dir:
            makedirs(txt_dir)
        self.out = open(out_bin, "wb")
        self.out_name = out_bin
        self.hist = np.zeros(0, np.complex64)
        self.mav = np.zeros(0, np.float32)
        self.h0 = 0
        self.ptail = np.zeros(15, np.float32)
        self.floor, self.start_at, self.pos = None, None, 0
        self.count, self.snrs, self.dropped, self.clipped = 0, [], 0, 0

    def feed(self, x):
        x = np.asarray(x, dtype=np.complex64)
        p = (x.real * x.real + x.imag * x.imag).astype(np.float32)
        c = np.concatenate([self.ptail, p])
        self.ptail = c[-15:]
        cs = np.concatenate([[0.0], np.cumsum(c, dtype=np.float64)])
        self.hist = np.concatenate([self.hist, x])
        self.mav = np.concatenate([self.mav, ((cs[16:] - cs[:-16]) / 16.0).astype(np.float32)])
        if self.floor is None:
            if len(self.mav) < 4000:
                return
            self.floor = max(float(np.percentile(self.mav, 20)), 1e-20)
        self._process()
        keep = (self.start_at if self.start_at is not None else self.pos) - self.pre - 32
        if keep > self.h0:
            self.hist, self.mav, self.h0 = self.hist[keep - self.h0:], self.mav[keep - self.h0:], keep

    def _process(self):
        while True:
            thr = self.floor * 10 ** (self.thresh_db / 10.0)
            if self.start_at is None:
                seg = self.mav[self.pos - self.h0:]
                hot = np.flatnonzero(seg > thr)
                idle = seg if len(hot) == 0 else seg[:hot[0]]
                if len(idle) >= 2000:
                    self.floor = max(0.9 * self.floor + 0.1 * float(np.median(idle)), 1e-20)
                if len(hot) == 0:
                    self.pos = self.h0 + len(self.mav)
                    return
                self.start_at = self.pos + int(hot[0])
            seg = self.mav[self.start_at - self.h0:]
            quiet = (seg[:self.max_len + self.QUIET] < thr / 2).astype(np.int32)
            run = np.flatnonzero(np.convolve(quiet, np.ones(self.QUIET, np.int32), "valid") == self.QUIET) \
                if len(quiet) >= self.QUIET else []
            if len(run) == 0:
                if len(seg) > self.max_len:      # no end within max_len: interference, or a wrong floor
                    self.dropped += 1
                    self.floor = max(float(np.median(seg[:self.max_len])), 1e-20)
                    self.start_at, self.pos = None, self.start_at + self.max_len
                    continue
                return
            end = self.start_at + int(run[0])
            if self.h0 + len(self.hist) < end + self.post:
                return
            if end - self.start_at >= self.min_len:
                self._write(self.start_at, end)
            self.start_at, self.pos = None, end

    def _write(self, s, e):
        a, b = s - self.pre, e + self.post
        seg = self.hist[max(a, self.h0) - self.h0:b - self.h0]
        if a < self.h0:
            seg = np.concatenate([np.zeros(self.h0 - a, np.complex64), seg])
        pw = float(np.mean(np.abs(self.hist[s - self.h0:e - self.h0]) ** 2))
        snr = 10 * np.log10(max(pw - self.floor, 1e-20) / self.floor)
        y = seg * (self.rx_rms / np.sqrt(pw))
        iq = np.clip(np.round(np.column_stack([y.real, y.imag])), -32768, 32767).astype("<i2")
        clip = int(np.sum(np.abs(iq.astype(np.int32)) >= 32767))
        self.out.write(iq.tobytes())
        self.out.write(np.zeros(2 * GAP, "<i2").tobytes())
        if self.txt_dir:
            with open(os.path.join(self.txt_dir, "pkt_%04d.txt" % self.count), "w") as f:
                f.write("0 0 0 0 0 0 0 %d 1\n" % int(self.fc_mhz))
                np.savetxt(f, iq.astype(np.int32), fmt="%d")
        self.count += 1
        self.snrs.append(snr)
        self.clipped += clip
        if self.verbose:
            say("  packet %4d: %5d samples (%3.0f us)  SNR %5.1f dB%s" % (
                self.count - 1, e - s, (e - s) / SAMP_RATE * 1e6, snr, "  CLIPPED %d" % clip if clip else ""))

    def finish(self):
        self.feed(np.zeros(self.post + self.QUIET + 16, np.complex64))      # close a packet at the very end
        self.out.close()
        if self.count:
            say("%d packets -> %s   SNR median %.1f dB (min %.1f, max %.1f)%s" % (
                self.count, self.out_name, float(np.median(self.snrs)), min(self.snrs), max(self.snrs),
                ", %d too long and dropped" % self.dropped if self.dropped else ""))
        else:
            say("no packet found (is the TX on? same frequency? try a lower --thresh-db)")
        return self.count


def cut_file(path, out_bin, fmt="sc16", chunk=1 << 20, **kw):
    """Run PacketCutter over a capture file without loading all of it (the ZC702 has 1 GB of RAM)."""
    cutter = PacketCutter(out_bin, **kw)
    item = 4 if fmt == "sc16" else 8
    total = os.path.getsize(path) // item
    t0 = time.time()
    with open(path, "rb") as f:
        while True:
            if fmt == "sc16":
                raw = np.fromfile(f, dtype="<i2", count=2 * chunk)
                if len(raw) < 2:
                    break
                raw = raw[:len(raw) // 2 * 2].astype(np.float32)
                x = (raw[0::2] + 1j * raw[1::2]).astype(np.complex64)
            else:
                x = np.fromfile(f, dtype=np.complex64, count=chunk)
                if len(x) == 0:
                    break
            cutter.feed(x)
    n = cutter.finish()
    say("cut %d samples (%.2f s of radio) in %.1f s" % (total, total / SAMP_RATE, time.time() - t0))
    return n
