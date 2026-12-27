"""TX channel coding, step 1 of 5: 802.11 DATA field + scrambler (IEEE 802.11-2020, 17.3.5.2 to 17.3.5.5)

Input : PDU, the MAC frame (PSDU bytes, FCS included)
Output: PDU, the scrambled DATA field bits (one bit per byte, 0/1)
        DATA field = 16 SERVICE bits + PSDU bits (LSB first) + 6 tail bits + pad bits
        The scrambler uses x^7 + x^4 + 1. Its seed goes 1, 2, ... 127, 1, ... (like the WiFi Mapper).
        The 6 tail bits are set to 0 after scrambling, so the convolutional encoder ends in state 0.
Same algorithm as gr-ieee802-11 lib/utils.cc: generate_bits(), scramble(), reset_tail_bits().
"""
import numpy as np
import pmt
from gnuradio import gr

N_DBPS = (24, 36, 48, 72, 96, 144, 192, 216)        # data bits per OFDM symbol, encodings 0..7
NAMES = ("BPSK 1/2", "BPSK 3/4", "QPSK 1/2", "QPSK 3/4", "16QAM 1/2", "16QAM 3/4", "64QAM 2/3", "64QAM 3/4")


class blk(gr.basic_block):
    """802.11 Scrambler (TX coding 1/5)"""

    def __init__(self, encoding=0):
        gr.basic_block.__init__(self, name="802.11 Scrambler", in_sig=None, out_sig=None)
        self.encoding = encoding
        self.seed = 1
        self.message_port_register_in(pmt.intern("in"))
        self.message_port_register_out(pmt.intern("out"))
        self.set_msg_handler(pmt.intern("in"), self.handle)

    @staticmethod
    def sequence(seed, n):
        state, out = int(seed), np.empty(min(n, 127), np.uint8)
        for i in range(len(out)):                    # one period of the m-sequence is 127 bits
            fb = ((state >> 6) ^ (state >> 3)) & 1
            out[i] = fb
            state = ((state << 1) & 0x7E) | fb
        return np.resize(out, n)

    def handle(self, msg):
        psdu = np.array(pmt.u8vector_elements(pmt.cdr(msg)), dtype=np.uint8)
        enc = int(self.encoding)
        n_sym = -(-(16 + 8 * len(psdu) + 6) // N_DBPS[enc])
        n_data = n_sym * N_DBPS[enc]
        bits = np.zeros(n_data, np.uint8)
        bits[16:16 + 8 * len(psdu)] = np.unpackbits(psdu, bitorder="little")
        scrambled = bits ^ self.sequence(self.seed, n_data)
        self.seed = self.seed + 1 if self.seed < 127 else 1
        tail = 16 + 8 * len(psdu)
        scrambled[tail:tail + 6] = 0
        meta = pmt.make_dict()
        meta = pmt.dict_add(meta, pmt.intern("encoding"), pmt.from_long(enc))
        meta = pmt.dict_add(meta, pmt.intern("psdu_len"), pmt.from_long(len(psdu)))
        self.message_port_pub(pmt.intern("out"), pmt.cons(meta, pmt.init_u8vector(n_data, scrambled.tolist())))
