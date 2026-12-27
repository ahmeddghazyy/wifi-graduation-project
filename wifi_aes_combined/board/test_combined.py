"""One bitstream, WiFi + AES: test everything on ONE ZC702 (PYNQ python 3.6, root). No USRP needed, nothing is transmitted.

    python3 test_combined.py [image]
The folder must hold: this file, board_test.py, aes_ctr_model.py (AES project), link.py,
pynq_common.py pynq_tx.py pynq_rx.py decode_rx_dma.py (WiFi) and the combined design as sys_stage5.bit + sys_stage5.hwh.
Steps: 1) the complete AES board test   2) WiFi: file -> IQ -> decode   3) image -> AES -> WiFi TX -> WiFi RX -> AES -> image
       4) AES result still right directly after WiFi used the PL, and the other way round
"""
import hashlib
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import aes_ctr_model as M
import board_test as B
import link

BAD = []


def check(name, ok, extra=""):
    if not ok:
        BAD.append(name)
    print("%-60s %s %s" % (name, "PASS" if ok else "FAIL", extra), flush=True)


def over_wifi(fpga, blob, mcs, work):
    """bytes -> packets -> openofdm_tx -> IQ file -> openofdm_rx -> bytes (None if a packet is missing), seconds."""
    chunk = fpga.max_payload(mcs) - 4
    parts = [blob[i:i + chunk] for i in range(0, len(blob), chunk)]
    t0 = time.time()
    fpga.make([i.to_bytes(4, "big") + p for i, p in enumerate(parts)], mcs, work)
    t1 = time.time()
    iq = work / "tx_iq.bin"
    out, seen, bad = fpga.decode((str(iq), 0, os.path.getsize(str(iq)) // 4, 4200.0))
    t2 = time.time()
    got = {int.from_bytes(p[:4], "big"): p[4:] for p in out}
    ok = sorted(got) == list(range(len(parts)))
    return (b"".join(got[i] for i in range(len(parts))) if ok else None), len(got), len(parts), t1 - t0, t2 - t1


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else str(HERE / "input.png")
    image = open(path, "rb").read()
    t = time.time()
    fpga = link.Fpga(HERE, 2412)                       # loads sys_stage5.bit of this folder = the combined design
    print("bitstream loaded in %.1f s" % (time.time() - t), flush=True)
    from pynq import MMIO, allocate
    enc = B.Encryptor(MMIO(B.DMA_BASE, 0x1000), MMIO(B.AES_BASE, 0x1000), allocate, max(len(image), B.CHUNK + 1))
    print("--- 1) AES")
    check("AES board test", B.run(enc, image) == 0)
    print("--- 2) WiFi")
    work = Path("/dev/shm/combined")
    for mcs in (4, 7):
        got, n, total, ta, tb = over_wifi(fpga, image, mcs, work)
        check("WiFi FPGA loopback MCS%d, %d packets" % (mcs, total), got == image, "%d/%d, TX %.2f s, RX %.2f s" % (n, total, ta, tb))
    print("--- 3) image -> AES -> WiFi -> AES -> image")
    iv = M.derive_iv(image)
    t = time.time()
    ct, da = enc.crypt(image, iv)
    got, n, total, ta, tb = over_wifi(fpga, ct, 4, work)
    pt, db = enc.crypt(got, iv) if got else (b"", 0)
    check("decrypted image = original", pt == image, "md5 %s" % hashlib.md5(pt).hexdigest())
    check("what went over WiFi is not the image", ct != image and ct[:4] != image[:4])
    print("time: encrypt %.2f ms, WiFi TX %.2f s, WiFi RX %.2f s, decrypt %.2f ms, all %.2f s"
          % (da * 1e3, ta, tb, db * 1e3, time.time() - t))
    print("--- 4) the two blocks do not disturb each other")
    ok = True
    for k in range(5):
        data = image[k * 1000:k * 1000 + 5000 + k]
        c1, _ = enc.crypt(data, iv)
        got, n, total, _, _ = over_wifi(fpga, c1, 7, work)
        ok = ok and got == c1 and enc.crypt(got, iv)[0] == data
    check("5 x (AES, WiFi, AES) alternating", ok)
    print("RESULT: %s" % ("PASS" if not BAD else "FAIL: " + ", ".join(BAD)))
    sys.exit(1 if BAD else 0)


if __name__ == "__main__":
    main()
