"""TX channel coding, step 3 of 5: puncturing (IEEE 802.11-2020, 17.3.5.6, figure 17-9)

The convolutional encoder (step 2, GNU Radio "CC Encoder Definition" + "FEC Async Encoder") always gives
rate 1/2: 2 coded bits per data bit. Puncturing removes coded bits to get a higher code rate:
  rate 1/2: nothing removed        (BPSK 1/2, QPSK 1/2, 16QAM 1/2)
  rate 2/3: drop 1 of every 4      (64QAM 2/3)
  rate 3/4: drop 2 of every 6      (BPSK 3/4, QPSK 3/4, 16QAM 3/4, 64QAM 3/4)
The receiver puts "unknown" (erasure) back in these places before the Viterbi decoder.
Same algorithm as gr-ieee802-11 lib/utils.cc: puncturing().
"""
import numpy as np
import pmt
from gnuradio import gr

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
    """Puncturer (TX coding 3/5)"""

    def __init__(self):
        gr.basic_block.__init__(self, name="Puncturer", in_sig=None, out_sig=None)
        self.message_port_register_in(pmt.intern("in"))
        self.message_port_register_out(pmt.intern("out"))
        self.set_msg_handler(pmt.intern("in"), self.handle)

    def handle(self, msg):
        meta = pmt.car(msg)
        coded = np.array(pmt.u8vector_elements(pmt.cdr(msg)), dtype=np.uint8)
        enc = pmt.to_long(pmt.dict_ref(meta, pmt.intern("encoding"), pmt.from_long(0)))
        out = coded[keep_mask(enc, len(coded))]
        self.message_port_pub(pmt.intern("out"), pmt.cons(meta, pmt.init_u8vector(len(out), out.tolist())))
