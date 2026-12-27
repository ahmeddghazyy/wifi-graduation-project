"""RX channel decoding, step 1 of 5: collect the OFDM symbols of one frame

Input : stream of OFDM symbols from WiFi Frame Equalizer (48 bytes = 48 data subcarriers, each byte holds
        the N_BPSC hard-decided coded bits of that subcarrier). The first symbol of a frame carries tags
        from the equalizer: "frame bytes" (PSDU length), "encoding", SNR, frequency offset, ...
Output: PDU with all coded bits of the frame (one bit per byte), metadata = the equalizer tags.
Same logic as the first part of gr-ieee802-11 lib/decode_mac.cc (general_work + start of decode()).
"""
import numpy as np
import pmt
from gnuradio import gr

N_DBPS = (24, 36, 48, 72, 96, 144, 192, 216)
N_BPSC = (1, 1, 2, 2, 4, 4, 6, 6)
MAX_PSDU = 1528
MAX_SYM = (16 + 8 * MAX_PSDU + 6) // 24 + 1


class blk(gr.sync_block):
    """Collect Frame Symbols (RX decoding 1/5)"""

    def __init__(self):
        gr.sync_block.__init__(self, name="Collect Frame Symbols", in_sig=[(np.uint8, 48)], out_sig=None)
        self.message_port_register_out(pmt.intern("out"))
        self.meta, self.need, self.syms = None, 0, []

    def work(self, input_items, output_items):
        x = input_items[0]
        start = self.nitems_read(0)
        tags = {}
        for t in self.get_tags_in_window(0, 0, len(x)):
            tags.setdefault(t.offset - start, []).append(t)
        for i in range(len(x)):
            if i in tags:                                     # a new frame starts here
                meta = pmt.make_dict()
                for t in tags[i]:
                    meta = pmt.dict_add(meta, t.key, t.value)
                length = pmt.to_uint64(pmt.dict_ref(meta, pmt.intern("frame bytes"), pmt.from_uint64(MAX_PSDU + 1)))
                enc = pmt.to_uint64(pmt.dict_ref(meta, pmt.intern("encoding"), pmt.from_uint64(0)))
                n_sym = -(-(16 + 8 * length + 6) // N_DBPS[enc])
                if n_sym <= MAX_SYM and length <= MAX_PSDU:
                    self.meta, self.enc, self.need, self.syms = meta, enc, n_sym, []
            if len(self.syms) < self.need:
                self.syms.append(x[i].copy())
                if len(self.syms) == self.need:
                    n = N_BPSC[self.enc]
                    s = np.array(self.syms, np.uint8).reshape(-1, 1)
                    bits = ((s >> np.arange(n, dtype=np.uint8)) & 1).astype(np.uint8).ravel()
                    self.message_port_pub(pmt.intern("out"), pmt.cons(self.meta, pmt.init_u8vector(len(bits), bits.tolist())))
                    self.need = 0
        return len(x)
