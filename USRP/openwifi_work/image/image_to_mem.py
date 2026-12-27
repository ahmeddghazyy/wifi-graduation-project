#!/usr/bin/env python3
"""Split a file into chunks and write one openofdm_tx .mem file per packet (HT, 20 MHz, 1 stream).

.mem layout (read from dot11_tx.v): 64-bit hex words
  word 0   : L-SIG, bits 0-23; bit 24 = 1 means HT packet           (dot11_tx.v:239-252)
  word 1   : HT-SIG1 in bits 0-23, HT-SIG2 in bits 24-47            (dot11_tx.v:279-296)
  word 2.. : PSDU bytes, 8 per word, first byte in bits 7:0. The last 4 bytes of the PSDU
             (the FCS) are NOT in the file: dot11_tx computes and appends them (line 326).

PSDU = 24-byte 802.11 data MAC header + [chunk index u16 LE][total chunks u16 LE] + data + FCS, exactly as
graduation-fpga pynq_tx_image.py make_packets(): data frame, addr1 broadcast, addr2 = addr3 = 00:11:22:33:44:55.

Examples:
  python3 image_to_mem.py --selftest
  python3 image_to_mem.py --file "/home/ahmed/Graduation Project 2/input.png" --outdir mem --mcs 7 --sgi 1 --chunk 1024
"""
import argparse, hashlib, json, math, os, struct, sys

NDBPS = [26, 52, 78, 104, 156, 208, 234, 260]
MAC = bytes([0x08, 0x00, 0x00, 0x00]) + b"\xff" * 6 + bytes.fromhex("001122334455") * 2   # = pynq_tx_image.MAC_HDR
VEC = "/home/ahmed/openwifi_work/ip/openofdm_tx/unit_test/test_vec/"

def ht_sig_crc(bits34):
    c = 0xFF
    for b in bits34:
        fb = ((c >> 7) & 1) ^ b
        c = (c << 1) & 0xFF
        if fb:
            c ^= 0x07                      # x^8 + x^2 + x + 1
    return c ^ 0xFF

def ht_sig(mcs, length, sgi, flags):
    v = mcs | (length << 8)                # HT-SIG1: MCS[6:0], CBW=0, length[23:8]
    v |= (flags | (sgi << 7)) << 24        # HT-SIG2: smoothing, not-sounding, reserved=1, ..., SGI
    crc = ht_sig_crc([(v >> i) & 1 for i in range(34)])
    for i in range(8):                     # C7 goes first, in HT-SIG2 bit 10
        v |= ((crc >> (7 - i)) & 1) << (34 + i)
    return v

def n_sym(mcs, length):
    return math.ceil((16 + 8 * length + 6) / NDBPS[mcs])

def l_sig(mcs, length, sgi):
    t = n_sym(mcs, length) * (3.6 if sgi else 4.0)
    txtime = 20 + 8 + 4 + 4 + 4 * math.ceil(round(t / 4, 6))      # legacy + HT-SIG + HT-STF + HT-LTF + data (us)
    v = 0b1011 | ((math.ceil((txtime - 20) / 4) * 3 - 3) << 5)    # 6 Mbps
    v |= (bin(v).count("1") & 1) << 17                            # even parity
    return v | (1 << 24)                                          # HT flag for dot11_tx

def selftest():
    ok = True
    for f, check_lsig in (("tx_intf", False), ("ht_tx_intf_mem_mcs7_gi1_aggr0_byte100", True),
                          ("ht_tx_intf_mem_mcs7_gi1_aggr0_byte8176", True)):
        w = [int(x, 16) for x in open(VEC + f + ".mem").read().split()[:2]]
        mcs, length = w[1] & 0x7F, (w[1] >> 8) & 0xFFFF
        low = (w[1] >> 24) & 0xFF
        r_ht = ht_sig(mcs, length, low >> 7, low & 0x7F) == w[1]
        r_l = l_sig(mcs, length, low >> 7) == w[0]
        ok &= r_ht and (r_l or not check_lsig)
        print(f"{f}: MCS{mcs} len {length} SGI {low >> 7}  HT-SIG {'match' if r_ht else 'DIFF'}  "
              f"L-SIG {'match' if r_l else 'differs' + ('' if check_lsig else ' (known: repo vector uses another L-SIG length)')}")
    print("SELFTEST", "PASS" if ok else "FAIL")
    return ok

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--selftest", action="store_true")
    p.add_argument("--file"); p.add_argument("--outdir")
    p.add_argument("--mcs", type=int, default=7, choices=range(8))   # graduation-fpga: HT MCS7, short GI
    p.add_argument("--sgi", type=int, default=1, choices=(0, 1))
    p.add_argument("--chunk", type=int, default=1024)   # PSDU 1058 B = 3096 samples: fits the 4095-sample side_ch capture
    p.add_argument("--max-chunks", type=int, default=0, help="only write the first N packets (quick test)")
    a = p.parse_args()
    if a.selftest:
        sys.exit(0 if selftest() else 1)
    data = open(a.file, "rb").read()
    total = math.ceil(len(data) / a.chunk)
    os.makedirs(a.outdir, exist_ok=True)
    n = min(total, a.max_chunks) if a.max_chunks else total
    sizes = []
    for k in range(n):
        body = MAC + struct.pack("<H", (k & 0xFFF) << 4) + struct.pack("<HH", k, total) + data[k * a.chunk:(k + 1) * a.chunk]
        length = len(body) + 4
        words = [l_sig(a.mcs, length, a.sgi), ht_sig(a.mcs, length, a.sgi, 0x07)]
        pad = body + bytes(-len(body) % 8)
        words += [int.from_bytes(pad[i:i + 8], "little") for i in range(0, len(pad), 8)]
        words.append(0)
        if len(words) > 1024:
            sys.exit("packet too long for the 1024-word TX memory")
        open(os.path.join(a.outdir, f"pkt_{k:04d}.mem"), "w").write("\n".join(f"{w:016x}" for w in words) + "\n")
        sizes.append(720 + n_sym(a.mcs, length) * (72 if a.sgi else 80))
    json.dump({"file": a.file, "bytes": len(data), "md5": hashlib.md5(data).hexdigest(), "total": total, "packets": n,
               "chunk": a.chunk, "mcs": a.mcs, "sgi": a.sgi, "samples": sizes}, open(os.path.join(a.outdir, "info.json"), "w"))
    print(f"{a.file}: {len(data)} bytes -> {n}/{total} packets, MCS{a.mcs} {'SGI' if a.sgi else 'LGI'}, "
          f"{sizes[0]} samples in the first packet, {sizes[-1]} in the last")

main()
