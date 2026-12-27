"""Finds every packet in the received stream and writes it in the openofdm_rx input format.

file   first line "0 0 0 0 0 0 0 <Fc_in_MHz> 1" (the dot11_tb decode-info line; Fc_in_MHz feeds the SFO
       compensation and must equal the real carrier), then one "I Q" line per sample, signed int16, 20 MS/s:
       `pre` samples before the packet, the packet, `post` samples after it
level  every packet is scaled to RMS rms_target (7500 = the tx_intf level of graduation-fpga tx_iq.bin, which
       pynq_rx_iq.py gives to rx_intf with bb_gain 0), clipped to int16
detect 16-sample moving power above the noise floor + thresh_db; a packet ends after 100 quiet samples
output outdir/<date>_<time>/pkt_0000.txt ... (one folder per run, ready for 09_rx_batch.sh)
       + rx_iq.bin in the same folder: all packets as int16 I, Q interleaved, 20 MS/s, 400 zero samples between
         packets = the input of the FPGA receiver script (graduation-fpga pynq_rx_iq.py / rx_iq_dma_in)
"""
import os
import time

import numpy as np
from gnuradio import gr

QUIET = 100


class blk(gr.sync_block):
    """OpenWiFi IQ Sink: cuts the packets and writes openofdm_rx input files"""

    def __init__(self, outdir="received", fc_mhz=2412, thresh_db=10.0, pre=100, post=600, min_len=400,
                 max_len=30000, rms_target=7500.0, samp_rate=20e6):
        gr.sync_block.__init__(self, name="OpenWiFi IQ Sink", in_sig=[np.complex64], out_sig=None)
        self.outdir, self.fc_mhz, self.thresh_db, self.pre, self.post = outdir, fc_mhz, thresh_db, pre, post
        self.min_len, self.max_len, self.rms_target, self.samp_rate = min_len, max_len, rms_target, samp_rate
        self.reset()

    def reset(self):
        self.hist = np.zeros(0, np.complex64)
        self.mav = np.zeros(0, np.float32)
        self.h0 = 0                      # absolute sample number of hist[0]
        self.ptail = np.zeros(15, np.float32)
        self.floor, self.start_at, self.pos = None, None, 0
        self.count, self.snrs, self.run_dir, self.dropped, self.bin = 0, [], None, 0, None

    def start(self):
        self.reset()
        return True

    def work(self, input_items, output_items):
        x = input_items[0]
        p = (x.real * x.real + x.imag * x.imag).astype(np.float32)
        c = np.concatenate([self.ptail, p])
        self.ptail = c[-15:]
        cs = np.concatenate([[0.0], np.cumsum(c, dtype=np.float64)])
        self.hist = np.concatenate([self.hist, x])
        self.mav = np.concatenate([self.mav, ((cs[16:] - cs[:-16]) / 16.0).astype(np.float32)])
        if self.floor is None:
            if len(self.mav) < 4000:
                return len(x)
            self.floor = max(float(np.percentile(self.mav, 20)), 1e-20)
        self.process()
        keep = (self.start_at if self.start_at is not None else self.pos) - self.pre - 32
        if keep > self.h0:
            self.hist, self.mav, self.h0 = self.hist[keep - self.h0:], self.mav[keep - self.h0:], keep
        return len(x)

    def process(self):
        while True:
            thr = self.floor * 10 ** (self.thresh_db / 10.0)
            if self.start_at is None:
                seg = self.mav[self.pos - self.h0:]
                hot = np.flatnonzero(seg > thr)
                idle = seg if len(hot) == 0 else seg[:hot[0]]
                if len(idle) >= 2000:            # follow the noise floor while nothing is received
                    self.floor = max(0.9 * self.floor + 0.1 * float(np.median(idle)), 1e-20)
                if len(hot) == 0:
                    self.pos = self.h0 + len(self.mav)
                    return
                self.start_at = self.pos + int(hot[0])
            seg = self.mav[self.start_at - self.h0:]
            quiet = (seg[:self.max_len + QUIET] < thr / 2).astype(np.int32)
            run = np.flatnonzero(np.convolve(quiet, np.ones(QUIET, np.int32), "valid") == QUIET) \
                if len(quiet) >= QUIET else []
            if len(run) == 0:
                if len(seg) > self.max_len:      # no end within max_len: interference, or a wrong floor
                    self.dropped += 1
                    self.floor = max(float(np.median(seg[:self.max_len])), 1e-20)
                    self.start_at, self.pos = None, self.start_at + self.max_len
                    continue
                return
            end = self.start_at + int(run[0])
            if self.h0 + len(self.hist) < end + self.post:
                return                           # wait for the samples after the packet
            if end - self.start_at >= self.min_len:
                self.write(self.start_at, end)
            self.start_at, self.pos = None, end

    def write(self, s, e):
        a, b = s - self.pre, e + self.post
        seg = self.hist[max(a, self.h0) - self.h0:b - self.h0]
        if a < self.h0:
            seg = np.concatenate([np.zeros(self.h0 - a, np.complex64), seg])
        pw = float(np.mean(np.abs(self.hist[s - self.h0:e - self.h0]) ** 2))
        snr = 10 * np.log10(max(pw - self.floor, 1e-20) / self.floor)
        y = seg * (self.rms_target / np.sqrt(pw))
        iq = np.clip(np.round(np.c_[y.real, y.imag]), -32768, 32767).astype(np.int32)
        if self.run_dir is None:
            self.run_dir = os.path.join(os.path.expanduser(self.outdir), time.strftime("%Y%m%d_%H%M%S"))
            os.makedirs(self.run_dir, exist_ok=True)
            self.bin = open(os.path.join(self.run_dir, "rx_iq.bin"), "wb")
        name = os.path.join(self.run_dir, "pkt_%04d.txt" % self.count)
        with open(name, "w") as f:
            f.write("0 0 0 0 0 0 0 %d 1\n" % int(self.fc_mhz))
            np.savetxt(f, iq, fmt="%d")
        self.bin.write(iq.astype("<i2").tobytes() + bytes(4 * 400))
        self.bin.flush()
        self.count += 1
        self.snrs.append(snr)
        print("\nOW IQ SINK: pkt_%04d  %d samples (%.0f us)  SNR %.1f dB  clipped %d -> %s" % (
            self.count - 1, e - s, (e - s) / self.samp_rate * 1e6, snr, int(np.sum(np.abs(iq) >= 32767)), name), flush=True)

    def stop(self):
        if self.bin:
            self.bin.close()
            self.bin = None
        if self.count:
            print("\nOW IQ SINK: %d packets in %s, SNR median %.1f dB (min %.1f, max %.1f)%s" % (
                self.count, self.run_dir, float(np.median(self.snrs)), min(self.snrs), max(self.snrs),
                ", %d too long and dropped" % self.dropped if self.dropped else ""), flush=True)
        else:
            print("\nOW IQ SINK: no packet found", flush=True)
        return True
