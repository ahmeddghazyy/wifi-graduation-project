#!/usr/bin/env python3
"""Offline checks of the board scripts' logic, on the laptop: no FPGA, no USRP, no GNU Radio needed.
    python3 checks/test_offline.py
1. rx_trigger.Gate: starts saving on our 1.2 ms burst timing, ignores WiFi-like bursts with other timing
2. arq_fast.cut_blocks finds the same packets as ow_rx_headless find_packets (the reference)
3. ACK/NACK text: reply_text -> packets -> parse_reply, for small and large numbers of missing packets
"""
import io, os, sys, time
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
for d in ("fpga", "tests"):
    sys.path.insert(0, os.path.join(HERE, "..", "board", d))
import arq, arq_fast, ow_rx_headless as cutter, pynq_tx
from rx_trigger import Gate

rng, ok = np.random.default_rng(3), True
def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print("  %-4s %s %s" % ("PASS" if cond else "FAIL", name, detail))

def recording(n, starts, length=3900, amp=3000, noise=30):
    x = rng.normal(0, noise, (n, 2))
    for s in starts:
        x[s:s + length] += rng.normal(0, amp, (min(length, n - s), 2))
    return np.clip(x, -32768, 32767).astype(np.int16)

class Mem(io.BytesIO):
    def tofile_target(self): return self
def run_gate(x, chunk=65536, **kw):
    f = open("/dev/shm/_gate_test.bin", "wb")
    g = Gate(f, 500, period=12000, pre=100000, idle=4000000, limit=int(15e6), **kw)
    t = time.time()
    for i in range(0, len(x), chunk):
        g.feed(x[i:i + chunk])
    dt = time.time() - t
    f.close(); os.remove("/dev/shm/_gate_test.bin")
    return g, dt

print("1) trigger (rx_trigger.Gate)")
ours = [400000 + 12000 * k for k in range(120)]
x = recording(2400000, ours)
g, dt = run_gate(x)
check("our transmitter is detected", g.saved > 0, "saved %d samples" % g.saved)
check("all 120 bursts are inside the saved part", g.saved >= len(x) - (ours[0] - 100000) - 70000, "")
print("       laptop speed: %.0f Msps (the board's ARM is far slower)" % (len(x) / dt / 1e6))
wifi = np.cumsum(rng.integers(20000, 200000, 60)) + 100000           # random timing, like other WiFi
g2, _ = run_gate(recording(int(wifi[-1]) + 50000, wifi.tolist()))
check("random WiFi-like bursts do not trigger", g2.saved == 0, "saved %d" % g2.saved)
g3, _ = run_gate(recording(2400000, sorted(ours + (wifi[wifi < 2300000]).tolist())))
check("our bursts are still found with WiFi bursts mixed in", g3.saved > 0, "saved %d" % g3.saved)

print("2) packet cutting (arq_fast.cut_blocks vs ow_rx_headless)")
x = recording(2600000, ours + [1900000 + 12000 * k for k in range(40)])
path = "/dev/shm/_cut_test.bin"; x.tofile(path)
iq = np.memmap(path, np.int16, mode="r").reshape(-1, 2)
floor, ref = cutter.find_packets(iq)
ref_out, _ = cutter.cut(iq, ref, floor)
blocks = list(arq_fast.cut_blocks(path))
got = sum(len(b) for b in blocks)
n_ref, n_got = len(ref), sum(int(round(len(b) / (ref_out.shape[0] / len(ref)))) for b in blocks)
check("same number of packets", n_ref == 160 and abs(got - len(ref_out)) < 160 * 40, "reference %d packets / %d samples, blocks %d samples" % (n_ref, len(ref_out), got))
os.remove(path)

print("3) ACK/NACK text")
def roundtrip(total, have, mcs=4):
    text = arq.reply_text(total, have).ljust(200).encode()
    pk = pynq_tx.make_packets(text, pynq_tx.max_chunk(mcs))
    chunks = {i: (i, len(pk), p[28:]) for i, p in enumerate(pk)}     # what the other side's chunk_of() returns
    return arq.parse_reply(chunks, total), len(text), len(pk)
a, n, k = roundtrip(49, set(range(49)))
check("ACK", a == [], "%d bytes, %d packet" % (n, k))
a, n, k = roundtrip(49, set(range(49)) - {3, 17, 40})
check("NACK 3,17,40", a == [3, 17, 40], "%d bytes, %d packet" % (n, k))
for total in (82, 300, 1000):
    a, n, k = roundtrip(total, set())
    want = list(range(total))[:200]
    check("NACK with all %d packets missing" % total, a is not None and set(a) <= set(range(total)) and a == want[:len(a)],
          "%d bytes in %d packet(s): %d of %d numbers understood" % (n, k, len(a or []), len(want)))
print("RESULT:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
