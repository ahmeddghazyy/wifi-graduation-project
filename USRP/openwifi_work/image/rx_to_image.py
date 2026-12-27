#!/usr/bin/env python3
"""Collect the PSDUs decoded by openofdm_rx (09_rx_batch.sh output), check them and rebuild the image.
A packet counts as good only if the Verilog FCS is OK AND a second CRC-32 done here in Python agrees.
Example: python3 rx_to_image.py --rx results/x/rx --info results/x/tx/mem/info.json --out results/x/received.png --ref input.png
"""
import argparse, glob, hashlib, json, struct, sys, zlib
import numpy as np
p = argparse.ArgumentParser()
p.add_argument("--rx", required=True); p.add_argument("--info", required=True)
p.add_argument("--out", required=True); p.add_argument("--ref", required=True)
a = p.parse_args()
info = json.load(open(a.info))
load = lambda f: [l.split() for l in open(f) if len(l.split()) > 1]
chunks, decoded, fcs_ok, py_bad, other = {}, 0, 0, 0, 0
for d in sorted(glob.glob(a.rx + "/job_*")):
    by = [(int(x[0]), int(x[1], 16)) for x in load(d + "/byte_out.txt")]
    hs = [(int(x[0]), int(x[1])) for x in load(d + "/ht_sig_out.txt")]
    prev = -1
    for x in load(d + "/fcs_out.txt"):
        t, ok = int(x[0]), int(x[1])
        decoded += 1
        sig = [s for (ti, s) in hs if prev < ti <= t]
        seg = bytes(b for (ti, b) in by if prev < ti <= t)
        prev = t
        if not ok or not sig:
            continue
        psdu = seg[-((sig[-1] >> 8) & 0xFFFF):]
        fcs_ok += 1
        if zlib.crc32(psdu[:-4]) != int.from_bytes(psdu[-4:], "little"):
            py_bad += 1; continue
        if psdu[4:10] != b"\xff" * 6 or psdu[10:22] != bytes.fromhex("001122334455") * 2:   # pynq_tx_image MAC_HDR
            other += 1; continue                       # somebody else's frame
        k, tot = struct.unpack("<HH", psdu[24:28])
        if tot == info["total"]:
            chunks[k] = psdu[28:-4]
n = info["packets"]
print(f"sent {n} | decoded {decoded} | Verilog FCS ok {fcs_ok} | Python CRC disagrees {py_bad} | other stations {other}")
print(f"image packets received {len(chunks)}/{n}   PER {100*(1-len(chunks)/n):.2f}%")
miss = [k for k in range(n) if k not in chunks]
if miss: print("missing packets:", miss)
ref = open(a.ref, "rb").read()[: n * info["chunk"]]
c = info["chunk"]
got = b"".join(chunks.get(k, bytes(len(ref[k*c:(k+1)*c]))) for k in range(n))
open(a.out, "wb").write(got)
same = len(got) == len(ref) and np.mean(np.frombuffer(got, np.uint8) == np.frombuffer(ref, np.uint8)) * 100
print(f"bytes {len(got)}/{len(ref)}  identical {same:.4f}%")
print("MD5 sent    ", hashlib.md5(ref).hexdigest()); print("MD5 received", hashlib.md5(got).hexdigest())
good = got == ref
print(("IMAGE 100% IDENTICAL" if n == info["total"] else f"FIRST {n} PACKETS 100% IDENTICAL") if good else "IMAGE NOT IDENTICAL")
sys.exit(0 if good else 1)
