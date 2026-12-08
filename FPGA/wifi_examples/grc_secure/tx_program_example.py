#!/usr/bin/env python3
"""TX laptop example. Replace fpga_encrypt() with the real FPGA program; the rest stays.

  python3 tx_program_example.py input.png
"""
import hashlib
import sys

import gp2_link


def fpga_encrypt(data):                      # <<< STAND-IN, not secure, only to test the path
    ks = b"".join(hashlib.sha256(b"test-key" + i.to_bytes(8, "big")).digest() for i in range(len(data) // 32 + 1))
    return bytes(a ^ b for a, b in zip(data, ks))


if __name__ == "__main__":
    image = open(sys.argv[1] if len(sys.argv) > 1 else "input.png", "rb").read()
    grc = gp2_link.start_grc("wifi_tx_secure")
    gp2_link.send_to_grc(fpga_encrypt(image), ext="bin")
    print("GRC is sending. Wait for 'CHUNK SENDER: done', then close the GRC window.")
    if grc:
        grc.wait()
