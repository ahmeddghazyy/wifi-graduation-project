"""RECEIVER, RF side: USRP N210 -> GNU Radio -> raw IQ file -> packets cut out -> rx_iq.bin for pynq_rx.py. No window.

On the RX ZC702 (all files in /opt/jammy/root/tests, which jammy sees as /root/tests):
    in jammy:   python3 ow_rx_headless.py record /dev/shm/rx_raw.bin --addr 192.168.10.101 --seconds 3
                python3 ow_rx_headless.py cut /dev/shm/rx_raw.bin rx_iq.bin
    on PYNQ:    sudo python3 pynq_rx.py rx_iq.bin rx_out --fc 5220
Start "record" first, then the transmitter, so its packets fall inside the recording.

Why two steps: a live Python packet detector (Ahmed's ow_rx) touches every sample, and the board's ARM cannot do that at
20 Msps (it fed only about 3.3 Msps on average when sending, board 2026-12-13). "record" is the least work possible:
UHD int16 samples (cpu_format sc16) go straight into a file, no Python per sample. "cut" then runs offline with no time
limit. Record into RAM (/dev/shm): 20 Msps = 80 MB/s, too fast for the SD card. UHD prints "O" when samples are lost
(overflow); packets hit by a gap fail the FCS check in pynq_rx.py and are dropped there.

cut: finds packets the way Ahmed's ow_rx does (16-sample moving power more than --thresh-db above the noise floor; gaps
shorter than 100 samples do not end a packet), sets every packet to RMS --level (7000 ~ the board's own TX samples, RMS
7463, which decoded 66/66), and writes each one with --pre/--post samples around it and GAP zeros after it: the layout
pynq_rx.py reads (it cuts its DMA transfers at zeros, so no frame is split).
"""
import argparse
import faulthandler
from pathlib import Path

import numpy as np

GAP = 400                 # zero samples after each packet (pynq_rx.py cuts its DMA transfers at zeros)
QUIET = 100               # a packet ends after this many quiet samples
BLOCK = 1 << 20           # samples per step in "cut": memory stays small on the board


def moving_power(iq, block=BLOCK):
    """int16 [n, 2] -> yields (first sample, 16-sample moving power ending at each sample), block by block."""
    tail = np.zeros(15, np.float32)
    for s in range(0, len(iq), block):
        x = np.asarray(iq[s:s + block], np.float32)
        c = np.concatenate([tail, x[:, 0] ** 2 + x[:, 1] ** 2])
        tail = c[-15:]
        cs = np.concatenate([[0.0], np.cumsum(c, dtype=np.float64)])
        yield s, (cs[16:] - cs[:-16]) / 16.0


def find_packets(iq, thresh_db=10.0, min_len=400, block=BLOCK):
    """-> (noise floor, [(start, end)]): runs of power above floor + thresh_db, joined over gaps < QUIET, >= min_len."""
    floor = max(float(np.median([np.percentile(m, 20) for _, m in moving_power(iq, block)])), 1.0)
    thr = floor * 10 ** (thresh_db / 10.0)
    runs = []
    for s, m in moving_power(iq, block):
        e = np.flatnonzero(np.diff(np.concatenate([[0], (m > thr).astype(np.int8), [0]])))
        for a, b in zip(e[::2], e[1::2]):
            if runs and s + a - runs[-1][1] < QUIET:
                runs[-1][1] = s + b                  # same packet: short dip, or it crosses a block edge
            else:
                runs.append([s + a, s + b])
    return floor, [(a, b) for a, b in runs if b - a >= min_len]


def cut(iq, packets, floor, level=7000.0, pre=100, post=100):
    """-> (rx_iq int16 [n, 2], rows of (start, samples, snr_db, clipped)): each packet scaled to RMS level, GAP zeros after."""
    out, rows, z = [], [], np.zeros((GAP, 2), np.int16)
    for a, b in packets:
        pw = float(np.mean(np.asarray(iq[a:b], np.float64) ** 2) * 2)          # mean |I + jQ|^2
        seg = np.asarray(iq[max(a - pre, 0):min(b + post, len(iq))], np.float64) * (level / np.sqrt(pw))
        clipped = int(np.sum(np.abs(seg) > 32767))
        out += [np.clip(np.round(seg), -32768, 32767).astype(np.int16), z]
        rows.append((a, b - a, 10 * np.log10(max(pw - floor, 1e-20) / floor), clipped))
    return (np.concatenate(out) if out else np.zeros((0, 2), np.int16)), rows


