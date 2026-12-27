#!/usr/bin/env python3
"""Raw steps of time_report.py -> timings.json + timings.txt: every step in order.    time_table.py [folder]    default: the newest
Boards and laptop have different clocks. Preparation: offset measured over the console (+- 20 ms TX, +- 60 ms RX). Sending: the two
boards are lined up per send with the radio itself: first sample on the air (TX) = first sample received (RX), about +- 1 ms."""
import glob, json, os, statistics as st, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
med = lambda v: st.median(v) if v else 0.0


def read(p): return sorted((json.loads(x) for x in open(p)), key=lambda e: (e[1], -e[2]))
def inside(ev, a, name=None): return [e for e in ev if a[1] <= e[1] and e[2] <= a[2] + 1e-6 and e is not a and (name is None or e[0] == name)]
def total(ev): return sum(e[2] - e[1] for e in ev)


def one_send(s, tx, rx):
    """One transmission -> its steps one after the other (they add up to the total) and the work on the RX board next to them."""
    p = inside(tx, s); out = [e for e in p if e[0] == "radio send"]
    if len(out) != 1: return None                                  # a second round: not a normal send
    r = out[0]; first = r[1] + r[3][2]; air = r[3][1]
    done = [e for e in p if e[0] == "parse_feed" and e[3]][-1][2]
    heard = [e for e in p if e[0] == "listen" and e[3]][-1]
    # the RX train that began at `first`: the offsets are the same for all sends within a few ms, so the caller gives rx already shifted
    seg = [e for e in rx if e[0] == "listen" and e[3] and abs(e[3][4] - first) < .5 and e[2] < done + .5]
    if not seg: return None
    d = first - min(seg, key=lambda e: abs(e[3][4] - first))[3][4]; q = [[e[0], e[1] + d, e[2] + d, e[3]] for e in rx if first - .1 < e[1] + d < done + .05]
    fin = [e for e in q if e[0] == "finish"]; dec = [e for e in q if e[0] == "decode"]; ans = [e for e in q if e[0] == "radio send"][-1]; end = max(e[2] for e in fin)
    on = ans[1] + ans[3][2]; last = max(fin, key=lambda e: e[2]); W = {k: total([e for e in q if e[0] == k]) for k in ("widen8", "go", "frames")}; D = total(dec)
    wait = 0.0                                                     # FPGA receiver at work: from the start of the DMA to its end
    for a in dec:
        g, f = inside(q, a, "go"), inside(q, a, "frames"); wait += sum(y[1] - x[2] for x, y in zip(g[1::2], f))
    rep, op, un = (total([e for e in q if e[0] == k]) for k in ("recover", "open", "unpack_file")); F = total(fin)
    return dict(total=done - s[1], steps=dict(command=first - s[1], air=air, rx_rest=last[1] - (first + air), finish_last=last[2] - last[1], answer=on - last[2], ack=done - on),
                rx=dict(decode=D, copy=W["widen8"], fpga=wait, frames=W["frames"], parse=D - W["widen8"] - W["frames"] - W["go"] - wait, dma=W["go"], finish=F, repair=rep, decrypt=op, md5=un, save=F - rep - op - un,
                        pieces=len(dec), first_file=min(e[2] for e in fin) - first), tx=dict(answer_wait=heard[2] - on, answer_decode=done - heard[2]), files=len(fin))


