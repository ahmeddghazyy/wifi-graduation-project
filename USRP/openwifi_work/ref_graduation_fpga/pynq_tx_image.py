"""Send a file (an image) through the openwifi transmitter on the ZC702 (stage 5 overlay) and save the transmitted IQ.

On the board, with sys_stage5.bit and sys_stage5.hwh next to this script:
    sudo python3 pynq_tx_image.py photo.jpg [out_dir]

The file is cut into 802.11n packets (MCS7, 20 MHz, short GI). Each packet goes PS -> axi_dma_0 MM2S -> tx_intf -> openofdm_tx,
side_ch captures the tx_intf output (20 Msps, what the DAC / USRP would get) and axi_dma_0 S2MM brings it back to the PS.
Register values are the ones tb_stage5_txsidech.v uses. That simulation covers one 100-byte packet on the 6 openwifi IPs
(side_ch matches 1009/1009 samples); it has no axi_dma/DDR, no 1 KB packets and no back-to-back packets.

Output in out_dir:
    tx_iq.bin     all packets, int16 I,Q interleaved (GNU Radio: File Source "short" -> Interleaved Short to Complex), 20 Msps
    packets.csv   per packet: index, PSDU bytes, IQ samples, whether the payload came back through the RX loopback
    rx_dma.bin    raw RX DMA words of every packet (tx_intf -> rx_intf internal loopback -> openofdm_rx -> axi_dma_1 S2MM)
"""
import sys
import time
from pathlib import Path

import numpy as np

# stage5 address map (Vivado address editor)
OFDM_TX, TX_INTF, RX_INTF, OFDM_RX, XPU, SIDE_CH = (0x40000000 + 0x1000 * i for i in range(6))
DMA0, DMA1 = 0x40400000, 0x40410000      # DMA0: MM2S -> tx_intf, S2MM <- side_ch.  DMA1: S2MM <- rx_intf

CHUNK = 1024          # file bytes per packet: ~3100 IQ samples, under side_ch's 4000-sample capture
IQ_LEN = 4000         # side_ch reg12 (limit 4095 with SIDE_CH_LESS_BRAM)
GAP = 400             # zero samples written between packets in tx_iq.bin (20 us)
MAC_HDR = bytes([0x08, 0x00, 0, 0]) + b"\xff" * 6 + bytes.fromhex("001122334455") * 2  # data frame, broadcast, 22 bytes + seq ctrl


