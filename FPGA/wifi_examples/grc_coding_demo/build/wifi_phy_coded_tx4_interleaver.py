"""TX channel coding, step 4 of 5: interleaver (IEEE 802.11-2020, 17.3.5.7)

Inside every OFDM symbol (N_CBPS coded bits) the bits are reordered by two permutations:
  1st: adjacent coded bits go to non-adjacent subcarriers (burst errors from a fading subcarrier
       become single errors that the Viterbi decoder can correct)
  2nd: adjacent coded bits go alternately to more and less significant bits of the constellation
Same algorithm as gr-ieee802-11 lib/utils.cc: interleave().
"""
import numpy as np
import pmt
from gnuradio import gr

N_BPSC = (1, 1, 2, 2, 4, 4, 6, 6)                   # coded bits per subcarrier, encodings 0..7


def permutation(n_bpsc):
    n_cbps = 48 * n_bpsc
    s = max(n_bpsc // 2, 1)
    j = np.arange(n_cbps)
    first = s * (j // s) + (j + (16 * j) // n_cbps) % s
    second = 16 * j - (n_cbps - 1) * ((16 * j) // n_cbps)
    return second[first]                               # out[k] = in[perm[k]]


class blk(gr.basic_block):
    """Interleaver (TX coding 4/5)"""

    def __init__(self):
        gr.basic_block.__init__(self, name="Interleaver", in_sig=None, out_sig=None)
        self.message_port_register_in(pmt.intern("in"))
        self.message_port_register_out(pmt.intern("out"))
        self.set_msg_handler(pmt.intern("in"), self.handle)

    def handle(self, msg):
        meta = pmt.car(msg)
        bits = np.array(pmt.u8vector_elements(pmt.cdr(msg)), dtype=np.uint8)
        enc = pmt.to_long(pmt.dict_ref(meta, pmt.intern("encoding"), pmt.from_long(0)))
        perm = permutation(N_BPSC[enc])
        out = bits.reshape(-1, len(perm))[:, perm].ravel()
        self.message_port_pub(pmt.intern("out"), pmt.cons(meta, pmt.init_u8vector(len(out), out.tolist())))
