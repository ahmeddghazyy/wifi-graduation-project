"""RX channel decoding, step 3 of 5: depuncturing + soft values for the Viterbi decoder

Puts back the coded bits the TX puncturer removed, as erasures (0.0 = "don't know"), so the stream is
rate 1/2 again. Received bits become +1.0 (bit 1) and -1.0 (bit 0): the input format of the GNU Radio
CC decoder (step 4, "CC Decoder Definition" + "FEC Async Decoder" = Viterbi algorithm).
"""
import numpy as np
import pmt
from gnuradio import gr

N_DBPS = (24, 36, 48, 72, 96, 144, 192, 216)
RATE = ("1/2", "3/4", "1/2", "3/4", "1/2", "3/4", "2/3", "3/4")


def keep_mask(encoding, n):
    i = np.arange(n)
    r = RATE[int(encoding)]
    if r == "2/3":
        return i % 4 != 3
    if r == "3/4":
        return ~((i % 6 == 3) | (i % 6 == 4))
    return np.ones(n, bool)


class blk(gr.basic_block):
    """Depuncturer (RX decoding 3/5)"""

    def __init__(self):
        gr.basic_block.__init__(self, name="Depuncturer", in_sig=None, out_sig=None)
        self.message_port_register_in(pmt.intern("in"))
        self.message_port_register_out(pmt.intern("out"))
        self.set_msg_handler(pmt.intern("in"), self.handle)

    def handle(self, msg):
        meta = pmt.car(msg)
        bits = np.array(pmt.u8vector_elements(pmt.cdr(msg)), dtype=np.float32)
        enc = pmt.to_uint64(pmt.dict_ref(meta, pmt.intern("encoding"), pmt.from_uint64(0)))
        n_sym = len(bits) // (48 * (1, 1, 2, 2, 4, 4, 6, 6)[enc])
        n_coded = 2 * n_sym * N_DBPS[enc]                      # rate 1/2 length
        mask = keep_mask(enc, n_coded)
        soft = np.zeros(n_coded, np.float32)
        soft[mask] = 2.0 * bits[: mask.sum()] - 1.0
        self.message_port_pub(pmt.intern("out"), pmt.cons(meta, pmt.init_f32vector(n_coded, soft.tolist())))