def main():
    D = sys.argv[1] if len(sys.argv) > 1 else sorted(glob.glob(ROOT + "/time_reports/*/"))[-1]
    lap, B = read(D + "/laptop.jsonl"), {r: read("%s/%s.jsonl" % (D, r)) for r in ("tx", "rx")}
    for r in B:
        o = min((e[3][2], e[3][1]) for e in lap if e[0] == "clock" and e[3][0] == r)[1]
        B[r] = [[e[0], e[1] - o, e[2] - o, [*e[3][:4], e[3][4] - o] if e[0] == "listen" and e[3] else e[3]] for e in B[r]]
    tx, rx = B["tx"], B["rx"]; J, z = dict(folder=os.path.basename(D.rstrip("/"))), min(e[1] for e in lap)
    one = lambda n, w=None: next(e for e in lap if e[0] == n and (w is None or e[3] == w)); dur = lambda e: e[2] - e[1]
    prep, find, load = one("command: prepare"), one("find_boards"), [e for e in lap if e[0] == "load" and dur(e) > .1]
    start = {r: {e[0][7:]: [round(e[1] - z, 3), round(dur(e), 3)] for e in B[r] if e[0].startswith("start: ")} for r in B}
    warm = [e for e in lap if e[0] == "send" and e[2] < prep[2]]; ready = max(e[2] for e in lap if e[0] == "board program")
    sw = sum(max(0, e[2] - max(e[1], ready)) for e in lap if e[0] == "clock" and e[1] < prep[2])     # the rest ran while a board was still starting
    J["prepare"] = dict(total=dur(prep), find_boards=dur(find), logins={e[3]: dur(e) for e in lap if e[0] == "board login"}, console=max(dur(e) for e in lap if e[0] == "console"), check_aes=max(dur(e) for e in lap if e[0] == "check aes files"),
                        programs=max(dur(e) for e in lap if e[0] == "board program"), start=start, files=total(load), test_sends=total(warm), stopwatch=sw)
    it = [e for e in tx if e[0] == "item"]; J["file"] = []
    for l, i in zip(load, it):
        q = inside(tx, i); g = lambda k: total([e for e in q if e[0] == k]); c = [e for e in q if e[0] == "crypt"][0]
        copy = [e for e in lap if e[0] == "copy to board" and l[1] <= e[1] and e[2] <= l[2]][0]
        J["file"].append(dict(name=l[3], bytes=copy[3][2], total=dur(l), copy=dur(copy), board=dur(i), read_md5=g("pack_file"), iv=g("derive_iv"), aes=c[3], aes_all=dur(c), parity=g("parity"), split=g("split"), iq=g("make"),
                              packets=[e for e in q if e[0] == "make"][0][3], scale=g("call"), wait=dur(l) - dur(copy) - dur(i)))
    many = max(len(e[3]) for e in tx if e[0] == "send_items"); J["send"] = {}
    for key, n in (("one", 1), ("all", many)):
        s = [e for e in tx if e[0] == "send_items" and len(e[3]) == n and e[1] > warm[-1][2] - .1]; v = [x for x in (one_send(e, tx, rx) for e in s) if x]
        whole = [[e2 for e2 in inside(tx, e, "parse_feed") if e2[3]][-1][2] - e[1] for e in s]; rounds = [len(inside(tx, e, "radio send")) for e in s]
        if not v: continue
        m = min(v, key=lambda x: abs(x["total"] - med([y["total"] for y in v])))          # a real send, the one in the middle
        J["send"][key] = dict(n=len(s), totals=whole, rounds=rounds, middle=m, median={k: {a: med([x[k][a] for x in v]) for a in m[k]} for k in ("steps", "rx", "tx")})
        cmd = one("command: send " + key); later = [e for e in lap if e[1] >= cmd[1] and e[1] < (one("wait for pictures")[2] if key == "one" else 1e18)]
        w = [e for e in later if e[0] == "wait for pictures"][0]; later = [e for e in later if e[2] <= w[2] + .01]; lt = lambda k: total([e for e in later if e[0] == k])
        J["send"][key]["laptop"] = dict(command=dur(cmd), copy_back=total([e for e in later if e[0] == "copy to laptop" and "received" in e[3][1]]), measure=lt("measure"), encrypted=lt("fetch encrypted"), save=lt("singles"), picture=lt("picture"), report=lt("report"), whole=w[2] - cmd[1])
    J["stop"] = dict(total=dur(one("command: stop")) - dur(one("stopwatch: fetch")), close=dur(one("close")))
    json.dump(J, open(D + "/timings.json", "w"), indent=1)
    P, L = J["prepare"], []; row = lambda name, x: L.append("  %-58s %9.3f s" % (name, x))
    L.append("PREPARATION (%d files)" % len(J["file"])); row("total (stopwatch's own %.1f s taken off)" % sw, P["total"] - sw)
    for k, t in (("find_boards", "open both boards, one after the other"), ("console", "stop old programs, compare scripts, fast console"), ("check_aes", "bitstream files already there?"), ("programs", "start the program on both boards")): row(t, P[k])
    for r in ("tx", "rx"): L.append("      %s board: %s" % (r.upper(), ", ".join("%s %.2f" % (k, v[1]) for k, v in P["start"][r].items())))
    row("all files: copy + prepare", P["files"]); row("two test transmissions", P["test_sends"]); L.append("ONE FILE (median of %d)" % len(J["file"]))
    for k, t in (("copy", "copy to the TX board (serial)"), ("read_md5", "read, MD5"), ("iv", "IV (HMAC)"), ("aes", "AES-128-CTR in the FPGA + DMA"), ("aes_all", "  ... with key, buffers"), ("parity", "parity"), ("iq", "FPGA: WiFi packets -> IQ"), ("scale", "scale, hand to the radio program"), ("board", "all on the board"), ("total", "all")): row(t, med([f[k] for f in J["file"]]))
    for key, s in J["send"].items():
        t = s["totals"]; m = s["middle"]; L.append("SEND %s: %d sends, %.3f .. %.3f s, median %.3f, rounds %s; steps of the middle one of those with one round:" % (key, len(t), min(t), max(t), med(t), s["rounds"])); row("total", m["total"])
        for k, x in m["steps"].items(): row("  " + k, x)
        L.append("      RX board: " + ", ".join("%s %.4g" % kv for kv in m["rx"].items())); L.append("      TX, answer: " + ", ".join("%s %.4f" % kv for kv in m["tx"].items())); L.append("      laptop afterwards: " + ", ".join("%s %.3f" % kv for kv in s["laptop"].items()))
    L.append("STOP"); row("total", J["stop"]["total"]); print("\n".join(L)); open(D + "/timings.txt", "w").write("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
