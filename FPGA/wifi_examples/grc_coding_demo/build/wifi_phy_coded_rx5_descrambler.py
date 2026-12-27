"""RX channel decoding, step 5 of 5: descrambler + FCS check (CRC-32)

Input : PDU, the decoded DATA field bits from the Viterbi decoder (step 4)
Output: PDU like WiFi Decode MAC: the MAC frame without FCS, metadata = equalizer tags + "dlt"
The first 7 SERVICE bits are 0 before scrambling, so after decoding they ARE the scrambler seed.
Frames whose CRC-32 is wrong are dropped (counted in the "dropped" output of the block log).
Same algorithm as gr-ieee802-11 lib/decode_mac.cc: descramble() and the CRC check in decode().
"""
import zlib

import numpy as np
import pmt
from gnuradio import gr


class blk(gr.basic_block):
    """Descrambler + FCS check (RX decoding 5/5)"""

    def __init__(self):
        gr.basic_block.__init__(self, name="Descrambler + FCS check", in_sig=None, out_sig=None)
        self.message_port_register_in(pmt.intern("in"))
        self.message_port_register_out(pmt.intern("out"))
        self.set_msg_handler(pmt.intern("in"), self.handle)
        self.ok = self.bad = 0

    def handle(self, msg):
        meta = pmt.car(msg)
        bits = np.array(pmt.u8vector_elements(pmt.cdr(msg)), dtype=np.uint8)
        length = int(pmt.to_uint64(pmt.dict_ref(meta, pmt.intern("frame bytes"), pmt.from_uint64(0))))
        n = 16 + 8 * length
        if length < 4 or len(bits) < n:
            return
        state = int("".join(str(int(b)) for b in bits[:7]), 2)
        seq = np.empty(127, np.uint8)
        for i in range(127):                                   # scrambler sequence that follows the seed
            fb = ((state >> 6) ^ (state >> 3)) & 1
            seq[i] = fb
            state = ((state << 1) & 0x7E) | fb
        data = bits[7:n] ^ np.resize(seq, n - 7)
        psdu = np.packbits(data[9:], bitorder="little").tobytes()   # skip the rest of the SERVICE field
        if zlib.crc32(psdu) != 0x2144DF1C:                     # CRC-32 residue of a correct frame + FCS
            self.bad += 1
            return
        self.ok += 1
        meta = pmt.dict_add(meta, pmt.intern("dlt"), pmt.from_long(105))
        body = psdu[:-4]
        self.message_port_pub(pmt.intern("out"), pmt.cons(meta, pmt.init_u8vector(len(body), list(body))))
