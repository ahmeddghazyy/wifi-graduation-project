#!/usr/bin/env python3
"""Builds the GNU Radio part that replaces the missing AD9361 RF board (FMCOMMS2) between two openwifi FPGAs.

  ow_tx.grc        openofdm_tx IQ -> USRP (TX laptop, 192.168.10.101)
  ow_rx.grc        USRP (RX laptop, 192.168.10.100) -> openofdm_rx IQ files
  ow_loop_sim.grc  the same source and sink with a simulated channel instead of the two USRPs (test, no radio)

Interface = the openwifi baseband, unchanged (checked in the Verilog):
  * 20 MS/s complex, signed int16 I and Q         openofdm_tx result_i/result_q, openofdm_rx sample_in (IQ_DATA_WIDTH 16)
  * openofdm_rx works at Fs = 20 MHz only         rot_after_fft.v:39
  * Fc_in_MHz (SFO compensation) must equal the real carrier: written in the first line of every RX file
    graduation-fpga (medhatz1/openwifi-hw, branch medhat-work, stage 5) sets it through xpu slv_reg4[15:0] = 2412
  * level = the tx_intf output that graduation-fpga pynq_tx_image.py captures with side_ch (tx_iq.bin):
    openofdm_tx * bb_gain 250 >> 7 (tx_iq_intf.v; checked: 3096/3096 samples equal to stage5 ref_txintf_1052.txt)
    TX: float = int16 / 32768 * tx_scale (tx_scale 1.0: peak ~0.57, RMS ~0.23)
    RX: each packet scaled to RMS 7500 = that same level, which pynq_rx_iq.py feeds to rx_intf with bb_gain 0
  * one USRP burst per packet: the TX is off between packets, like openwifi's xpu spi_module that switches
    the AD9361 TX LO off when tx_chain_on goes low (xpu/src/spi.v)
Run:  python3 build_ow_grc.py      (reads the two old flowgraphs in this folder only as templates)
"""
import copy
import os

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
W = "/home/ahmed/openwifi_work"

SOURCE = '''"""Sends openofdm_tx output files, one USRP burst per packet.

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
            print("\\nOW IQ SOURCE: no file matches %s" % self.files, flush=True)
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
        print("\\nOW IQ SOURCE: %d packets from %d file(s) %s, peak %.3f, RMS %.3f (float, 1.0 = USRP full scale)" % (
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
                        print("\\nOW IQ SOURCE: done, %d copies of %d packets" % (
                            self.copies, len(self.items) - bool(self.lead_samples)), flush=True)
        if n:
            return n
        if self.stop_when_done:
            return -1                                      # end of the flowgraph (simulation)
        time.sleep(0.05)                                   # USRP: keep the flowgraph open, the radio may still be sending
        return 0
'''

TIMER = '''"""Gives every burst a transmit time in the future (needs Sync = PC Clock in the USRP Sink):
the USRP has the whole packet before it starts, so no underflow "U" inside a packet, and packets start
at least interval_ms apart. Same idea as the Burst Timer of grc_5ghz, which fixed its underflows."""
import time

import numpy as np
import pmt
from gnuradio import gr


class blk(gr.sync_block):
    """Burst Timer: adds a tx_time tag to every burst"""

    def __init__(self, delay=0.1, interval_ms=2.0, samp_rate=20e6):
        gr.sync_block.__init__(self, name="Burst Timer", in_sig=[np.complex64], out_sig=[np.complex64])
        self.delay, self.interval, self.samp_rate = delay, interval_ms * 1e-3, samp_rate
        self._next = 0.0

    def work(self, input_items, output_items):
        n = len(output_items[0])
        output_items[0][:] = input_items[0][:n]
        for t in self.get_tags_in_window(0, 0, n, pmt.intern("packet_len")):
            at = max(time.time() + self.delay, self._next)
            self._next = at + max(self.interval, pmt.to_long(t.value) / float(self.samp_rate) + 0.0002)
            full = int(at)
            self.add_item_tag(0, t.offset, pmt.intern("tx_time"),
                              pmt.make_tuple(pmt.from_uint64(full), pmt.from_double(at - full)))
        return n
'''

SINK = '''"""Finds every packet in the received stream and writes it in the openofdm_rx input format.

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
            run = np.flatnonzero(np.convolve(quiet, np.ones(QUIET, np.int32), "valid") == QUIET) \\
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
            f.write("0 0 0 0 0 0 0 %d 1\\n" % int(self.fc_mhz))
            np.savetxt(f, iq, fmt="%d")
        self.bin.write(iq.astype("<i2").tobytes() + bytes(4 * 400))
        self.bin.flush()
        self.count += 1
        self.snrs.append(snr)
        print("\\nOW IQ SINK: pkt_%04d  %d samples (%.0f us)  SNR %.1f dB  clipped %d -> %s" % (
            self.count - 1, e - s, (e - s) / self.samp_rate * 1e6, snr, int(np.sum(np.abs(iq) >= 32767)), name), flush=True)

    def stop(self):
        if self.bin:
            self.bin.close()
            self.bin = None
        if self.count:
            print("\\nOW IQ SINK: %d packets in %s, SNR median %.1f dB (min %.1f, max %.1f)%s" % (
                self.count, self.run_dir, float(np.median(self.snrs)), min(self.snrs), max(self.snrs),
                ", %d too long and dropped" % self.dropped if self.dropped else ""), flush=True)
        else:
            print("\\nOW IQ SINK: no packet found", flush=True)
        return True
'''


