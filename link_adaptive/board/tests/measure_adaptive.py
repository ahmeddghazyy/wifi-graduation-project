"""Measures the last finished transmission of link_adaptive.py for the report. Runs on the RX board after the last Block ACK.

    python3 measure_adaptive.py <slots in sending order, e.g. 0,1,2>       ->  one line: MEASURED {json}

Same values as measure.py of the first system (its functions are used), for trains whose MCS changes from block to block:
  SNR   of every packet, from its two training symbols, in C (fastops.ltf)
  BER   the damaged packets are compared bit by bit with the right ones (known after the repair, the MD5 is correct)
"first transmission" = the first round of every block."""
import json
import math
import pickle
import sys

import numpy as np

import fastops
import measure as M
from link import WORK


def true_packets(blob, t, numbers):
    """The right content of these packets of a block (data or parity) -> uint8 [len(numbers), pay]"""
    k, pay = t["k"], t["pay"]
    d = np.frombuffer(blob[t["off"]:t["off"] + k * pay].ljust(k * pay, b"\0"), np.uint8).reshape(k, pay)
    par = [n - k for n in numbers if n >= k]
    p = iter(fastops.matmul(fastops.COEF[par, :k], d)) if par else None
    return np.array([d[n] if n < k else next(p) for n in numbers], np.uint8).reshape(len(numbers), pay)


def place(trains, period, pre, min_bursts):
    """Every train gets: numbers = the packet number of every burst in it, round one = the first train of its block."""
    seen, after = set(), {}
    for i, t in enumerate(trains):                               # nothing of it was readable: it was the block that was sent again next
        if "no" not in t:
            t.update({k: v for k, v in next((x for x in trains[i + 1:] if "no" in x), {}).items() if k in ("slot", "no", "k", "first", "off", "pay")})
    out = []
    for t in trains:
        if "no" not in t:
            continue
        key, got = (t["slot"], t["no"]), t["got"]
        bursts = max(1, (t["end"] - t["start"] - 2 * pre) // period + 1)
        t["one"] = key not in seen
        if t["one"] or got and max(got) < t["first"]:            # the whole block (short ones several times in a row)
            numbers = list(range(t["first"])) * max(1, -(-min_bursts // t["first"]))
        else:                                                    # more parity, numbered on from the last one sent
            numbers = list(range(after.get(key, t["first"]), after.get(key, t["first"]) + bursts))
            if got and not set(got) <= set(numbers):
                numbers = list(range(min(got), min(got) + bursts))
        if numbers[-1] >= t["first"]:
            after[key] = numbers[-1] + 1
        seen.add(key)
        t["numbers"] = numbers
        out.append(t)
    return out


def measure(job, order, tape=None):
    fs, period, ref = job["rate"], int(round(job["interval"] * 1e-3 * job["rate"])), M.reference().astype(np.complex64)
    blobs = job["blobs"]
    files = {s: dict(slot=s, blob=len(blobs[s]), data=0, first=0, got=0, got_data=0) for s in order}
    trains = [t for t in place(job["trains"], period, job["pre"], job["min_bursts"]) if t["slot"] in files]
    points, cfo, level, noise, used = [], [], [], [], {}
    err_bits = all_bits = matched = lost_bits = 0
    for number, t in enumerate(trains):
        slot, pay, got = t["slot"], t["pay"], set(t["got"])
        mcs, f = job["pays"].index(pay), files[slot]
        used[mcs] = used.get(mcs, 0) + 1
        if t["one"]:
            miss = [n for n in range(t["first"]) if n not in got]
            damaged = {}
            if miss:
                m = true_packets(blobs[slot], t, miss)
                for b in t["broken"]:
                    if len(b) == job["header"] + pay:
                        e = M.ONES[np.bitwise_xor(m, np.frombuffer(b, np.uint8, offset=job["header"]))].sum(1)
                        j = int(np.argmin(e))
                        if e[j] < 0.25 * 8 * pay:
                            damaged[miss[j]] = min(int(e[j]), damaged.get(miss[j], 1 << 30))
                lost_bits += sum(int(M.ONES[m[i]].sum()) for i, n in enumerate(miss) if n < t["k"])      # without repair: a hole of zeros
            f["first"] += t["first"]
            f["data"] += t["k"]
            f["got"] += t["first"] - len(miss)
            f["got_data"] += sum(n < t["k"] for n in got)
            matched += len(damaged)
            err_bits += sum(damaged.values())
            all_bits += 8 * pay * (t["first"] - len(miss) + len(damaged))
        if tape is None or t["at"] is None:
            continue
        x = tape[2 * t["at"]:2 * (t["at"] + t["end"] - t["start"])]
        c = x[0::2].astype(np.float32) + 1j * x[1::2].astype(np.float32)
        begin, power = M.find_start(c, [M.samples_of(24 + job["header"] + pay, mcs)] * len(t["numbers"]), period)
        when, drift = (t["start"] - trains[0]["start"]) / fs * 1e3, 0
        for i, n in enumerate(t["numbers"]):
            at = begin + M.PAD + i * period + drift
            if at < 0 or at + 400 > len(c):
                continue
            r = fastops.ltf(x, at, fs, ref)
            if r is None:
                continue
            if n in got:
                drift += max(-4, min(4, r[2] - at))              # the clocks of the two USRPs differ a little
                cfo.append(r[1])
            points.append((round(when + i * job["interval"], 2), round(r[0], 2), int(n in got), slot, number + 1))
        level.append(np.percentile(power, 60))
        noise.append(np.percentile(power, 2))
    db = lambda v: float(10 * np.log10(max(np.median(v), 1e-3) / 127.0 ** 2)) if v else None
    n_data, sent, good = sum(8 * f["blob"] for f in files.values()), sum(f["first"] for f in files.values()), sum(f["got"] for f in files.values())
    main = max(used, key=lambda m: (used[m], m)) if used else 0
    out = dict(points=points, first_sent=sent, first_got=good, first_damaged=matched, first_missing=sent - good - matched, trains=len(trains), calls=job["calls"],
               cfo=float(np.median(cfo)) if cfo else None, level=db(level), noise=db(noise), ber_received=err_bits / float(all_bits) if all_bits else None,
               ber_first=lost_bits / float(n_data) if n_data else None, payload=job["pays"][main], mcs=main, used={str(k): v for k, v in used.items()},
               interval=job["interval"], freq=job["freq"], rate=fs)
    for s in order:
        if blobs[s][:4] == M.T.L.SEALED:
            c = blobs[s][16:]
            d = np.frombuffer(M.plain(job["out_dir"], s), np.uint8)
            files[s].update(entropy_file=M.entropy(d.tobytes()), entropy_cipher=M.entropy(c), changed=float(M.ONES[d ^ np.frombuffer(c, np.uint8)[32:32 + len(d)]].sum()) / (8 * len(d)))
    out["files"] = [files[s] for s in order]
    return out


def main():
    job = pickle.loads((WORK / "job.pkl").read_bytes())
    tape = WORK / "tape.bin"
    print("MEASURED " + json.dumps(measure(job, [int(x) for x in sys.argv[1].split(",")], np.memmap(str(tape), np.int8, mode="r").view(np.ndarray) if tape.exists() else None)))


if __name__ == "__main__":
    main()
