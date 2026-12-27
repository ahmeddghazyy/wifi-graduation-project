#!/usr/bin/env python3
"""Measure link_turbo.py on the boards: prepare once, then several kinds of send.
  bench_turbo.py [--images K] [--n N] [--file F] [options for link_turbo.py on both boards]"""
import os, statistics, sys, time
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_turbo


def opt(args, name, value):
    if name in args:
        i = args.index(name); value = int(args[i + 1]); del args[i:i + 2]
    return value


def measure(s, slots, n):
    rows = [s.send(slots, fetch=False) for _ in range(n)]
    print("\n #  same  rounds | command -> ACK | received (after its first sample) | bad FCS, repaired")
    for i, r in enumerate(rows):
        print("%2d  %-5s  %d     |    %.3f s     |   %.3f s   | %d, %d" % (i + 1, r["same"], r["tx"]["rounds"], r["tx"]["total"], max(f["after"] for f in r["files"]), r["rx"]["bad"], sum(f["repaired"] for f in r["files"])))
    v = [r["tx"]["total"] for r in rows]; size = sum(len(s.items[x]["data"]) for x in slots)
    print("RESULT: %d of %d identical; %d file(s), %d bytes: median %.3f s, best %.3f, worst %.3f = %.2f Mbit/s"
          % (sum(r["same"] for r in rows), n, len(slots), size, statistics.median(v), min(v), max(v), size * 8e-6 / statistics.median(v)))


def main():
    args = sys.argv[1:]; many = "--both" in args; args = [x for x in args if x != "--both"]; n, k = opt(args, "--n", 10), opt(args, "--images", 1)
    first = args.pop(args.index("--file") + 1) if "--file" in args else "/home/ahmed/Graduation Project 2/input.png"; args = [x for x in args if x != "--file"]
    s = run_turbo.Turbo(args, True)
    try:
        slots = [s.load(first)]
        for i in range(1, k):                                     # different content every time, about the same size
            p = "/dev/shm/_bench%d.bin" % i; open(p, "wb").write(os.urandom(67476)); slots.append(s.load(p)); os.remove(p)
        t = s.items[0]["times"]; print("\nprepared: %d file(s); one image: encrypt %.1f ms, parity %.0f, FPGA IQ %.0f, scale %.0f, all %.0f ms, %d packets + %d reserve\n"
                                       % (k, t["encrypt"] * 1e3, t["parity"] * 1e3, t["iq"] * 1e3, t["scale"] * 1e3, t["total"] * 1e3, t["packets"], t["reserve"]))
        for use in ([slots[:1], slots] if many else [slots]):
            measure(s, use, n)
    finally:
        s.close(); time.sleep(0.3)


if __name__ == "__main__":
    main()
