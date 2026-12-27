#!/usr/bin/env python3
"""link_turbo_timed.py on the laptop: the wrapped TX / RX code still delivers everything and its steps are recorded. About 15 s."""
import json, os, sys
sys.dont_write_bytecode = True
H = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [H, H + "/../board/tests", H + "/../board/fpga"]
import link_turbo_timed as W
W.OUT = "/tmp/_times.jsonl"
if os.path.exists(W.OUT): os.unlink(W.OUT)
import test_turbo_offline as T, test_fast_offline as F
ok, rounds = T.job([20000, 3000], .1, 5, aes=F.Aes(), repeat=2)
W.flush(); ev = [json.loads(x) for x in open(W.OUT)]; names = {e[0] for e in ev}
need = {"item", "pack_file", "split", "parity", "send_items", "finish", "recover", "unpack_file", "pack_feed", "parse_feed"}
print("delivered:", ok, "rounds:", rounds, "steps recorded:", len(ev), "missing:", sorted(need - names))
good = ok and not need - names and all(e[2] >= e[1] for e in ev); print("RESULT:", "PASS" if good else "FAIL"); sys.exit(not good)
