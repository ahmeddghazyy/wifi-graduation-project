#!/usr/bin/env python3
"""Is the proven WiFi link (run_link.sh, 24 Dec 2026) unchanged on both boards? Compares every file it uses with
the laptop copy, and shows the network to the USRP. Writes no file; only adds the USRP network address when it is missing after a reboot."""
import glob, hashlib, os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from boards import Board, FPGA, USRP
import run_link
files = run_link.SYNC + [("board/fpga/sys_stage5.bit", FPGA), ("board/fpga/sys_stage5.hwh", FPGA)]
G, R, E = "\033[1;32m", "\033[1;31m", "\033[0m"
bad = 0


def line(ok, text):
    global bad
    bad += not ok; print("   %s %s" % (G + "OK  " + E if ok else R + "DIFF" + E, text), flush=True)


for port in sorted(glob.glob("/dev/ttyUSB*")):
    try:
        b = Board(port); b.usrp_net()
    except (TimeoutError, OSError) as e:
        print("\n" + port); line(False, "no shell on this port: %s" % e); continue
    print("\n%s   %s" % (port, b.sh("uptime -p; date")[1].replace("\n", ", ")), flush=True)
    have = {p: m for m, p in (x.split(None, 1) for x in b.sh("md5sum %s 2>/dev/null" % " ".join(d + "/" + os.path.basename(f) for f, d in files), 90)[1].splitlines() if len(x.split()) == 2)}
    for f, d in files:
        p = d + "/" + os.path.basename(f)
        line(have.get(p) == hashlib.md5(open(os.path.join(run_link.ROOT, f), "rb").read()).hexdigest(), p + ("" if p in have else "  (missing)"))
    ip = b.sh("ip -4 -o addr show eth0 | awk '{print $4}'")[1]; speed = b.sh("cat /sys/class/net/eth0/speed 2>/dev/null")[1]
    seen = [r.upper() + " USRP " + a for r, a in USRP.items() if b.sh("ping -c1 -W1 %s > /dev/null" % a, 20)[0] == 0]
    print("   eth0: address %s, %s Mbit/s, reaches: %s" % (ip or "none", speed or "?", ", ".join(seen) or "no USRP"))
print("\nRESULT: %s" % ("every file is the proven version" if not bad else "%d problem(s), see DIFF" % bad)); sys.exit(bool(bad))
