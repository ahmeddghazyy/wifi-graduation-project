#!/usr/bin/env python3
"""Everything in one folder, whatever it is (default: retina_images).     prepare_all.sh / send_all.sh [folder]     prepare also: --mcs 5 (weak or changing signal)
send: a file that was added or changed after prepare_all.sh is prepared first. More than BATCH bytes are sent and reported in several parts."""
import os, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import demo, quick                                                 # quick: demo's background program = the fast one
FOLDER, LIMIT, BATCH, MANY = os.path.join(demo.ROOT, "retina_images"), 2000000, 4000000, 40
NOT_DATA = ("SOURCES.md",)                                         # where the pictures come from (licences)


def files_of(folder):
    out = []
    for n in sorted(os.listdir(folder)):
        p = os.path.join(folder, n)
        if n.startswith(".") or n in NOT_DATA:
            continue
        why = "a folder" if not os.path.isfile(p) else "empty" if not os.path.getsize(p) else "%.1f MB, at most 2 MB per file" % (os.path.getsize(p) / 1e6) if os.path.getsize(p) > LIMIT else None
        if why: print("  NOT SENT  %s (%s)" % (n, why))
        else: out.append(p)
    return out


def batches(files):
    out, size = [[]], 0
    for f in files:
        n = os.path.getsize(f)
        if out[-1] and (size + n > BATCH or len(out[-1]) == MANY):
            out.append([]); size = 0
        out[-1].append(f); size += n
    return out


def main():
    cmd, rest = sys.argv[1], sys.argv[2:]
    folder = os.path.abspath(rest.pop(0)) if rest and not rest[0].startswith("-") else FOLDER      # what is left: options for prepare, e.g. --mcs 5
    if rest and cmd != "prepare": sys.exit("options belong to ./prepare_all.sh")
    if rest and (demo.ask(dict(op="status"), 120) or {}).get("ready"): sys.exit("already prepared with its own options: run ./stop.sh first")
    if not os.path.isdir(folder): sys.exit("no such folder: " + folder)
    files = files_of(folder)
    if not files: sys.exit("nothing to send in " + folder)
    print("%d file(s), %.0f kB in %s" % (len(files), sum(map(os.path.getsize, files)) / 1e3, folder), flush=True)
    if cmd == "prepare":
        rc = demo.prepare(files + rest)
        if not rc: print("Send everything in the folder with:  ./send_all.sh")
        return rc
    if not (demo.ask(dict(op="status"), 120) or {}).get("ready"):
        print("nothing is prepared: run ./prepare_all.sh first"); return 1
    ask, got, parts = demo.ask, [], batches(files)
    demo.ask = lambda q: got.append(ask(q, 600)) or got[-1]
    for b in parts:
        print("  sending; then the received files are copied to the laptop over USB (about %.0f s) ..." % (sum(map(os.path.getsize, b)) / 7e4), flush=True)
        if demo.send(b): return 1
        p = got[-1]["tx"].get("parts")
        if p: print("  Sent as %d transmissions directly one after the other: %s s" % (len(p), " + ".join("%.2f" % x for x in p)))
    if len(parts) > 1:
        print("\n  ALL %d FILES: %.2f s in %d parts" % (len(files), sum(r["tx"]["total"] for r in got), len(parts)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
