#!/usr/bin/env python3
"""measure.py against made-up receptions whose SNR, frequency offset, lost packets and bit errors are known exactly."""
import pickle, shutil, sys
from pathlib import Path
import numpy as np
sys.dont_write_bytecode = True
H = Path(__file__).resolve().parent
sys.path[:0] = [str(H), str(H / "../board/tests"), str(H / "../board/fpga")]
import link_turbo as T, measure as M, pynq_tx
TMP = Path("/tmp/_measure"); PAY = pynq_tx.max_chunk(7) + pynq_tx.HDR - 24 - T.H_PKT.size


def reception(rng, whole, snr_db, cfo, lead, ppm, burst_noise=()):
    period, ref = 5000, M.reference()
    n = lead + len(whole) * period + 9000
    x = np.zeros(n, complex)
    for i, w in enumerate(whole):
        ln = M.samples_of(27 if w is None else 24 + T.H_PKT.size + PAY, 0 if w is None else 7)
        b = (rng.normal(size=ln) + 1j * rng.normal(size=ln)) / 2 ** .5
        b[160:192], b[192:256], b[256:320] = ref[32:], ref, ref
        at = lead + M.PAD + int(round(i * period * (1 + ppm * 1e-6))); x[at:at + ln] += b
    x *= 30 * np.exp(2j * np.pi * cfo / 5e6 * np.arange(n))
    sigma = 30 * (64 / 52) ** .5 / 10 ** (snr_db / 20)             # per used subcarrier: power 1 sits in 52 of 64 bins
    x += sigma * (rng.normal(size=n) + 1j * rng.normal(size=n)) / 2 ** .5
    r = np.empty(2 * n, np.int8); r[0::2], r[1::2] = np.clip(np.round(x.real), -127, 127), np.clip(np.round(x.imag), -127, 127)
    return r


def main():
    bad = 0
    for snr_db, cfo, lead, ppm, n_lost, n_damaged, sizes in ((25, 3100, 1234, 4, 3, 5, [67476]), (18, -8000, 160, -6, 0, 2, [67476, 30000, 5000]), (12, 500, 4000, 2, 10, 20, [67476] * 10)):
        rng = np.random.default_rng(7); shutil.rmtree(TMP, ignore_errors=True); (TMP / "out").mkdir(parents=True); M.WORK = TMP
        a = dict(spare=.3, reserve=.12, mcs=7, fb_mcs=0, interval=1.0, freq=2.4e9, rate=5e6, out_dir=str(TMP / "out"))
        blobs, first, pk = {}, [], {}
        for s, n in enumerate(sizes):
            data = rng.integers(0, 256, n, dtype=np.uint8).tobytes(); (TMP / ("out/received_%d.png" % s)).write_bytes(data)
            blobs[s] = (b"abc", T.L.SEALED + bytes(12) + rng.integers(0, 256, 32 + n, dtype=np.uint8).tobytes())
            p, n1, _ = T.split(blobs[s][1], PAY, .3, .12); first += [(s, g, i) for g, i, _, _ in p[:n1]]; pk.update({(s, g, i): x for g, i, _, x in p})
        drop = [first[i] for i in rng.choice(len(first), n_lost + n_damaged, replace=False)]; flips, broken = 0, []
        for j, k in enumerate(drop[:n_damaged]):
            b = np.unpackbits(np.frombuffer(pk[k], np.uint8)); f = rng.choice(len(b), 40 + 10 * j, replace=False); b[f] ^= 1; flips += len(f)
            broken.append(bytes(rng.integers(0, 256, T.H_PKT.size, dtype=np.uint8)) + np.packbits(b).tobytes())
        reception(rng, [None, None] + first + [None], snr_db, cfo, lead, ppm).tofile(str(TMP / "train0.bin"))
        t = dict(first=0, end=1, got=[k for k in first if k not in drop], calls=3, seen=0, broken=broken + [b"xy"], samples=str(TMP / "train0.bin"))
        r = M.measure(pickle.loads(pickle.dumps(dict(trains=[t], blobs=blobs, args=a, payload=PAY))), list(range(len(sizes))))
        s = np.median([p[1] for p in r["points"]]); want = flips / (8. * PAY * (len(first) - n_lost)); lost = [p for p in r["points"] if p[2] == 0]
        good = (abs(s - snr_db) < .7 and abs(r["cfo"] - cfo) < 150 and len(r["points"]) == len(first) + 3 and len(lost) == len(drop)
                and r["first_got"] == len(first) - len(drop) and r["first_damaged"] == n_damaged and r["first_missing"] == n_lost and abs(r["ber_received"] / want - 1) < 1e-9
                and all(f["entropy_cipher"] > 7.9 and abs(f["changed"] - .5) < .01 for f in r["files"]))
        bad += not good
        print("%-5s SNR %.1f dB (true %d), offset %.0f Hz (true %d), %d packets: %d lost, %d damaged, BER %.3e (true %.3e)" % ("PASS" if good else "FAIL", s, snr_db, r["cfo"], cfo,
              len(first), r["first_missing"], r["first_damaged"], r["ber_received"], want))
    shutil.rmtree(TMP); print("RESULT:", "FAIL" if bad else "PASS"); sys.exit(bool(bad))


if __name__ == "__main__":
    main()
