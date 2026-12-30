#!/usr/bin/env python3
"""prepare_auto.sh: measure the radio signal, choose the receiver gain, then prepare the whole folder as prepare_all.sh does (MCS5).
Why: on 30 Dec 2026 the antennas were closer, the old fixed gain 0.85 clipped (level -3.6 dBFS) and no MCS5 send came through; 0.60 gave 11/11 files.
prepare_auto.sh [folder] [options for link_turbo.py]"""
import os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import demo, folder, run_quick

START, TARGET, OK_DB, RANGE_DB = 0.60, -13.0, 3.0, 31.5            # first gain; wanted level in dBFS; accepted distance; gain range of the USRP board


def level(gain):
    """One picture at MCS1 (arrives even when MCS5 does not). -> (level in dBFS, median SNR), or None when nothing useful arrived"""
    run_quick.Quick.FILES = [os.path.join(folder.FOLDER, "retina_01_original.png")]
    s = run_quick.Quick(["--mcs", "1", "--rx-gain", "%.2f" % gain, "--measure"], True)
    try:
        slot = sorted(s.items)[:1]
        s.send_groups(slot, False); m = s.measure(slot)
        q = sorted(p[1] for p in m["points"]) if m else []
        return (m["level"], q[len(q) // 2]) if q else None
    except RuntimeError as e:
        print("  no result with gain %.2f: %s" % (gain, e), flush=True)
        if "gave up" not in str(e) and "nothing within" not in str(e): raise
    finally:
        s.close()


def choose(measure=level):
    for gain in (START, 0.30, 0.95):                               # normal, very close together, far apart
        r = measure(gain)
        if r: break
    else:
        return None
    new = gain if abs(r[0] - TARGET) <= OK_DB else min(1.0, max(0.0, round((gain + (TARGET - r[0]) / RANGE_DB) * 20) / 20))
    print("\n  SIGNAL: level %.1f dBFS (wanted about %.0f), SNR %.1f dB  ->  receiver gain %.2f\n" % (r[0], TARGET, r[1], new), flush=True)
    return new


if __name__ == "__main__":
    rest = sys.argv[1:]
    if (demo.ask(dict(op="status"), 5) or {}).get("ready"):
        sys.exit("already prepared: send with ./send_all.sh   (to measure the signal again: ./stop.sh first)")
    try:
        gain = choose()
    except RuntimeError as e:
        sys.exit("NOT READY: %s" % e)
    if gain is None:
        sys.exit("NOT READY: no signal between the two USRPs: check the antennas and that both USRPs are on")
    sys.argv = [sys.argv[0], "prepare"] + rest + ([] if "--mcs" in rest else ["--mcs", "5"]) + ["--rx-gain", "%.2f" % gain]
    sys.exit(folder.main())
