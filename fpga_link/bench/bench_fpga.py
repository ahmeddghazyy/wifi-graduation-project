"""On the board (PYNQ python, root, in /opt/jammy/root/tests): where does the FPGA-side time go? No radio used.
    python3 bench_fpga.py /home/xilinx/jupyter_notebooks/input.png
"""
import sys, time
from pathlib import Path
import numpy as np
import arq, arq_fast

def T(label, t0, extra=""):
    print("%-46s %7.3f s  %s" % (label, time.time() - t0, extra), flush=True)

data = Path(sys.argv[1]).read_bytes()
t = time.time(); f = arq_fast.Fpga(4800); T("load bitstream + init", t)
W = Path("/dev/shm/bench"); W.mkdir(exist_ok=True)
rng = np.random.RandomState(1)
for mcs in (4, 7):
    t = time.time(); n = f.make(data, mcs, W / ("tx%d" % mcs)); T("MCS%d: make IQ for %d packets" % (mcs, n), t, "%.1f ms/packet" % ((time.time() - t) / n * 1e3))
    iq = np.fromfile(str(W / ("tx%d" % mcs) / "tx_iq.bin"), np.int16).reshape(-1, 2)
    rms = float(np.sqrt(np.mean(iq[iq.any(axis=1)].astype(np.float64) ** 2) * 2))
    def dec(x, label):
        x.tofile(str(W / "in.bin"))
        raw = np.memmap(str(W / "in.bin"), np.int16, mode="r").reshape(-1, 2)
        t = time.time(); blocks = list(arq_fast.cut_blocks(str(W / "in.bin"))); tc = time.time() - t
        t = time.time(); good = f.decode(W / "in.bin", lambda g: False); T("  %s: cut+decode" % label, t, "%d/%d good (cut alone %.3f s)" % (len(good), n, tc))
    dec(iq, "clean tx_iq (rms %.0f)" % rms)
    # like a recording: packets every 12000 samples, weaker, with noise between them
    pk = arq.__dict__.get("x") or __import__("ow_tx_headless").load_packets(W / ("tx%d" % mcs) / "tx_iq.bin")
    air = rng.normal(0, 25, (60000 + 12000 * len(pk), 2))
    for i, p in enumerate(pk):
        air[50000 + 12000 * i:50000 + 12000 * i + len(p)] += p * (700.0 / rms)
    air = np.round(air).astype(np.int16)
    dec(air, "recording-like (rms 700, noise 25)")
    # raw path: no cutting, one integer gain, straight into the receiver
    def raw(x, gain, label):
        rx = f.rx
        t = time.time(); good, frames = {}, 0
        f.reset(f.d1); f.c.init_hw(f.mm); f.mm[f.c.RX_INTF].write(4 * 11, 0); f.mm[f.c.XPU].write(4 * 4, (1 << 16) | f.fc)
        y = (x.astype(np.int32) * gain).clip(-32768, 32767).astype(np.int16) if gain != 1 else x
        step, ov = rx.SEG - 8192, 8192
        for s in range(0, len(y), step):
            seg = y[s:s + step + ov]
            f.reset(f.d1); f.dma_rx.start(rx.SLOTS * rx.Slots.MAXLEN)
            f.dma_in.buf[:len(seg) * 8] = rx.iq_to_words(seg); f.dma_in.start(len(seg) * 8); f.dma_in.wait(len(seg) / 20e6 + 1)
            time.sleep(0.002)
            for fr in rx.frames(f.dma_rx):
                d = f.parse(fr); frames += 1
                ch = rx.chunk_of(d["mpdu"], d["len"]) if d["fcs_ok"] else None
                if ch: good[ch[0]] = ch
        T("  %s: RAW feed, no cut" % label, t, "%d/%d good, %d frames, %d samples" % (len(good), n, frames, len(y)))
    raw(iq, 1, "clean tx_iq")
    for g in (10, 5, 20):
        raw(air, g, "recording-like x%d" % g)
