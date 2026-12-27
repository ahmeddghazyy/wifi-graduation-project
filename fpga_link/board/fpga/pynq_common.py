"""Shared by pynq_tx.py and pynq_rx.py: stage5 address map, scatter-gather DMA, register init, packet header."""
import time
from pathlib import Path

import numpy as np

# stage5 address map (Vivado address editor)
OFDM_TX, TX_INTF, RX_INTF, OFDM_RX, XPU, SIDE_CH = (0x40000000 + 0x1000 * i for i in range(6))
DMA0, DMA1 = 0x40400000, 0x40410000      # DMA0: MM2S -> tx_intf, S2MM <- side_ch.  DMA1: MM2S -> rx_iq_dma_in, S2MM <- rx_intf

IQ_LEN = 4000         # side_ch reg12 (limit 4095 with SIDE_CH_LESS_BRAM)
MAC_HDR = bytes([0x08, 0x00, 0, 0]) + b"\xff" * 6 + bytes.fromhex("001122334455") * 2  # data frame, broadcast, 22 bytes + seq ctrl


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
                raise TimeoutError("DMA channel 0x%x does not halt, DMACR=0x%08x DMASR=0x%08x"
                                   % (self.o, self.r.read(self.o), self.r.read(self.o + 0x04)))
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
    """Same register init as tb_stage5_txsidech.v (the openwifi driver's order), then loopback off: TX and RX run apart.
    The callers change only what their side needs afterwards."""
    rxi, txi, tx, rx, xpu, sc = (mm[a] for a in (RX_INTF, TX_INTF, OFDM_TX, OFDM_RX, XPU, SIDE_CH))
    w = lambda m, reg, v: m.write(4 * reg, v & 0xFFFFFFFF)
    for reg, v in [(12, 7000), (0, 0), (0, 0xFFFFFFFF), (0, 0), (0, 0x10), (2, 0x100), (13, 300), (4, 0), (5, 0x10025),
                   (6, 1700 << 16), (7, 0), (8, 8), (9, 8), (10, 1 << 8), (11, 4), (16, 0), (3, 0)]:
        w(rxi, reg, v)                                     # reg3 = 0: no tx_intf -> rx_intf loopback, RX input = rx_iq_dma_in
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


def reset_dma(d):
    """Soft reset of one AXI DMA, both channels. Also the only way to stop an S2MM channel that still has free
    descriptors: it waits for more stream data and never reaches DMASR.Halted (board 2026-12-13, DMASR 0x0001000x)."""
    d.write(0x00, 4)
    while d.read(0x00) & 4:
        pass


def open_board(dma_addr):
    """Load sys_stage5.bit (Overlay also sets FCLK0 100 MHz / FCLK1 40 MHz from the .hwh), reset both DMAs, init registers.
    Returns (register MMIOs by address, DMA MMIO, pynq allocate)."""
    from pynq import MMIO, Overlay, allocate
    Overlay(str(Path(__file__).with_name("sys_stage5.bit")))
    mm = {a: MMIO(a, 0x1000) for a in (OFDM_TX, TX_INTF, RX_INTF, OFDM_RX, XPU, SIDE_CH)}
    dmas = {a: MMIO(a, 0x1000) for a in (DMA0, DMA1)}
    for d in dmas.values():                                # as pynq_tx_image.py did
        reset_dma(d)
    init_hw(mm)
    return mm, dmas[dma_addr], allocate
