#!/usr/bin/env python3
"""The WiFi receiver used by rx_gain_sweep.py and image_rx_mcs4.py (RX laptop).

Same blocks as wifi_rx.grc, plus three measuring taps:
  Collector  frames from our transmitter that passed the CRC
  FrameTap   every frame whose SIGNAL field decoded (CRC ok or not)
  EvmTap     distance of every equalized data symbol from its 16-QAM point
"""
import math
import time

import numpy as np
import pmt
from gnuradio import blocks, fft, gr, pdu
from gnuradio.fft import window

import ieee802_11
import wifi_common as W

QAM16 = W.ENCODINGS.index("QAM16_3_4")
CSI_REF_DB = 20 * math.log10(64 / math.sqrt(52))   # |H| of a frame with 0 dBFS RMS


def _num(meta, key):
    v = pmt.dict_ref(meta, pmt.intern(key), pmt.PMT_NIL)
    return float("nan") if pmt.is_null(v) else pmt.to_python(v)


def level_dbfs(csi):
    """RMS level of the frame at the ADC, from the channel estimate."""
    return 10 * math.log10(float(np.mean(np.abs(csi) ** 2)) + 1e-20) - CSI_REF_DB


class Collector(gr.basic_block):
    """CRC-correct frames whose source address is our TX.

    frames: list of dicts (t, seq, payload, snr, cfo, beta, level, flat, enc)
    """

    def __init__(self, t0=None):
        gr.basic_block.__init__(self, name="collector", in_sig=None, out_sig=None)
        self.t0 = time.time() if t0 is None else t0
        self.frames = []
        self.others = 0
        self.message_port_register_in(pmt.intern("in"))
        self.set_msg_handler(pmt.intern("in"), self.handle)

    def handle(self, msg):
        now = time.time() - self.t0
        meta, blob = pmt.car(msg), pmt.cdr(msg)
        data = bytes(pmt.u8vector_elements(blob))
        if len(data) <= W.MAC_HDR or ":".join(f"{x:02x}" for x in data[10:16]) != W.OUR_SRC:
            self.others += 1
            return
        csi = np.array(pmt.c32vector_elements(pmt.dict_ref(meta, pmt.intern("csi"), pmt.PMT_NIL)))
        mag = np.abs(csi)
        self.frames.append(dict(
            t=now, seq=(data[22] | data[23] << 8) >> 4, payload=data[W.MAC_HDR:],
            snr=_num(meta, "snr"), cfo=_num(meta, "frequency offset"), beta=_num(meta, "beta"),
            enc=int(_num(meta, "encoding")), level=level_dbfs(csi),
            flat=20 * math.log10(float(mag.max() / max(mag.min(), 1e-12)))))


class FrameTap(gr.sync_block):
    """Frames whose SIGNAL field decoded: (first symbol index, encoding, psdu bytes, snr, cfo, beta, time)."""

    def __init__(self, t0=None):
        gr.sync_block.__init__(self, name="frame_tap", in_sig=[(np.uint8, 48)], out_sig=None)
        self.t0 = time.time() if t0 is None else t0
        self.frames = []

    def work(self, input_items, output_items):
        n = len(input_items[0])
        by_off = {}
        for t in self.get_tags_in_window(0, 0, n):
            by_off.setdefault(t.offset, {})[pmt.symbol_to_string(t.key)] = t.value
        now = time.time() - self.t0
        for off in sorted(by_off):
            d = by_off[off]
            if "frame bytes" in d and "encoding" in d:
                self.frames.append(dict(off=off, enc=int(pmt.to_python(d["encoding"])),
                                        psdu=int(pmt.to_python(d["frame bytes"])),
                                        snr=pmt.to_python(d["snr"]), cfo=pmt.to_python(d["frequency offset"]),
                                        beta=pmt.to_python(d["beta"]), t=now))
        return n


class EvmTap(gr.sync_block):
    """Error power (nearest 16-QAM point, unit signal power) of each data OFDM symbol."""

    def __init__(self, keep=4000):
        gr.sync_block.__init__(self, name="evm_tap", in_sig=[(np.complex64, 48)], out_sig=None)
        self.err, self.count, self.keep = [], 0, keep
        self.last = []          # (index of first symbol, array) of recent symbols, for a constellation picture
        self.last_n = 0

    def work(self, input_items, output_items):
        x = input_items[0]
        y = x * math.sqrt(10)
        i = np.clip(2 * np.floor(y.real / 2) + 1, -3, 3)
        q = np.clip(2 * np.floor(y.imag / 2) + 1, -3, 3)
        self.err.append(np.mean((y.real - i) ** 2 + (y.imag - q) ** 2, axis=1).astype(np.float32) / 10)
        self.last.append((self.count, x.copy()))
        self.last_n += len(x)
        while self.last_n - len(self.last[0][1]) > self.keep:
            self.last_n -= len(self.last.pop(0)[1])
        self.count += len(x)
        return len(x)

    def errors(self):
        return np.concatenate(self.err) if self.err else np.zeros(0, np.float32)


