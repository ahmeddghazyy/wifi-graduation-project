#!/usr/bin/env python3
"""Settings and helpers shared by the transmitter and the receiver.

Keep this file identical on both laptops: if FREQ, RATE or ENCODING differ,
the link does not work or is not the one we want to measure.
"""
import math
import struct

# ------------------------------------------------------------------ link settings
FREQ = 5.18e9             # WiFi channel 36 (5180 MHz)
RATE = 10e6               # 10 MS/s = 10 MHz channel
ENCODING = "QAM16_3_4"    # 16-QAM rate 3/4 = the modulation and code rate of 802.11n MCS 4.
                          # In gr-ieee802-11 this is encoding index 5 (index 4 is 16-QAM 1/2).
CHUNK = 992               # file bytes per frame: 24 MAC + 4 chunk header + 992 + 4 FCS
                          # = 1024 bytes = 8192 bits, the PSDU size used in Phase 1
SCALE = 0.25              # amplitude before the DAC (OFDM RMS). Measured on the N210 (23 Nov 2026,
                          # internal loopback, 16-QAM 3/4): frames lost at 0.25-0.30: 0%, 0.35: 0.3%,
                          # 0.40: 6%, 0.45: 27%. The old value was 0.6.
INTERVAL_MS = 50          # time between image frames
TX_LO_OFFSET = 10e6       # TX oscillator 10 MHz below the channel centre. Without it the carrier leak
                          # (about -15 dB) starts the frame detector too early: 0 of 150 frames decoded.
RX_LO_OFFSET = 10e6       # same on the RX side: keeps the RX DC/IQ image out of the channel (EVM 2.5 dB better)
BURST_DELAY_S = 0.05      # every burst starts this far in the future, so the radio has all of it before it
                          # starts. Without it 1-3% of the frames were cut by TX underflows ("U").
DISTANCE_M = 3.0          # antenna distance, only used for the expected-level check

RX_ADDR = "192.168.10.100"
TX_ADDR = "192.168.10.101"
OUR_SRC = "23:23:23:23:23:23"
TX_FOLDER = "~/mcs4_tx"   # where the package is unpacked on the TX laptop

# ------------------------------------------------------------------ PHY facts
ENCODINGS = ["BPSK_1_2", "BPSK_3_4", "QPSK_1_2", "QPSK_3_4",
             "QAM16_1_2", "QAM16_3_4", "QAM64_2_3", "QAM64_3_4"]
N_DBPS = [24, 36, 48, 72, 96, 144, 192, 216]   # data bits per OFDM symbol
N_BPSC = [1, 1, 2, 2, 4, 4, 6, 6]              # bits per subcarrier
MAC_HDR = 24                                   # 802.11 data header
FCS = 4


def n_symbols(psdu_bytes, enc):
    """Number of data OFDM symbols of a frame (802.11a equation 17-11)."""
    return math.ceil((16 + 8 * psdu_bytes + 6) / N_DBPS[enc])


def frame_ms(psdu_bytes, enc, rate=RATE):
    """Time on the air of one frame: 4 preamble symbols + SIGNAL + data."""
    return (4 + 1 + n_symbols(psdu_bytes, enc)) * 80 / rate * 1e3


# ------------------------------------------------------------------ gain sweep frames
# The TX writes its current gain inside every calibration frame, so the RX knows
# which TX gain each received frame was sent with.
SWEEP_MAGIC = b"SWP4"
_SW = struct.Struct(">4sIBBHHHHxx")            # 20 bytes
SWEEP_GAINS = [round(0.1 * i, 2) for i in range(11)]   # TX normalized gains 0.0 .. 1.0
SWEEP_FRAMES = 20                              # frames per TX gain
SWEEP_INTERVAL_MS = 20
SWEEP_GUARD_S = 0.10                           # quiet time before and after a gain change


def sweep_cycle_s():
    # 0.13 s per step: waiting for the queue to empty, measured on this laptop (8.0 s per cycle)
    return len(SWEEP_GAINS) * (SWEEP_FRAMES * SWEEP_INTERVAL_MS / 1000.0 + 2 * SWEEP_GUARD_S + 0.13)


def pack_sweep(n, step, nsteps, k, per_step, gain, scale):
    return _SW.pack(SWEEP_MAGIC, n, step, nsteps, k, per_step, round(gain * 1000), round(scale * 1000))


def unpack_sweep(payload):
    """Returns dict or None when the payload is not a calibration frame."""
    if len(payload) < _SW.size or payload[:4] != SWEEP_MAGIC:
        return None
    _, n, step, nsteps, k, per_step, g, s = _SW.unpack(payload[:_SW.size])
    return dict(n=n, step=step, nsteps=nsteps, k=k, per_step=per_step, gain=g / 1000.0, scale=s / 1000.0)


# ------------------------------------------------------------------ rough link budget
# dBm = dBFS + 0.7 - RX gain(dB). Derived on 23 Nov 2026 from the campus AP on
# channel 52 (laptop RSSI -56 dBm, USRP -42 dBFS at 15.2 dB gain); the thermal
# noise measured at 31.5 dB gain then corresponds to a ~4 dB noise figure, which
# is plausible for the UBX. Treat as +-5 dB.
def rx_dbm(level_dbfs, rx_gain_db):
    return level_dbfs + 0.7 - rx_gain_db


def expected_rx_dbm(tx_gain_norm, scale, freq=FREQ, dist=DISTANCE_M, pmax_dbm=15.0, ant_dbi=2.0):
    """Free space. pmax = UBX output for a full-scale signal at full gain near 5 GHz (approximate)."""
    fspl = 20 * math.log10(4 * math.pi * dist * freq / 299792458.0)
    ptx = pmax_dbm - 31.5 * (1 - tx_gain_norm) + 20 * math.log10(scale)
    return ptx + 2 * ant_dbi - fspl
