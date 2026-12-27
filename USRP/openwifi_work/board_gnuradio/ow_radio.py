# -*- coding: utf-8 -*-
"""GNU Radio + UHD helpers that work on GNU Radio 3.7 (Python 2.7) up to 3.10 (Python 3), no GUI, no GRC."""
from __future__ import division, print_function

import time

import numpy as np
import pmt
from gnuradio import gr, uhd

from ow_common import SAMP_RATE, say, to_complex


def versions():
    v = {"gnuradio": gr.version()}
    try:
        v["uhd"] = uhd.get_version_string()
    except Exception:  # noqa: BLE001 - old gr-uhd
        v["uhd"] = "?"
    return v


def dev_args(addr, extra=""):
    a = "addr=%s" % addr
    return a + ("," + extra if extra else "")


def tune(freq_hz, lo_offset_hz):
    return uhd.tune_request(freq_hz, lo_offset_hz) if lo_offset_hz else uhd.tune_request(freq_hz)


def set_gain(dev, norm):
    """normalized gain 0..1 (set_normalized_gain is missing in some old gr-uhd builds)"""
    try:
        dev.set_normalized_gain(norm, 0)
    except AttributeError:
        r = dev.get_gain_range(0)
        dev.set_gain(r.start() + norm * (r.stop() - r.start()), 0)
    return dev.get_gain(0)


def usrp_sink(addr, freq_hz, gain_norm, lo_offset_hz=0.0, antenna="TX/RX", extra=""):
    s = uhd.usrp_sink(dev_args(addr, extra), uhd.stream_args(cpu_format="fc32", otw_format="sc16", channels=[0]),
                      "packet_len")
    s.set_samp_rate(SAMP_RATE)
    s.set_center_freq(tune(freq_hz, lo_offset_hz), 0)
    s.set_antenna(antenna, 0)
    g = set_gain(s, gain_norm)
    say("USRP TX %s: %.3f MHz, %.1f Msps (asked %.1f), gain %.1f dB (normalized %.2f), antenna %s" % (
        addr, s.get_center_freq(0) / 1e6, s.get_samp_rate() / 1e6, SAMP_RATE / 1e6, g, gain_norm, s.get_antenna(0)))
    return s


def usrp_source_sc16(addr, freq_hz, gain_norm, lo_offset_hz=0.0, antenna="TX/RX", otw="sc16", extra=""):
    """sc16 on the CPU side: no float conversion (the ARM cannot spare it at 20 Msps)"""
    s = uhd.usrp_source(dev_args(addr, extra), uhd.stream_args(cpu_format="sc16", otw_format=otw, channels=[0]))
    s.set_samp_rate(SAMP_RATE)
    s.set_center_freq(tune(freq_hz, lo_offset_hz), 0)
    s.set_antenna(antenna, 0)
    g = set_gain(s, gain_norm)
    say("USRP RX %s: %.3f MHz, %.1f Msps (asked %.1f), gain %.1f dB (normalized %.2f), antenna %s, wire %s" % (
        addr, s.get_center_freq(0) / 1e6, s.get_samp_rate() / 1e6, SAMP_RATE / 1e6, g, gain_norm, s.get_antenna(0), otw))
    return s


class BurstSource(gr.sync_block):
    """Sends the packets as USRP bursts: pad_front zeros + packet + pad_tail zeros, packet_len tag, and a tx_time
    tag (packets at least interval_s apart, first one delay_s after start), so the TX is off between packets and
    no underflow happens inside a packet. Time base: the USRP time is set to 0 when the flowgraph starts (t_ref).
    With fill_gaps (simulation only, no USRP) zeros are sent between the bursts instead of waiting."""

    def __init__(self, packets, tx_scale=1.0, pad_front=100, pad_tail=1000, interval_s=0.002, delay_s=0.5,
                 repeat=1, fill_gaps=False, lead=0):
        gr.sync_block.__init__(self, name="OW Burst Source", in_sig=None, out_sig=[np.complex64])
        self.bursts = [np.concatenate([np.zeros(pad_front, np.complex64), to_complex(p, tx_scale),
                                       np.zeros(pad_tail, np.complex64)]) for p in packets]
        self.interval, self.delay, self.repeat, self.fill_gaps, self.lead = interval_s, delay_s, repeat, fill_gaps, lead
        self.gap = int(round(interval_s * SAMP_RATE))
        self.k, self.off, self.copies, self.done, self.sent = 0, 0, 0, False, 0
        self.t_ref, self.next_t, self.last_end = None, 0.0, 0.0
        self.lead_left = lead

    def item(self):
        b = self.bursts[self.k]
        fill = max(0, self.gap - len(b)) if self.fill_gaps else 0
        return b, fill

    def work(self, input_items, output_items):
        out = output_items[0]
        n = 0
        if self.lead_left:
            m = min(self.lead_left, len(out))
            out[:m] = 0
            self.lead_left -= m
            return m
        while n < len(out) and not self.done:
            b, fill = self.item()
            if self.off == 0:
                pos = self.nitems_written(0) + n
                self.add_item_tag(0, pos, pmt.intern("packet_len"), pmt.from_long(len(b)))
                if not self.fill_gaps:
                    if self.t_ref is None:
                        self.t_ref = time.time()
                    at = max(time.time() - self.t_ref + self.delay, self.next_t)
                    self.next_t = at + max(self.interval, len(b) / SAMP_RATE + 0.0002)
                    self.last_end = at + len(b) / SAMP_RATE
                    full = int(at)
                    self.add_item_tag(0, pos, pmt.intern("tx_time"),
                                      pmt.make_tuple(pmt.from_uint64(full), pmt.from_double(at - full)))
            if self.off < len(b):
                m = min(len(b) - self.off, len(out) - n)
                out[n:n + m] = b[self.off:self.off + m]
            else:
                m = min(len(b) + fill - self.off, len(out) - n)
                out[n:n + m] = 0
            n += m
            self.off += m
            if self.off == len(b) + fill:
                self.off, self.k, self.sent = 0, self.k + 1, self.sent + 1
                if self.k == len(self.bursts):
                    self.k, self.copies = 0, self.copies + 1
                    if self.repeat and self.copies >= self.repeat:
                        self.done = True
        if n:
            return n
        if self.fill_gaps:
            return -1                    # simulation: end of the flowgraph
        time.sleep(0.02)                 # USRP: keep running until the main program stops it
        return 0
