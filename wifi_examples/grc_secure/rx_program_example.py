#!/usr/bin/env python3
"""RX laptop example. Replace fpga_decrypt() with the real FPGA program; the rest stays. Start it before the TX.

  python3 rx_program_example.py
"""
import hashlib

import gp2_link


def fpga_decrypt(data):                      # <<< STAND-IN, not secure, only to test the path
    ks = b"".join(hashlib.sha256(b"test-key" + i.to_bytes(8, "big")).digest() for i in range(len(data) // 32 + 1))
    return bytes(a ^ b for a, b in zip(data, ks))


if __name__ == "__main__":
    gp2_link.start_grc("wifi_rx_secure")
    try:
        for job in gp2_link.receive_from_grc():
            print("received", len(job.data), "bytes, decrypting...", flush=True)
            job.reply(fpga_decrypt(job.data), "png")
    except KeyboardInterrupt:
        pass
