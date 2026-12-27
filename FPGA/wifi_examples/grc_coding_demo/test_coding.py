#!/usr/bin/env python3
"""Checks that the visible-coding PHY (wifi_phy_coded) is identical to the original (grc_arq/wifi_phy_hier):
  1. TX: same PSDUs in -> exactly the same samples out, for all 8 encodings
  2. RX: same noisy samples in -> the same frames decoded (and the original TX is decoded by the coded RX)
Both hier blocks are compiled into ./build first (nothing is installed). Run: python3 test_coding.py
"""
import os, subprocess, sys, time, zlib
import numpy as np, pmt

HERE = os.path.dirname(os.path.abspath(__file__)); B = os.path.join(HERE, "build")
os.makedirs(B, exist_ok=True)
for g in (os.path.join(HERE, "wifi_phy_coded.grc"), os.path.join(HERE, "..", "grc_arq", "wifi_phy_hier.grc")):
    r = subprocess.run(["grcc", "-o", B, g], capture_output=True, text=True)
    if r.returncode: sys.exit(r.stdout + r.stderr)
sys.path.insert(0, B)
from gnuradio import gr, blocks, analog
import ieee802_11
from wifi_phy_hier import wifi_phy_hier
from wifi_phy_coded import wifi_phy_coded

NAMES = ("BPSK 1/2", "BPSK 3/4", "QPSK 1/2", "QPSK 3/4", "16QAM 1/2", "16QAM 3/4", "64QAM 2/3", "64QAM 3/4")
rng = np.random.default_rng(7)


def psdu(n):
    body = rng.integers(0, 256, n, dtype=np.uint8).tobytes()
    return body + zlib.crc32(body).to_bytes(4, "little")


def tx(cls, enc, frames):
    tb = gr.top_block(); phy = cls(encoding=ieee802_11.Encoding(enc))
    snk = blocks.vector_sink_c(); tb.connect(blocks.null_source(gr.sizeof_gr_complex), blocks.head(gr.sizeof_gr_complex, 1), phy, snk)
    tb.start()
    port = phy.ieee802_11_mapper_0 if hasattr(phy, "ieee802_11_mapper_0") else phy.tx1_scrambler
    for f in frames:
        port.to_basic_block()._post(pmt.intern("in"), pmt.cons(pmt.PMT_NIL, pmt.init_u8vector(len(f), list(f))))
        time.sleep(0.05)
    time.sleep(0.6); tb.stop(); tb.wait()
    return np.array(snk.data(), np.complex64)


def rx(cls, samples):
    tb = gr.top_block(); phy = cls(encoding=ieee802_11.Encoding(0))
    dbg = blocks.message_debug()
    tb.connect(blocks.vector_source_c(samples.tolist()), phy, blocks.null_sink(gr.sizeof_gr_complex))
    tb.msg_connect(phy, "mac_out", dbg, "store")
    tb.start(); time.sleep(1.0 + len(samples) / 2e6); tb.stop(); tb.wait()   # the TX half never ends by itself
    return [bytes(pmt.u8vector_elements(pmt.cdr(dbg.get_message(i)))) for i in range(dbg.num_messages())]


ok = True
sys.stdout.reconfigure(line_buffering=True)
print("1) TX: original WiFi Mapper vs visible coding blocks")
for enc in range(8):
    frames = [psdu(n) for n in (40, 500, 1474)]
    a, b = tx(wifi_phy_hier, enc, frames), tx(wifi_phy_coded, enc, frames)
    same = len(a) == len(b) and len(a) > 0 and np.array_equal(a, b)
    ok &= same
    print(f"   {NAMES[enc]:10s} samples {len(a):7d} / {len(b):7d}  {'IDENTICAL' if same else 'DIFFERENT'}")

print("2) RX: frames decoded from noisy samples (10 frames per encoding)")
for enc, snr in ((0, 6), (2, 10), (5, 20), (7, 26)):
    frames = [psdu(int(n)) for n in rng.integers(50, 1474, 10)]
    gap = np.zeros(1000, np.complex64)              # like Packet Pad2 in the real link (100 before, 1000 after)
    s = np.concatenate([gap] + [np.concatenate([tx(wifi_phy_hier, enc, [f]), gap]) for f in frames] + [gap])
    p = np.mean(np.abs(s[np.abs(s) > 0]) ** 2)
    s = s * np.exp(2j * np.pi * 2e3 / 10e6 * np.arange(len(s)))
    s = (s + np.sqrt(p / 10 ** (snr / 10) / 2) * (rng.standard_normal(len(s)) + 1j * rng.standard_normal(len(s)))).astype(np.complex64)
    want = [f[:-4] for f in frames]
    got_o, got_c = rx(wifi_phy_hier, s), rx(wifi_phy_coded, s)
    good_o, good_c = sum(g in want for g in got_o), sum(g in want for g in got_c)
    ok &= good_c >= good_o and all(g in want for g in got_c)
    print(f"   {NAMES[enc]:10s} SNR {snr:2d} dB: original decoded {good_o}/10, visible-coding RX decoded {good_c}/10")
print("RESULT:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
