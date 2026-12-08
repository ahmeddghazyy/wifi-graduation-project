"""Saves the decrypted image, compares it with the original picture and opens it."""
import io
import os
import subprocess

import pmt
from gnuradio import gr


class blk(gr.basic_block):
    """Image Viewer: saves the decrypted image, compares it with the original and opens it"""

    def __init__(self, original="/home/ahmed/Graduation Project 2/wifi_examples/grc_secure/input.png", open_image=True):
        gr.basic_block.__init__(self, name="Image Viewer", in_sig=None, out_sig=None)
        self.original, self.open_image = original, open_image
        self.message_port_register_in(pmt.intern("in"))
        self.set_msg_handler(pmt.intern("in"), self.handle)

    def compare(self, data):
        """(is it an image, text)"""
        try:
            import numpy as np
            from PIL import Image
        except ImportError:
            return True, "(Pillow/numpy missing: not checked)"
        try:
            a = np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))
        except Exception:  # noqa: BLE001 - any decoder error means it is not an image
            return False, "NOT A VALID IMAGE (wrong key or still encrypted?)"
        try:
            ref = open(os.path.expanduser(self.original), "rb").read()
            b = np.asarray(Image.open(io.BytesIO(ref)).convert("RGB"))
        except Exception:  # noqa: BLE001
            return True, "%dx%d (no original to compare with)" % a.shape[1::-1]
        if a.shape != b.shape:
            return True, "size %dx%d, original %dx%d" % (a.shape[1::-1] + b.shape[1::-1])
        mse = float(((a.astype(float) - b.astype(float)) ** 2).mean())
        if mse == 0:
            return True, "100%% of the pixels equal to the original%s" % (" (file identical too)" if data == ref else "")
        return True, "PSNR %.2f dB against the original (the AI codec is lossy, so not 100%% equal)" % (10 * np.log10(255.0 ** 2 / mse))

    def handle(self, msg):
        meta, data = pmt.car(msg), bytes(pmt.u8vector_elements(pmt.cdr(msg)))
        get = lambda k, d: pmt.symbol_to_string(pmt.dict_ref(meta, pmt.intern(k), pmt.intern(d)))
        path = get("base", "/tmp/received") + "_image." + (get("ext", "png") or "png")
        with open(path, "wb") as f:
            f.write(data)
        valid, text = self.compare(data)
        print("\nIMAGE VIEWER: %s -> %s" % (text, path), flush=True)
        if self.open_image and valid:
            try:
                subprocess.Popen(["xdg-open", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError as e:
                print("\nIMAGE VIEWER: could not open it: %s" % e, flush=True)