def make_packets(data, chunk=CHUNK):
    """File bytes -> list of PSDUs (without FCS: tx_intf adds it). Payload = seq(2) total(2) + chunk."""
    n = max(1, -(-len(data) // chunk))
    out = []
    for i in range(n):
        seq_ctrl = ((i & 0xFFF) << 4).to_bytes(2, "little")
        out.append(MAC_HDR + seq_ctrl + i.to_bytes(2, "little") + n.to_bytes(2, "little") + data[i * chunk:(i + 1) * chunk])
    return out


def sidech_iq(words):
    """side_ch DMA words (uint64) -> int16 array [n, 2] of I,Q. Word 0 is the TSF header; iq0 = low 32 bits {Q,I}."""
    iq = words[1:].view(np.int16).reshape(-1, 4)[:, :2]
    nz = np.flatnonzero(iq.any(axis=1))
    return iq[:nz[-1] + 1] if len(nz) else iq[:0]    # tx_intf sends zeros after the packet: drop them


class SgDma:
    """One AXI DMA channel in scatter-gather mode (stage5's DMAs are built with c_include_sg = 1)."""
    MAXLEN = 16376    # descriptor length field is 14 bits (axi_dma default): < 16384 bytes, kept a multiple of 8

    def __init__(self, regs, s2mm, max_bytes, allocate):
        self.r, self.o, self.s2mm = regs, (0x30 if s2mm else 0x00), s2mm
        n = -(-max_bytes // self.MAXLEN)
        self.buf = allocate((n * self.MAXLEN,), np.uint8)
        self.d = allocate((n * 16,), np.uint32)        # 64-byte descriptors (page aligned buffer -> 64-byte aligned)

    def start(self, nbytes):
        k = -(-nbytes // self.MAXLEN)
        da, ba = self.d.physical_address, self.buf.physical_address
        self.d[:] = 0
        for i in range(k):
            ln = min(self.MAXLEN, nbytes - i * self.MAXLEN)
            sof_eof = 0 if self.s2mm else (1 << 27) * (i == 0) | (1 << 26) * (i == k - 1)
            self.d[16 * i + 0] = da + 64 * ((i + 1) % k)   # next descriptor
            self.d[16 * i + 2] = ba + i * self.MAXLEN      # buffer address
            self.d[16 * i + 6] = ln | sof_eof              # control
        self.d.flush()
        self.buf.flush()
        self.k = k
        self.r.write(self.o + 0x00, 0)                     # stop, so CURDESC can be written
        t = time.time()
        while not self.r.read(self.o + 0x04) & 1:          # DMASR.Halted
            if time.time() - t > 1:
                raise TimeoutError("DMA channel 0x%x does not halt" % self.o)
        self.r.write(self.o + 0x08, da)
        self.r.write(self.o + 0x00, 1)                     # run
        self.r.write(self.o + 0x10, da + 64 * (k - 1))     # tail: starts the transfer

    def wait(self, timeout=1.0):
        """Wait until the channel is idle; return the bytes moved (S2MM) or raise on error/timeout."""
        t = time.time()
        while True:
            sr = self.r.read(self.o + 0x04)
            if sr & 0x770:
                raise RuntimeError("DMA channel 0x%x error, DMASR=0x%08x" % (self.o, sr))
            if sr & 2:                                     # DMASR.Idle
                break
            if time.time() - t > timeout:
                raise TimeoutError("DMA channel 0x%x not idle, DMASR=0x%08x" % (self.o, sr))
        self.d.invalidate()
        self.buf.invalidate()
        return int(sum(self.d[16 * i + 7] & 0x3FFFFFF for i in range(self.k)))


def init_hw(mm):
    """Same register init as tb_stage5_txsidech.v (the openwifi driver's order). side_ch source 2 = tx_intf output."""
    rxi, txi, tx, rx, xpu, sc = (mm[a] for a in (RX_INTF, TX_INTF, OFDM_TX, OFDM_RX, XPU, SIDE_CH))
    w = lambda m, reg, v: m.write(4 * reg, v & 0xFFFFFFFF)
    for reg, v in [(12, 7000), (0, 0), (0, 0xFFFFFFFF), (0, 0), (0, 0x10), (2, 0x100), (13, 300), (4, 0), (5, 0x10025),
                   (6, 1700 << 16), (7, 0), (8, 8), (9, 8), (10, 1 << 8), (11, 4), (16, 0), (3, 0x100)]:
        w(rxi, reg, v)                                     # reg3 0x100: FPGA internal loopback tx_intf -> rx_intf
    for reg, v in [(0, 0), (0, 0xFFFFFFFF), (0, 0), (11, 4096 - 420), (5, 0), (6, (160 << 16) | 160), (9, 8), (10, 0),
                   (12, 420), (14, 0x30004), (13, 250), (16, 1), (2, (1 << 3) | (2 << 4)), (0, 0x434), (0, 0)]:
        w(txi, reg, v)
    for reg, v in [(0, 0), (0, 0xFFFFFFFF), (0, 0), (1, 0x7F), (2, 0x7F), (0, 1), (0, 0)]:
        w(tx, reg, v)
    for reg, v in [(0, 0), (0, 0xFFFFFFFF), (0, 0), (1, 1), (2, 0x00400000), (3, 100), (4, 0x06A4E001), (5, 0x304), (18, 22)]:
        w(rx, reg, v)
    for v in [0] * 8 + [0xFFFFFFFF] * 32 + [0] * 8:
        w(xpu, 0, v)
    w(xpu, 26, 0xB << 16)
    w(xpu, 10, (16 << 24) | (26 << 8) | 9)
    for k in range(4):
        w(xpu, 20, (k << 20) | 16); w(xpu, 21, k << 20); w(xpu, 22, (k << 20) | 16)
    for reg, v in [(0, 1 << 7), (0, 0), (7, 0x80000000 | (150 << 16) | 39), (7, (150 << 16) | 39),
                   (8, 1023),                          # LBT threshold max: no radio, so RSSI must never mark the channel busy
                   (6, (1 << 26) | 75), (9, 0), (18, (51 << 16) | 51), (16, (1 << 31) | (565 << 16) | 13),
                   (17, (1 << 31) | (565 << 16) | 13), (5, (1700 << 16) | 2), (30, 0x33221100), (31, 0x5544),
                   (4, (1 << 16) | 2412), (19, 0), (27, ((~0x40) << 16) | (1 << 13))]:
        w(xpu, reg, v)
    for reg, v in [(4, 0x10), (5, 2 << 1), (8, 22), (11, 0), (12, IQ_LEN), (1, 0x01), (3, 0x11)]:
        w(sc, reg, v)                                      # trigger 22 = phy_tx_started, source 2, start m_axis on reg2 write
    w(rxi, 2, 0); w(txi, 14, 0x4); w(rxi, 0, 0)            # openwifi_start: release RX M AXIS


def send(mm, dma_tx, dma_sc, dma_rx, psdu):
    """One packet: returns (IQ int16 [n,2], RX DMA bytes)."""
    txi, sc = mm[TX_INTF], mm[SIDE_CH]
    nwords = -(-len(psdu) // 8)
    dma_tx.buf[:nwords * 8] = 0
    dma_tx.buf[:len(psdu)] = np.frombuffer(psdu, np.uint8)
    dma_rx.start(SgDma.MAXLEN)                             # ends at the RX packet's tlast
    txi.write(4 * 4, 0)
    txi.write(4 * 8, nwords)                               # TX_CONFIG: queue 0, no ACK, number of 64-bit DMA words
    txi.write(4 * 17, (7 << 16) | (1 << 15) | (1 << 14) | len(psdu))   # PHY header: MCS7, HT, short GI, PSDU length
    dma_tx.start(nwords * 8)
    dma_tx.wait()

    t, n, prev = time.time(), 0, -1
    while n < IQ_LEN + 1 or n != prev:                     # side_ch fills IQ_LEN samples + header after the trigger; wait until it stops
        prev, n = n, sc.read(4 * 20)
        if time.time() - t > 1:
            raise TimeoutError("side_ch has %d words, expected %d: did the packet go out?" % (n, IQ_LEN + 1))
    dma_sc.start(n * 8)
    sc.write(4 * 2, n)                                     # stream n words to axi_dma_0 S2MM
    got = dma_sc.wait()
    iq = sidech_iq(dma_sc.buf[:got].view(np.uint64))
    try:
        rx = bytes(dma_rx.buf[:dma_rx.wait(0.5)])
    except TimeoutError:
        rx = b""
    return iq, rx


def main():
    from pynq import MMIO, Overlay, allocate
    src = Path(sys.argv[1])
    out = Path(sys.argv[2] if len(sys.argv) > 2 else "tx_out")
    out.mkdir(exist_ok=True)
    Overlay(str(Path(__file__).with_name("sys_stage5.bit")))   # loads the PL and sets FCLK0 100 MHz / FCLK1 40 MHz from the .hwh
    mm = {a: MMIO(a, 0x1000) for a in (OFDM_TX, TX_INTF, RX_INTF, OFDM_RX, XPU, SIDE_CH)}
    d0, d1 = MMIO(DMA0, 0x1000), MMIO(DMA1, 0x1000)
    for d in (d0, d1):                                         # reset both DMAs (resets both channels)
        d.write(0x00, 4)
        while d.read(0x00) & 4:
            pass
    dma_tx = SgDma(d0, False, 8192, allocate)
    dma_sc = SgDma(d0, True, 8 * 4096, allocate)
    dma_rx = SgDma(d1, True, SgDma.MAXLEN, allocate)
    init_hw(mm)

    packets = make_packets(src.read_bytes())
    gap = np.zeros((GAP, 2), np.int16)
    with open(out / "tx_iq.bin", "wb") as f_iq, open(out / "rx_dma.bin", "wb") as f_rx, open(out / "packets.csv", "w") as f_csv:
        f_csv.write("index,psdu_bytes,iq_samples,rx_loopback_ok\n")
        for i, p in enumerate(packets):
            iq, rx = send(mm, dma_tx, dma_sc, dma_rx, p)
            ok = p[24:] in rx                                  # payload (after the 24-byte MAC header) found in the RX DMA data
            f_iq.write(iq.tobytes()); f_iq.write(gap.tobytes())
            f_rx.write(rx)
            f_csv.write("%d,%d,%d,%d\n" % (i, len(p), len(iq), ok))
            print("packet %d/%d: %d bytes -> %d IQ samples, RX loopback %s" % (i + 1, len(packets), len(p), len(iq), "OK" if ok else "no"))
    print("saved", out / "tx_iq.bin", "(int16 I,Q, 20 Msps)")


if __name__ == "__main__":
    main()
