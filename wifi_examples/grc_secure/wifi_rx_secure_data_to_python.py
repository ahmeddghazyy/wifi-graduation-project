"""Gives every complete received file to a Python program on this laptop, waits for the image it
sends back and passes it on. If the program is not running yet it keeps trying.

message   "GP2L" | flags u8 (1 = encrypted) | length u32 | extension (8) | bytes      (same format back, length 0 = no image)
"""
import queue
import socket
import struct
import threading
import time

import pmt
from gnuradio import gr


def recv_exact(c, n):
    b = bytearray()
    while len(b) < n:
        x = c.recv(min(65536, n - len(b)))
        if not x:
            raise ConnectionError("the program closed the connection without an answer")
        b += x
    return bytes(b)


class blk(gr.basic_block):
    """Data To Python: hands the received data to the decryption program"""

    def __init__(self, port=53002, reply_timeout_s=300.0):
        gr.basic_block.__init__(self, name="Data To Python", in_sig=None, out_sig=None)
        self.port, self.reply_timeout_s = port, reply_timeout_s
        self.message_port_register_in(pmt.intern("in"))
        self.message_port_register_out(pmt.intern("out"))
        self.set_msg_handler(pmt.intern("in"), self.handle)
        self._q, self._halt = queue.Queue(), threading.Event()

    def start(self):
        self._halt.clear()
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def stop(self):
        self._halt.set()
        return True

    def handle(self, msg):
        self._q.put(msg)

    def _run(self):
        while not self._halt.is_set():
            try:
                msg = self._q.get(timeout=0.3)
            except queue.Empty:
                continue
            try:
                self._one(msg)
            except Exception as e:  # noqa: BLE001 - report it, the radio keeps running
                print("\nDATA TO PYTHON: %s (the received file is saved)" % e, flush=True)

    def _connect(self):
        told = False
        while not self._halt.is_set():
            try:
                return socket.create_connection(("127.0.0.1", self.port), timeout=2)
            except OSError:
                if not told:
                    told = True
                    print("\nDATA TO PYTHON: waiting for the decryption program on port %d" % self.port, flush=True)
                time.sleep(0.5)
        raise ConnectionError("stopped before the program was ready")

    def _one(self, msg):
        meta, data = pmt.car(msg), bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        ext = pmt.symbol_to_string(pmt.dict_ref(meta, pmt.intern("ext"), pmt.intern("bin")))
        enc = pmt.to_bool(pmt.dict_ref(meta, pmt.intern("enc"), pmt.PMT_F))
        with self._connect() as c:
            c.sendall(struct.pack(">4sBI8s", b"GP2L", int(enc), len(data), ext.encode()[:8]) + data)
            print("\nDATA TO PYTHON: sent %d bytes%s, waiting for the image" % (len(data), " (ENCRYPTED)" if enc else ""), flush=True)
            t = time.time()
            c.settimeout(self.reply_timeout_s)
            magic, _, n, rext = struct.unpack(">4sBI8s", recv_exact(c, 17))
            if magic != b"GP2L":
                raise ValueError("unexpected answer from the program")
            img = recv_exact(c, n) if n else b""
        if not img:
            print("\nDATA TO PYTHON: the program took the data and sent no image back", flush=True)
            return
        print("\nDATA TO PYTHON: image back after %.2f s, %d bytes" % (time.time() - t, n), flush=True)
        meta = pmt.dict_add(meta, pmt.intern("ext"), pmt.intern(rext.rstrip(b"\0").decode("ascii", "replace") or "png"))
        self.message_port_pub(pmt.intern("out"), pmt.cons(meta, pmt.init_u8vector(len(img), list(img))))