def epy(name, code, params, n_in, n_out, coord, label, doc):
    cache = repr((label, "blk", [(k, repr(v)) for k, v in params.items()],
                  [(str(i), "complex", 1) for i in range(n_in)], [(str(i), "complex", 1) for i in range(n_out)], doc, []))
    q = {"_source_code": code, "_io_cache": cache, "affinity": "", "alias": "", "comment": "", "maxoutbuf": "0",
         "minoutbuf": "0"}
    q.update({k: repr(v) for k, v in params.items()})
    return blk(name, "epy_block", q, coord)


def blk(name, kind, params, coord):
    return {"name": name, "id": kind, "parameters": params,
            "states": {"bus_sink": False, "bus_source": False, "bus_structure": None, "coordinate": coord,
                       "rotation": 0, "state": "enabled"}}


def var(name, value, coord):
    return blk(name, "variable", {"comment": "", "value": value}, coord)


def param(name, label, kind, value, coord):
    return blk(name, "parameter", {"alias": "", "comment": "", "hide": "none", "label": label, "short_id": "",
                                   "type": kind, "value": value}, coord)


def live(b, **kw):
    """parameters written as GRC expressions (variables), not as fixed Python values"""
    b["parameters"].update(kw)
    return b


def template(fn, kind):
    d = yaml.safe_load(open(os.path.join(HERE, fn)))
    return copy.deepcopy(next(b for b in d["blocks"] if b["id"] == kind)), d


def options(d, fid, title, gui):
    o = copy.deepcopy(d["options"])
    o["parameters"].update(id=fid, title=title, generate_options="qt_gui" if gui else "no_gui",
                           run_options="prompt" if gui else "run", author="openwifi_work", description=title)
    return o


def save(blocks, conns, opts, fn):
    d = {"options": opts, "blocks": blocks, "connections": conns,
         "metadata": {"file_format": 1, "grc_version": "3.10.9.2"}}
    with open(os.path.join(HERE, fn), "w") as f:
        yaml.safe_dump(d, f, default_flow_style=None, sort_keys=False, width=10 ** 6)
    print("wrote", fn)


SRC_DOC = "OpenWiFi IQ Source: openofdm_tx IQ files -> bursts"
SINK_DOC = "OpenWiFi IQ Sink: cuts the packets and writes openofdm_rx input files"
IMG = W + "/results/image_mcs7_sgi_snr30/tx/iq/tx_*.txt"   # HT MCS7 short GI (graduation-fpga spec)

usrp_sink, d_tx = template("verilog_tx_to_usrp.grc", "uhd_usrp_sink")
usrp_src, d_rx = template("usrp_rx_to_file.grc", "uhd_usrp_source")
freq_sink, _ = template("usrp_rx_to_file.grc", "qtgui_freq_sink_x")
time_sink, _ = template("verilog_tx_to_usrp.grc", "qtgui_time_sink_x")
common = [var("samp_rate", "20e6", [8, 100]), var("fc_mhz", "2412", [8, 170]), var("freq", "fc_mhz * 1e6", [8, 240])]

# ---- TX laptop
usrp_sink["parameters"].update(dev_addr="addr=192.168.10.101", samp_rate="samp_rate", len_tag_name="packet_len",
                               sync="pc_clock", type="fc32", ant0='"TX/RX"', gain0="tx_gain", gain_type0="normalized",
                               center_freq0="uhd.tune_request(freq, rf_freq=freq - lo_offset, "
                                            "rf_freq_policy=uhd.tune_request.POLICY_MANUAL)")
usrp_sink["name"] = "usrp_sink"
usrp_sink["states"]["coordinate"] = [760, 300]
time_sink["name"] = "tx_view"
time_sink["states"]["coordinate"] = [760, 440]
blocks = common + [
    var("tx_gain", "0.7", [8, 310]), var("tx_scale", "1.0", [8, 380]), var("lo_offset", "0", [8, 450]),
    var("interval_ms", "2.0", [8, 520]), var("files", repr(IMG), [8, 590]),
    live(epy("ow_source", SOURCE, dict(files=IMG, fmt="auto", tx_scale=1.0, txt_bb_gain=250, pad_front=100, pad_tail=1000, repeat=1, max_packets=0,
                                       fill_gaps=False, interval_ms=2.0, lead_samples=0, samp_rate=20e6,
                                       stop_when_done=False), 0, 1, [240, 300], "OpenWiFi IQ Source", SRC_DOC),
         files="files", tx_scale="tx_scale", interval_ms="interval_ms", samp_rate="samp_rate"),
    live(epy("burst_timer", TIMER, dict(delay=0.1, interval_ms=2.0, samp_rate=20e6), 1, 1, [520, 300], "Burst Timer",
             "Burst Timer: adds a tx_time tag to every burst"), interval_ms="interval_ms", samp_rate="samp_rate"),
    usrp_sink, time_sink]
