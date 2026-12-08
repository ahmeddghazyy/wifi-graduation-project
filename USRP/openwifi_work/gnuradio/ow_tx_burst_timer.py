"""Gives every burst a transmit time in the future (needs Sync = PC Clock in the USRP Sink):
the USRP has the whole packet before it starts, so no underflow "U" inside a packet, and packets start
at least interval_ms apart. Same idea as the Burst Timer of grc_5ghz, which fixed its underflows."""
import time

import numpy as np
import pmt
from gnuradio import gr


class blk(gr.sync_block):
    """Burst Timer: adds a tx_time tag to every burst"""

    def __init__(self, delay=0.1, interval_ms=2.0, samp_rate=20e6):
        gr.sync_block.__init__(self, name="Burst Timer", in_sig=[np.complex64], out_sig=[np.complex64])
        self.delay, self.interval, self.samp_rate = delay, interval_ms * 1e-3, samp_rate
        self._next = 0.0

    def work(self, input_items, output_items):
        n = len(output_items[0])
        output_items[0][:] = input_items[0][:n]
        for t in self.get_tags_in_window(0, 0, n, pmt.intern("packet_len")):
            at = max(time.time() + self.delay, self._next)
            self._next = at + max(self.interval, pmt.to_long(t.value) / float(self.samp_rate) + 0.0002)
            full = int(at)
            self.add_item_tag(0, t.offset, pmt.intern("tx_time"),
                              pmt.make_tuple(pmt.from_uint64(full), pmt.from_double(at - full)))
        return n
