"""RX channel decoding, step 2 of 5: deinterleaver

Undoes the TX interleaver inside every OFDM symbol, so the coded bits are back in encoder order.
Same algorithm as gr-ieee802-11 lib/decode_mac.cc: deinterleave().
"""
import numpy as np
import pmt
from gnuradio import gr

N_BPSC = (1, 1, 2, 2, 4, 4, 6, 6)


def permutation(n_bpsc):
    n_cbps = 48 * n_bpsc
    s = max(n_bpsc // 2, 1)
    j = np.arange(n_cbps)
    first = s * (j // s) + (j + (16 * j) // n_cbps) % s
    second = 16 * j - (n_cbps - 1) * ((16 * j) // n_cbps)
    return second[first]


class blk(gr.basic_block):
    """Deinterleaver (RX decoding 2/5)"""

    def __init__(self):
        gr.basic_block.__init__(self, name="Deinterleaver", in_sig=None, out_sig=None)
        self.message_port_register_in(pmt.intern("in"))
        self.message_port_register_out(pmt.intern("out"))
        self.set_msg_handler(pmt.intern("in"), self.handle)

    def handle(self, msg):
        meta = pmt.car(msg)
        bits = np.array(pmt.u8vector_elements(pmt.cdr(msg)), dtype=np.uint8)
        enc = pmt.to_uint64(pmt.dict_ref(meta, pmt.intern("encoding"), pmt.from_uint64(0)))
        perm = permutation(N_BPSC[enc])
        rows = bits.reshape(-1, len(perm))
        out = np.empty_like(rows)
        out[:, perm] = rows                                    # inverse of out[k] = in[perm[k]]
        out = out.ravel()
        self.message_port_pub(pmt.intern("out"), pmt.cons(meta, pmt.init_u8vector(len(out), out.tolist())))