def evm_db(err, f):
    """EVM of one FrameTap/Collector frame in dB, NaN when it is not 16-QAM or incomplete."""
    if f["enc"] not in (QAM16, QAM16 - 1):
        return float("nan")
    n = W.n_symbols(f["psdu"], f["enc"])
    e = err[f["off"]:f["off"] + n]
    return 10 * math.log10(float(np.mean(e)) + 1e-12) if len(e) == n and n else float("nan")


class Receiver:
    """Builds the receiver behind `src` (USRP or file). One decoder per equalizer, taps on the first one."""

    def __init__(self, tb, src, freq=W.FREQ, rate=W.RATE, equalizers="LS", threshold=0.56, taps=True, t0=None):
        window_size, sync_length = 48, 320
        mag2 = blocks.complex_to_mag_squared(1)
        avg_pwr = blocks.moving_average_ff(window_size + 16, 1, 4000, 1)
        delay16 = blocks.delay(gr.sizeof_gr_complex, 16)
        conj = blocks.conjugate_cc()
        mult = blocks.multiply_vcc(1)
        avg_corr = blocks.moving_average_cc(window_size, 1, 4000, 1)
        corr_mag = blocks.complex_to_mag(1)
        divide = blocks.divide_ff(1)
        sync_short = ieee802_11.sync_short(threshold, 2, False, False)
        delay_long = blocks.delay(gr.sizeof_gr_complex, sync_length)
        sync_long = ieee802_11.sync_long(sync_length, False, False)
        s2v = blocks.stream_to_vector(gr.sizeof_gr_complex, 64)
        fft64 = fft.fft_vcc(64, True, window.rectangular(64), True, 1)
        tb.connect(src, mag2, avg_pwr, (divide, 1))
        tb.connect(src, delay16, conj, (mult, 1))
        tb.connect(src, (mult, 0))
        tb.connect(mult, avg_corr, corr_mag, (divide, 0))
        tb.connect(delay16, (sync_short, 0))
        tb.connect(avg_corr, (sync_short, 1))
        tb.connect(divide, (sync_short, 2))
        tb.connect(sync_short, delay_long, (sync_long, 1))
        tb.connect(sync_short, (sync_long, 0))
        tb.connect(sync_long, s2v, fft64)
        self.collector = Collector(t0)
        self.by_eq, self.tap, self.evm = {}, None, None
        keep = []
        for k, name in enumerate(equalizers.upper().split(",")):
            eq = ieee802_11.frame_equalizer(getattr(ieee802_11, name), freq, rate, False, False)
            dec = ieee802_11.decode_mac(False, False)
            tb.connect(fft64, eq, dec)
            col = self.collector if k == 0 else Collector(t0)
            self.by_eq[name] = col
            tb.msg_connect((dec, "out"), (col, "in"))
            keep += [eq, dec, col]
            if k == 0 and taps:
                self.tap, self.evm = FrameTap(t0), EvmTap()
                p2s = pdu.pdu_to_tagged_stream(gr.types.complex_t, "packet_len")
                tb.msg_connect((eq, "symbols"), (p2s, "pdus"))
                tb.connect(p2s, blocks.stream_to_vector(gr.sizeof_gr_complex, 48), self.evm)
                tb.connect(eq, self.tap)
                keep.append(p2s)
        self._keep = keep

    def attach_evm(self, frames=None):
        """Adds 'evm' (dB) to the CRC-correct frames; returns the list of all our-size tap frames with evm."""
        if self.tap is None:
            return []
        err = self.evm.errors()
        taps = list(self.tap.frames)
        index = {}
        for f in taps:
            f["evm"] = evm_db(err, f)
            index[(f["snr"], f["beta"], f["cfo"])] = f
        for g in (self.collector.frames if frames is None else frames):
            m = index.get((g["snr"], g["beta"], g["cfo"]))
            g["evm"] = m["evm"] if m else float("nan")
            g["off"] = m["off"] if m else None
            if m:
                m["crc_ok"] = True
        return taps


def usrp_source(addr, freq, rate, gain, ant="TX/RX", lo_offset=W.RX_LO_OFFSET):
    from gnuradio import uhd
    src = uhd.usrp_source(f"addr={addr}", uhd.stream_args(cpu_format="fc32", args="", channels=[0]))
    src.set_samp_rate(rate)
    src.set_time_now(uhd.time_spec(time.time()), uhd.ALL_MBOARDS)
    if lo_offset:
        src.set_center_freq(uhd.tune_request(freq, rf_freq=freq - lo_offset,
                                             rf_freq_policy=uhd.tune_request.POLICY_MANUAL), 0)
    else:
        src.set_center_freq(uhd.tune_request(freq), 0)
    src.set_antenna(ant, 0)
    src.set_normalized_gain(gain, 0)
    print(f"RX addr={addr} ant={src.get_antenna(0)} freq={src.get_center_freq(0)/1e6:.3f} MHz "
          f"rate={src.get_samp_rate()/1e6:.1f} MS/s gain={src.get_gain(0):.1f} dB (norm {gain}) "
          f"LO {lo_offset/1e6:g} MHz below centre", flush=True)
    return src