save(blocks, [["ow_source", "0", "burst_timer", "0"], ["burst_timer", "0", "usrp_sink", "0"],
              ["burst_timer", "0", "tx_view", "0"]], options(d_tx, "ow_tx", "openwifi IQ -> USRP (TX)", True), "ow_tx.grc")

# ---- RX laptop
usrp_src["parameters"].update(dev_addr="addr=192.168.10.100", samp_rate="samp_rate", sync="pc_clock", type="fc32",
                              ant0='"TX/RX"', gain0="rx_gain", gain_type0="normalized",
                              center_freq0="uhd.tune_request(freq, rf_freq=freq - lo_offset, "
                                           "rf_freq_policy=uhd.tune_request.POLICY_MANUAL)")
usrp_src["name"] = "usrp_source"
usrp_src["states"]["coordinate"] = [240, 300]
freq_sink["name"] = "spectrum"
freq_sink["states"]["coordinate"] = [560, 440]
out = W + "/results/air"
blocks = common + [
    var("rx_gain", "0.8", [8, 310]), var("lo_offset", "0", [8, 380]), var("thresh_db", "10", [8, 450]),
    usrp_src, freq_sink,
    live(epy("ow_sink", SINK, dict(outdir=out, fc_mhz=2412, thresh_db=10.0, pre=100, post=600, min_len=400,
                                   max_len=30000, rms_target=7500.0, samp_rate=20e6), 1, 0, [560, 300],
             "OpenWiFi IQ Sink", SINK_DOC), fc_mhz="fc_mhz", thresh_db="thresh_db", samp_rate="samp_rate")]
save(blocks, [["usrp_source", "0", "ow_sink", "0"], ["usrp_source", "0", "spectrum", "0"]],
     options(d_rx, "ow_rx", "USRP -> openwifi IQ files (RX)", True), "ow_rx.grc")

# ---- simulation: same source and sink, a channel instead of the USRPs
chan = blk("channel", "channels_channel_model", {
    "affinity": "", "alias": "", "block_tags": "False", "comment": "", "maxoutbuf": "0", "minoutbuf": "0",
    "noise_voltage": "tx_scale * 7478 / 32768 * 10 ** (-snr_db / 20)",      # tx_intf RMS is about 7478
    "freq_offset": "cfo_hz / samp_rate",
    "epsilon": "1 + cfo_hz / (fc_mhz * 1e6)",           # one clock per USRP: SFO in ppm = CFO / carrier
    "taps": "[1.0 + 0j]", "seed": "1"}, [520, 300])
blocks = common + [
    var("tx_scale", "1.0", [8, 310]),
    param("snr_db", "SNR (dB)", "eng_float", "25", [180, 20]), param("cfo_hz", "CFO (Hz)", "eng_float", "3000", [330, 20]),
    param("files", "openofdm_tx IQ files", "str", repr(IMG), [480, 20]),
    param("outdir", "output folder", "str", repr(W + "/results/gnuradio_sim"), [680, 20]),
    param("max_packets", "packets (0 = all)", "intx", "0", [880, 20]),
    live(epy("ow_source", SOURCE, dict(files=IMG, fmt="auto", tx_scale=1.0, txt_bb_gain=250, pad_front=100, pad_tail=1000, repeat=1, max_packets=0,
                                       fill_gaps=True, interval_ms=2.0, lead_samples=20000, samp_rate=20e6,
                                       stop_when_done=True), 0, 1, [240, 300], "OpenWiFi IQ Source", SRC_DOC),
         files="files", tx_scale="tx_scale", max_packets="max_packets", samp_rate="samp_rate"),
    chan,
    live(epy("ow_sink", SINK, dict(outdir=W + "/results/gnuradio_sim", fc_mhz=2412, thresh_db=10.0, pre=100, post=600,
                                   min_len=400, max_len=30000, rms_target=7500.0, samp_rate=20e6), 1, 0, [760, 300],
             "OpenWiFi IQ Sink", SINK_DOC), outdir="outdir", fc_mhz="fc_mhz", samp_rate="samp_rate")]
save(blocks, [["ow_source", "0", "channel", "0"], ["channel", "0", "ow_sink", "0"]],
     options(d_rx, "ow_loop_sim", "openwifi IQ through a simulated channel (no USRP)", False), "ow_loop_sim.grc")
