"""Feed IQ samples into the openwifi receiver on the ZC702 (stage 5 overlay with rx_iq_dma_in) and save what it decodes.

On the board, with sys_stage5.bit / .hwh and pynq_tx_image.py, decode_rx_dma.py next to this script:
    sudo python3 pynq_rx_iq.py tx_out/tx_iq.bin [out_dir]

Input: int16 I,Q interleaved at 20 Msps (pynq_tx_image.py's tx_iq.bin, or GNU Radio: USRP Source -> Complex to
Interleaved Short -> File Sink). Samples go PS -> axi_dma_1 MM2S -> rx_iq_dma_in -> rx_intf (AD9361 port, loopback off)
-> openofdm_rx -> rx_intf -> axi_dma_1 S2MM -> PS, one RX DMA packet per decoded frame (openwifi driver layout).
Sample scale: rx_intf reg11 (bb_gain) is set to 0, so samples are used as they are, like the TX loopback. Real USRP
samples may need scaling to a similar level (tx_iq.bin peaks around +-3000); the right gain is still an open question.

Output in out_dir:
    rx_packets.csv  per decoded frame: index, len (with FCS), rate_idx, ht, fcs_ok, rssi_half_db, chunk seq/total
    rx_dma.bin      raw RX DMA bytes of every frame
    rx_file.bin     the file rebuilt from frames sent by pynq_tx_image.py (good-FCS frames only, missing chunks = zeros)
"""
import struct
import sys
import time
from pathlib import Path

import numpy as np

import pynq_tx_image as t
from decode_rx_dma import decode

SEG = 1 << 18          # samples per MM2S transfer (2 MB, 13 ms at 20 Msps)
SLOTS = 256            # RX DMA descriptors per segment; one frame each (a bigger frame spans slots up to its EOF)


class Slots(t.SgDma):
    MAXLEN = 4096      # one RX descriptor; S2MM closes a descriptor at each frame's tlast


def iq_to_words(iq):
    """int16 [n, 2] I,Q -> bytes of 64-bit words {ant1 = 0, Q16, I16}, the rx_iq_dma_in / side_ch layout."""
    w = np.zeros((len(iq), 4), np.int16)
    w[:, :2] = iq
    return w.view(np.uint8).reshape(-1)


def segments(iq, seg=SEG):
    """Split into <= seg samples, cutting after the last zero sample so a frame is not split by the DMA restart."""
    i = 0
    while i < len(iq):
        j = min(len(iq), i + seg)
        if j < len(iq):
            z = np.flatnonzero(~iq[i:j].any(axis=1))
            if len(z):
                j = i + z[-1] + 1
        yield iq[i:j]
        i = j


def frames(dma):
    """Completed S2MM descriptors -> list of frames (bytes), joined until the RXEOF bit."""
    dma.d.invalidate()
    dma.buf.invalidate()
    out, cur = [], b""
    for i in range(dma.k):
        st = int(dma.d[16 * i + 7])
        if not st & (1 << 31):                     # Cmplt
            break
        cur += bytes(dma.buf[i * dma.MAXLEN:i * dma.MAXLEN + (st & 0x3FFFFFF)])
        if st & (1 << 26):                         # RXEOF
            out.append(cur)
            cur = b""
    return out


def chunk_of(mpdu, ln):
    """pynq_tx_image.py frame -> (seq, total, data) or None. MPDU = MAC hdr 24 + seq 2 + total 2 + data + FCS 4."""
    if ln < 32 or mpdu[:2] != t.MAC_HDR[:2] or mpdu[10:22] != t.MAC_HDR[10:22]:
        return None
    seq, total = struct.unpack_from("<HH", mpdu, 24)
    return seq, total, bytes(mpdu[28:ln - 4])


def main():
    from pynq import MMIO, Overlay, allocate
    iq = np.fromfile(sys.argv[1], np.int16).reshape(-1, 2)
    out = Path(sys.argv[2] if len(sys.argv) > 2 else "rx_out")
    out.mkdir(exist_ok=True)
    Overlay(str(Path(__file__).with_name("sys_stage5.bit")))
    mm = {a: MMIO(a, 0x1000) for a in (t.OFDM_TX, t.TX_INTF, t.RX_INTF, t.OFDM_RX, t.XPU, t.SIDE_CH)}
    d1 = MMIO(t.DMA1, 0x1000)
    d1.write(0x00, 4)                              # reset axi_dma_1 (both channels)
    while d1.read(0x00) & 4:
        pass
    dma_in = t.SgDma(d1, False, SEG * 8, allocate)
    dma_rx = Slots(d1, True, SLOTS * Slots.MAXLEN, allocate)
    t.init_hw(mm)
    rxi = mm[t.RX_INTF]
    rxi.write(4 * 11, 0)                           # bb_gain: no shift
    rxi.write(4 * 3, 0)                            # loopback off: rx_intf takes the ADC port (rx_iq_dma_in)

    chunks, n = {}, 0
    with open(out / "rx_dma.bin", "wb") as f_rx, open(out / "rx_packets.csv", "w") as f_csv:
        f_csv.write("index,len,rate_idx,ht,fcs_ok,rssi_half_db,seq,total\n")
        for s in segments(iq):
            dma_rx.start(SLOTS * Slots.MAXLEN)
            dma_in.buf[:len(s) * 8] = iq_to_words(s)
            dma_in.start(len(s) * 8)
            dma_in.wait(len(s) / 20e6 + 1)
            time.sleep(0.002)                      # last frame: decode + RX DMA
            for fr in frames(dma_rx):
                d = decode(fr)
                c = chunk_of(d["mpdu"], d["len"]) if d["fcs_ok"] else None
                if c:
                    chunks[c[0]] = c
                f_rx.write(fr)
                f_csv.write("%d,%d,%d,%d,%d,%d,%s,%s\n" % (n, d["len"], d["rate_idx"], d["ht"], d["fcs_ok"],
                                                           d["rssi_half_db"], c[0] if c else "", c[1] if c else ""))
                print("frame %d: len %d rate_idx %d fcs_ok %d%s" % (n, d["len"], d["rate_idx"], d["fcs_ok"],
                                                                     " chunk %d/%d" % (c[0] + 1, c[1]) if c else ""))
                n += 1
    if chunks:
        total = next(iter(chunks.values()))[1]
        size = max(len(c[2]) for c in chunks.values())
        data = b"".join(chunks[i][2] if i in chunks else b"\0" * size for i in range(total))
        (out / "rx_file.bin").write_bytes(data)
        print("rebuilt rx_file.bin: %d/%d chunks received" % (len(chunks), total))
    print("%d frames decoded" % n)


if __name__ == "__main__":
    main()