def record(a):
    """USRP -> file of int16 I,Q, a.seconds long. C++ blocks only: nothing in Python touches the samples."""
    from gnuradio import blocks, gr, uhd

    src = uhd.usrp_source("addr=" + a.addr, uhd.stream_args(cpu_format="sc16", otw_format=a.otw, channels=[0]))
    src.set_samp_rate(a.rate)
    if abs(src.get_samp_rate() - a.rate) > 1:
        print("WARNING: USRP runs at %.3f Msps, not %.3f" % (src.get_samp_rate() / 1e6, a.rate / 1e6))
    src.set_center_freq(a.freq, 0)
    src.set_normalized_gain(a.gain, 0)
    src.set_antenna(a.antenna, 0)
    n = int(a.seconds * a.rate)
    head = blocks.head(gr.sizeof_short * 2, n)
    sink = blocks.file_sink(gr.sizeof_short * 2, a.out, False)
    tb = gr.top_block()
    tb.connect(src, head, sink)
    print("recording %.1f s (%d MB) from USRP %s at %.1f MHz, %.0f Msps, gain %.1f dB: start the transmitter now"
          % (a.seconds, n * 4 // 10 ** 6, a.addr, a.freq / 1e6, a.rate / 1e6, src.get_gain(0)), flush=True)
    tb.run()
    print("wrote", a.out)


def main():
    faulthandler.enable()          # a crash inside GNU Radio prints the Python line it came from
    ap = argparse.ArgumentParser(description="USRP -> raw IQ file (record), raw file -> rx_iq.bin for pynq_rx.py (cut)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record", help="USRP -> raw int16 I,Q file (needs GNU Radio + UHD: run in jammy)")
    r.add_argument("out", help="raw file; put it in RAM: /dev/shm/rx_raw.bin")
    r.add_argument("--addr", required=True, help="RX USRP address (check with uhd_find_devices)")
    r.add_argument("--freq", type=float, default=5220e6, help="carrier Hz, same as the transmitter (default 5220e6)")
    r.add_argument("--rate", type=float, default=20e6, help="samples/s, same as the transmitter (default 20e6)")
    r.add_argument("--gain", type=float, default=0.8, help="USRP normalized RX gain 0..1 (Ahmed's ow_rx: 0.8)")
    r.add_argument("--antenna", default="TX/RX", help="USRP RX port (Ahmed's ow_rx: TX/RX)")
    r.add_argument("--seconds", type=float, default=3.0, help="recording length")
    r.add_argument("--otw", default="sc16", choices=("sc16", "sc8"), help="Ethernet sample format; sc8 = half the load")
    k = sub.add_parser("cut", help="raw file -> rx_iq.bin + rx_cut.csv (numpy only)")
    k.add_argument("raw", help="file from 'record'")
    k.add_argument("out", nargs="?", default="rx_iq.bin", help="pynq_rx.py input (default rx_iq.bin)")
    k.add_argument("--thresh-db", type=float, default=10.0, help="packet = power this far above the noise floor")
    k.add_argument("--min-len", type=int, default=400, help="shorter bursts are ignored (samples)")
    k.add_argument("--level", type=float, default=7000.0, help="RMS each packet is scaled to (board TX: 7463)")
    k.add_argument("--pre", type=int, default=100, help="samples kept before each packet")
    k.add_argument("--post", type=int, default=100, help="samples kept after each packet")
    a = ap.parse_args()

    if a.cmd == "record":
        record(a)
        return
    iq = np.memmap(a.raw, np.int16, mode="r").reshape(-1, 2)
    floor, packets = find_packets(iq, a.thresh_db, a.min_len)
    rx, rows = cut(iq, packets, floor, a.level, a.pre, a.post)
    rx.tofile(a.out)
    csv_name = str(Path(a.out).with_suffix("")) + "_cut.csv"
    with open(csv_name, "w") as f:
        f.write("index,start,samples,snr_db,clipped\n")
        for i, (s, n, snr, cl) in enumerate(rows):
            f.write("%d,%d,%d,%.1f,%d\n" % (i, s, n, snr, cl))
    snrs = [row[2] for row in rows]
    print("%d packets in %d samples, noise floor %.0f%s -> %s, %s" % (
        len(rows), len(iq), floor,
        ", SNR median %.1f dB (min %.1f, max %.1f)" % (np.median(snrs), min(snrs), max(snrs)) if rows else "",
        a.out, csv_name))
    if any(row[3] for row in rows):
        print("WARNING: %d packets have clipped samples: lower --level" % sum(1 for row in rows if row[3]))


if __name__ == "__main__":
    main()
