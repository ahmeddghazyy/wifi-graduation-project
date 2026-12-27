"""TX channel coding, step 5 of 5: group the coded bits per subcarrier

Every data subcarrier carries N_BPSC coded bits (1 BPSK, 2 QPSK, 4 16QAM, 6 64QAM). This block packs them
into one byte per subcarrier (bit k = k-th coded bit), 48 data subcarriers per OFDM symbol. The next blocks
(PDU to Tagged Stream, WiFi Chunks to Symbols) turn every byte into a constellation point.
The output is exactly what the WiFi Mapper gives (lib/utils.cc: split_symbols()).
"""
import numpy as np
import pmt
from gnuradio import gr

N_BPSC = (1, 1, 2, 2, 4, 4, 6, 6)


class blk(gr.basic_block):
    """Bits to Subcarriers (TX coding 5/5)"""

    def __init__(self):
        gr.basic_block.__init__(self, name="Bits to Subcarriers", in_sig=None, out_sig=None)
        self.message_port_register_in(pmt.intern("in"))
        self.message_port_register_out(pmt.intern("out"))
        self.set_msg_handler(pmt.intern("in"), self.handle)

    def handle(self, msg):
        meta = pmt.car(msg)
        bits = np.array(pmt.u8vector_elements(pmt.cdr(msg)), dtype=np.uint8)
        enc = pmt.to_long(pmt.dict_ref(meta, pmt.intern("encoding"), pmt.from_long(0)))
        n = N_BPSC[enc]
        sym = (bits.reshape(-1, n) << np.arange(n, dtype=np.uint8)).sum(axis=1).astype(np.uint8)
        self.message_port_pub(pmt.intern("out"), pmt.cons(meta, pmt.init_u8vector(len(sym), sym.tolist())))
