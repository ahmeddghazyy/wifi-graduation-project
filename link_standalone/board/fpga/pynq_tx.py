"""TRANSMITTER only: send a file (an image) through the openwifi transmitter on the ZC702 and save the transmitted IQ.

On the board, with sys_stage5.bit, sys_stage5.hwh and pynq_common.py next to this script:
    sudo python3 pynq_tx.py photo.png [out_dir] [--mcs 0..7]

The file is cut into 802.11n packets (20 MHz, short GI, MCS7 by default: the fastest; a lower MCS needs less SNR but
carries less per packet). Each packet is the largest that side_ch can capture whole. Each packet goes PS -> axi_dma_0 MM2S -> tx_intf ->
openofdm_tx; side_ch captures the tx_intf output (20 Msps, what the DAC / USRP gets) and axi_dma_0 S2MM brings it back
to the PS. The receiver is not used (loopback off). To check the result, give tx_iq.bin to pynq_rx.py.

Output in out_dir:
    tx_iq.bin     all packets, int16 I,Q interleaved, 20 Msps, GAP zero samples after each packet
                  (GNU Radio: File Source "short" -> Interleaved Short to Complex -> USRP Sink)
    packets.csv   per packet: index, PSDU bytes, IQ samples
Then on the board: python3 ow_tx_headless.py tx_out/tx_iq.bin   (GNU Radio -> USRP)
"""
import argparse
import time
from pathlib import Path

import numpy as np

import pynq_common as c

GAP = 400             # zero samples written between packets in tx_iq.bin (20 us)
NDBPS_SGI = (26, 52, 78, 104, 156, 208, 234, 260)   # HT 20 MHz data bits per OFDM symbol, MCS0..7
HDR = len(c.MAC_HDR) + 2 + 4                         # MAC header + seq ctrl + our seq/total


def ht_samples(psdu_len, mcs):
    """20 Msps samples of one HT short-GI packet: 720 preamble/SIG + 72 per symbol (16 service + 6 tail bits, + FCS)."""
    return 720 + 72 * -(-(8 * (psdu_len + 4) + 22) // NDBPS_SGI[mcs])


def max_chunk(mcs, iq_len=c.IQ_LEN, margin=100):
    """Largest file chunk whose packet fits side_ch's capture (iq_len samples) with `margin` to spare."""
    nsym = (iq_len - margin - 720) // 72
    return (nsym * NDBPS_SGI[mcs] - 22) // 8 - 4 - HDR


CHUNK = max_chunk(7)  # 1395 file bytes per packet at MCS7 (was 1024): 3888 IQ samples, under the 4000 capture


def make_packets(data, chunk=CHUNK):
    """File bytes -> list of PSDUs (without FCS: tx_intf adds it). Payload = seq(2) total(2) + chunk."""
    n = max(1, -(-len(data) // chunk))
    out = []
    for i in range(n):
        seq_ctrl = ((i & 0xFFF) << 4).to_bytes(2, "little")
        out.append(c.MAC_HDR + seq_ctrl + i.to_bytes(2, "little") + n.to_bytes(2, "little") + data[i * chunk:(i + 1) * chunk])
    return out


def sidech_iq(words):
    """side_ch DMA words (uint64) -> int16 array [n, 2] of I,Q. Word 0 is the TSF header; iq0 = low 32 bits {Q,I}."""
    iq = words[1:].view(np.int16).reshape(-1, 4)[:, :2]
    nz = np.flatnonzero(iq.any(axis=1))
    return iq[:nz[-1] + 1] if len(nz) else iq[:0]    # tx_intf sends zeros after the packet: drop them


def send(mm, dma_tx, dma_sc, psdu, mcs=7):
    """One packet -> its transmitted IQ, int16 [n, 2]."""
    txi, sc = mm[c.TX_INTF], mm[c.SIDE_CH]
    nwords = -(-len(psdu) // 8)
    dma_tx.buf[:nwords * 8] = 0
    dma_tx.buf[:len(psdu)] = np.frombuffer(psdu, np.uint8)
    txi.write(4 * 4, 0)
    txi.write(4 * 8, nwords)                               # TX_CONFIG: queue 0, no ACK, number of 64-bit DMA words
    txi.write(4 * 17, (mcs << 16) | (1 << 15) | (1 << 14) | len(psdu))  # PHY header: MCS, HT, short GI, PSDU length
    dma_tx.start(nwords * 8)
    dma_tx.wait()

    t, n, prev = time.time(), 0, -1
    while n < c.IQ_LEN + 1 or n != prev:                   # side_ch fills IQ_LEN samples + header after the trigger; wait until it stops
        prev, n = n, sc.read(4 * 20)
        if time.time() - t > 1:
            raise TimeoutError("side_ch has %d words, expected %d: did the packet go out?" % (n, c.IQ_LEN + 1))
    dma_sc.start(n * 8)
    sc.write(4 * 2, n)                                     # stream n words to axi_dma_0 S2MM
    iq = sidech_iq(dma_sc.buf[:dma_sc.wait()].view(np.uint64))
    if len(iq) >= c.IQ_LEN:                                # capture full = packet tail lost
        raise RuntimeError("packet of %d bytes did not fit side_ch's %d-sample capture" % (len(psdu), c.IQ_LEN))
    return iq


def main():
    ap = argparse.ArgumentParser(description="FPGA transmitter: file -> 802.11n IQ (tx_iq.bin)")
    ap.add_argument("file")
    ap.add_argument("out_dir", nargs="?", default="tx_out")
    ap.add_argument("--mcs", type=int, default=7, choices=range(8), help="HT MCS, 7 = fastest (default)")
    a = ap.parse_args()
    out = Path(a.out_dir)
    out.mkdir(exist_ok=True)
    mm, d0, allocate = c.open_board(c.DMA0)
    dma_tx = c.SgDma(d0, False, 8192, allocate)
    dma_sc = c.SgDma(d0, True, 8 * 4096, allocate)

    packets = make_packets(Path(a.file).read_bytes(), max_chunk(a.mcs))
    print("MCS%d: %d packets of up to %d file bytes" % (a.mcs, len(packets), max_chunk(a.mcs)))
    gap = np.zeros((GAP, 2), np.int16)
    with open(out / "tx_iq.bin", "wb") as f_iq, open(out / "packets.csv", "w") as f_csv:
        f_csv.write("index,psdu_bytes,iq_samples\n")
        for i, p in enumerate(packets):
            iq = send(mm, dma_tx, dma_sc, p, a.mcs)
            f_iq.write(iq.tobytes()); f_iq.write(gap.tobytes())
            f_csv.write("%d,%d,%d\n" % (i, len(p), len(iq)))
            print("packet %d/%d: %d bytes -> %d IQ samples" % (i + 1, len(packets), len(p), len(iq)))
    print("saved", out / "tx_iq.bin", "(int16 I,Q, 20 Msps)")


if __name__ == "__main__":
    main()
