"""Sends openofdm_tx output files, one USRP burst per packet.

files  sorted by name = send order. fmt "auto" chooses by extension:
       .txt     dot11_tx.txt: one "I Q" line per sample (signed int16), one packet per file (Verilog simulation of
                openofdm_tx); txt_bb_gain is applied like tx_intf does: (x * 250) >> 7
       .sidech  side_ch DMA dump (graduation-fpga): 8-byte TSF header, then one 64-bit word per sample
                = int16 I, Q, 0, 0 little endian; one packet (snapshot) per file
       other    sc16: int16 I, Q interleaved (like tx_iq.bin / iq.bin); packets are split at >= 100 zero samples
level  float = int16 / 32768 * tx_scale (tx_scale 1.0 on the tx_intf level: peak ~0.57, the ~-6 dB back-off of
       graduation-fpga docs/tx_gnuradio_integration.md)
burst  pad_front zeros + packet + pad_tail zeros, with a packet_len tag at its first sample
fill_gaps  True only for the simulation: zeros between bursts so that a packet starts every interval_ms
"""
import glob
import time

import numpy as np
import pmt
from gnuradio import gr


class blk(gr.sync_block):
    """OpenWiFi IQ Source: openofdm_tx IQ files -> bursts"""

    def __init__(self, files="tx_*.txt", fmt="auto", tx_scale=1.0, txt_bb_gain=250, pad_front=100, pad_tail=1000, repeat=1, max_packets=0,
                 fill_gaps=False, interval_ms=2.0, lead_samples=0, samp_rate=20e6, stop_when_done=True):
        gr.sync_block.__init__(self, name="OpenWiFi IQ Source", in_sig=None, out_sig=[np.complex64])
        self.files, self.fmt, self.tx_scale, self.pad_front, self.pad_tail = files, fmt, tx_scale, pad_front, pad_tail
        self.txt_bb_gain = txt_bb_gain
        self.repeat, self.max_packets, self.fill_gaps, self.interval_ms = repeat, max_packets, fill_gaps, interval_ms
        self.lead_samples, self.samp_rate, self.stop_when_done = lead_samples, samp_rate, stop_when_done
        self.items, self.k, self.off, self.copies, self.done, self.t0 = [], 0, 0, 0, False, 0.0

    def load(self, f):
        """list of packets, each an (n, 2) array of int16 I, Q"""
        fmt = self.fmt if self.fmt != "auto" else ("txt" if f.endswith(".txt") else "sidech" if f.endswith(".sidech") else "sc16")
        if fmt == "txt":
            iq = np.loadtxt(f, dtype=np.int64, ndmin=2, usecols=(0, 1))
            return [np.right_shift(iq * int(self.txt_bb_gain), 7)]      # openofdm_tx -> tx_intf level
        raw = np.fromfile(f, dtype="<i2")
        if fmt == "sidech":
            raw = raw[4:]
            return [raw[:len(raw) // 4 * 4].reshape(-1, 4)[:, :2]]
        iq = raw[:len(raw) // 2 * 2].reshape(-1, 2)
        nz = np.flatnonzero(np.any(iq != 0, axis=1))
        if len(nz) == 0:
            return []
        cut = np.flatnonzero(np.diff(nz) > 100)
        starts, ends = np.r_[nz[0], nz[cut + 1]], np.r_[nz[cut], nz[-1]] + 1
        return [iq[a:b] for a, b in zip(starts, ends)]

    def start(self):
        names = sorted(glob.glob(self.files))
        if not names:
            print("\nOW IQ SOURCE: no file matches %s" % self.files, flush=True)
            self.done = True
            return True
        gap = int(round(self.interval_ms * 1e-3 * self.samp_rate))
        peak = rms = 0.0
        self.items = []
        pk = [p for f in names for p in self.load(f)]
        if self.max_packets:
            pk = pk[:self.max_packets]
        for iq in pk:
            iq = iq.astype(np.float64)
            x = ((iq[:, 0] + 1j * iq[:, 1]) * (self.tx_scale / 32768.0)).astype(np.complex64)
            peak, rms = max(peak, float(np.abs(x).max())), max(rms, float(np.sqrt(np.mean(np.abs(x) ** 2))))
            burst = np.concatenate([np.zeros(self.pad_front, np.complex64), x, np.zeros(self.pad_tail, np.complex64)])
            fill = np.zeros(max(0, gap - len(burst)) if self.fill_gaps else 0, np.complex64)
            self.items.append((burst, fill))
        if self.lead_samples:
            self.items.insert(0, (np.zeros(0, np.complex64), np.zeros(self.lead_samples, np.complex64)))
        print("\nOW IQ SOURCE: %d packets from %d file(s) %s, peak %.3f, RMS %.3f (float, 1.0 = USRP full scale)" % (
            len(pk), len(names), self.files, peak, rms), flush=True)
        self.k = self.off = self.copies = 0
        self.done, self.t0 = False, time.time()
        return True

    def work(self, input_items, output_items):
        out = output_items[0]
        n = 0
        while n < len(out) and not self.done:
            burst, fill = self.items[self.k]
            whole = len(burst) + len(fill)
            if self.off == 0 and len(burst):
                self.add_item_tag(0, self.nitems_written(0) + n, pmt.intern("packet_len"), pmt.from_long(len(burst)))
            if self.off < len(burst):
                m = min(len(burst) - self.off, len(out) - n)
                out[n:n + m] = burst[self.off:self.off + m]
            else:
                m = min(whole - self.off, len(out) - n)
                out[n:n + m] = 0
            n, self.off = n + m, self.off + m
            if self.off == whole:
                self.k, self.off = self.k + 1, 0
                if self.k == len(self.items):
                    self.k, self.copies = 0, self.copies + 1
                    if self.lead_samples:
                        self.k = 1                       # the lead silence only once
                    if self.repeat and self.copies >= self.repeat:
                        self.done = True
                        print("\nOW IQ SOURCE: done, %d copies of %d packets" % (
                            self.copies, len(self.items) - bool(self.lead_samples)), flush=True)
        if n:
            return n
        if self.stop_when_done:
            return -1                                      # end of the flowgraph (simulation)
        time.sleep(0.05)                                   # USRP: keep the flowgraph open, the radio may still be sending
        return 0
