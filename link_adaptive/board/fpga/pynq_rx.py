"""RECEIVER only: feed IQ samples into the openwifi receiver on the ZC702 and save what it decodes.

On the board, with sys_stage5.bit, sys_stage5.hwh, pynq_common.py and decode_rx_dma.py next to this script:
    sudo python3 pynq_rx.py rx_iq.bin [out_dir] [--fc 5220]

Input: int16 I,Q interleaved at 20 Msps (ow_rx_headless.py cut output from the USRP, or pynq_tx.py's tx_iq.bin for a
loopback check). --fc = the carrier in MHz, used by openofdm_rx's SFO correction. Samples go PS -> axi_dma_1 MM2S -> rx_iq_dma_in -> rx_intf (AD9361 port, loopback off)
-> openofdm_rx -> rx_intf -> axi_dma_1 S2MM -> PS, one RX DMA packet per decoded frame (openwifi driver layout).
The transmitter is not used. Sample scale: rx_intf reg11 (bb_gain) is set to 0, so samples are used as they are.
ow_rx_headless.py cut scales every USRP packet to RMS 7000, close to the board's own TX samples (RMS 7463, decoded 66/66).

Output in out_dir:
    rx_dma.bin      raw RX DMA bytes of every frame (python decode_rx_dma.py rx_dma.bin)
    rx_packets.csv  per decoded frame: index, len (with FCS), rate_idx, ht, fcs_ok, rssi_half_db, chunk seq/total
    rx_file.<ext>   the file rebuilt from frames sent by pynq_tx.py (good-FCS frames only, missing chunks = zeros);
                    .png / .jpg when the content says so, else .bin
"""
import argparse
import struct
import time
from pathlib import Path

import numpy as np

import pynq_common as c
from decode_rx_dma import decode

SEG = 1 << 18          # samples per MM2S transfer (2 MB, 13 ms at 20 Msps)
SLOTS = 256            # RX DMA descriptors per segment; one frame each (a bigger frame spans slots up to its EOF)


class Slots(c.SgDma):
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
    """pynq_tx.py frame -> (seq, total, data) or None. MPDU = MAC hdr 24 + seq 2 + total 2 + data + FCS 4."""
    if ln < 32 or mpdu[:2] != c.MAC_HDR[:2] or mpdu[10:22] != c.MAC_HDR[10:22]:
        return None
    seq, total = struct.unpack_from("<HH", mpdu, 24)
    return seq, total, bytes(mpdu[28:ln - 4])


def file_ext(data):
    return ".png" if data[:4] == b"\x89PNG" else ".jpg" if data[:3] == b"\xff\xd8\xff" else ".bin"


def main():
    ap = argparse.ArgumentParser(description="IQ file -> openwifi receiver on the FPGA -> decoded frames + rebuilt file")
    ap.add_argument("iq", help="int16 I,Q file: ow_rx_headless.py cut output, or pynq_tx.py tx_iq.bin")
    ap.add_argument("out_dir", nargs="?", default="rx_out")
    ap.add_argument("--fc", type=int, default=5220, help="carrier MHz the samples came from (openofdm_rx SFO "
                    "correction; default 5220). At 5 Msps probably 4x the carrier (calculation, not tested)")
    a = ap.parse_args()
    iq = np.fromfile(a.iq, np.int16).reshape(-1, 2)
    out = Path(a.out_dir)
    out.mkdir(exist_ok=True)
    mm, d1, allocate = c.open_board(c.DMA1)
    dma_in = c.SgDma(d1, False, SEG * 8, allocate)
    dma_rx = Slots(d1, True, SLOTS * Slots.MAXLEN, allocate)
    mm[c.RX_INTF].write(4 * 11, 0)                 # bb_gain: no shift (loopback is already off: init_hw)
    mm[c.XPU].write(4 * 4, (1 << 16) | a.fc)       # xpu reg4 -> openofdm_rx Fc_in_MHz (init_hw wrote 2412)

    chunks, n = {}, 0
    with open(out / "rx_dma.bin", "wb") as f_rx, open(out / "rx_packets.csv", "w") as f_csv:
        f_csv.write("index,len,rate_idx,ht,fcs_ok,rssi_half_db,seq,total\n")
        for s in segments(iq):
            c.reset_dma(d1)                        # S2MM of the last segment still waits on its free slots: cannot halt
            dma_rx.start(SLOTS * Slots.MAXLEN)
            dma_in.buf[:len(s) * 8] = iq_to_words(s)
            dma_in.start(len(s) * 8)
            dma_in.wait(len(s) / 20e6 + 1)
            time.sleep(0.002)                      # last frame: decode + RX DMA
            for fr in frames(dma_rx):
                d = decode(fr)
                ch = chunk_of(d["mpdu"], d["len"]) if d["fcs_ok"] else None
                if ch:
                    chunks[ch[0]] = ch
                f_rx.write(fr)
                f_csv.write("%d,%d,%d,%d,%d,%d,%s,%s\n" % (n, d["len"], d["rate_idx"], d["ht"], d["fcs_ok"],
                                                           d["rssi_half_db"], ch[0] if ch else "", ch[1] if ch else ""))
                print("frame %d: len %d rate_idx %d fcs_ok %d%s" % (n, d["len"], d["rate_idx"], d["fcs_ok"],
                                                                     " chunk %d/%d" % (ch[0] + 1, ch[1]) if ch else ""))
                n += 1
    if chunks:
        total = next(iter(chunks.values()))[1]
        size = max(len(ch[2]) for ch in chunks.values())
        data = b"".join(chunks[i][2] if i in chunks else b"\0" * size for i in range(total))
        name = out / ("rx_file" + file_ext(data))
        name.write_bytes(data)
        print("rebuilt %s: %d/%d chunks received" % (name, len(chunks), total))
    print("%d frames decoded" % n)


if __name__ == "__main__":
    main()
