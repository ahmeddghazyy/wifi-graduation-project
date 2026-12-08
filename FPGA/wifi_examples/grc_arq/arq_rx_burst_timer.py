"""Gives every frame a transmit time a little in the future, so the USRP has the whole frame before it
starts sending (no underflow "U" inside a frame). Frames never overlap. Needs Sync = PC Clock in the USRP Sink."""
import time

import numpy as np
import pmt
from gnuradio import gr


class blk(gr.sync_block):
    """Burst Timer: adds a tx_time tag to every frame"""

    def __init__(self, delay=0.03, samp_rate=10e6):
        gr.sync_block.__init__(self, name="Burst Timer", in_sig=[np.complex64], out_sig=[np.complex64])
        self.delay, self.samp_rate = delay, samp_rate
        self._free = 0.0                      # time when the previous frame has left the antenna

    def work(self, input_items, output_items):
        n = len(output_items[0])
        output_items[0][:] = input_items[0][:n]
        for t in self.get_tags_in_window(0, 0, n, pmt.intern("packet_len")):
            at = max(time.time() + self.delay, self._free)
            self._free = at + pmt.to_long(t.value) / float(self.samp_rate) + 0.0002
            full = int(at)
            self.add_item_tag(0, t.offset, pmt.intern("tx_time"),
                              pmt.make_tuple(pmt.from_uint64(full), pmt.from_double(at - full)))
        return n
