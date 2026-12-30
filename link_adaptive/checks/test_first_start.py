#!/usr/bin/env python3
"""What only happens on the boards: the slow way of the very first start, and the shell commands of Adaptive.board(). The commands really
run, in a shell of this laptop, but in a temporary folder and with harmless stand-ins for ip, ping, pkill, python3 ... No serial port. 5 s."""
import hashlib, os, shutil, subprocess, sys, tempfile, threading
from pathlib import Path
sys.dont_write_bytecode = True
H = Path(__file__).resolve().parent; sys.path[:0] = [str(H), str(H / "../tools")]
import adaptive as L, boards, quick_console as QC, run_fast
D = tempfile.mkdtemp(prefix="adaptive_first_"); real = sys.stdout
os.makedirs(D + "/bin"); open(D + "/speed", "w").write("1000\n")
for n, text in dict(ip="exit 0", ping='case "$*" in *$FAKE_USRP*) exit 0;; esac; sleep .3; exit 1', pkill="exit 0", pgrep='case "$*" in *ython3*) exit 0;; esac; exit 1', python3='echo "  0.1 READY $3 args: $*"').items():
    open(D + "/bin/" + n, "w").write("#!/bin/bash\n" + text + "\n"); os.chmod(D + "/bin/" + n, 0o755)
ran, pushed = [], []


def shell(role, cmd):
    root = D + "/" + role; ran.append(cmd)
    for a in ("/opt/jammy", "/dev/shm", "/home/xilinx"): cmd = cmd.replace(a, root + a)
    os.makedirs(root + "/dev/shm", exist_ok=True); cmd = cmd.replace("/sys/class/net/eth0/speed", D + "/speed")
    r = subprocess.run(["sh", "-c", cmd], env=dict(PATH=D + "/bin:/usr/bin:/bin", FAKE_USRP=L.USRP[role]), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=20)
    return r.returncode, r.stdout.replace(root, "")


class Slow:                                                      # boards.Board: also with its way of silencing the program
    class b: ser = None
    def __init__(s, port): s.port = port; s.name = "tx" if port.endswith("0") else "rx"
    def sh(s, cmd, timeout=0): return shell(s.name, cmd)
    def push(s, files, dest):
        import contextlib, io, time
        with contextlib.redirect_stdout(io.StringIO()):
            time.sleep(.2)
            for f in files: shutil.copy(f, D + "/" + s.name + dest); pushed.append((s.name, f))
def quick(self, port): raise QC.NotReady("no answer (first start)")
def fast_open(self, baud): self.baud = baud; return True
def retry(self, op, data=b"", **k):
    name = self.board.name; root = D + "/" + name
    if op == "sh": rc, out = shell(name, k["cmd"]); return dict(rc=rc), out.encode()
    if op == "put": p = root + k["path"]; os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "wb").write(data); return {}, b""
    if op == "wait": p = root + k["path"]; return {}, open(p, "rb").read()[k["at"]:] if os.path.exists(p) else b""
QC.Quick.quick, run_fast.Fast.open, QC.Quick.retry, boards.Board = quick, fast_open, retry, Slow
QC.ports = L.quick_console.ports = lambda: ["/dev/fake0", "/dev/fake1"]
try:
    for turn in (1, 2):
        x = L.Adaptive.__new__(L.Adaptive); x.args, x.aes, x.logs, x.boards, x.opened = "--mode auto --aes --fpga-dir /home/xilinx/wifi_aes", True, {}, {}, []
        x.items, x.here, x.copier = {}, set(), None; pic = D + "/picture.png"; open(pic, "wb").write(os.urandom(90000)); x.new = x.enter([pic, D + "/speed"])[1]
        os.makedirs(D + "/tx/dev/shm/link_in", exist_ok=True); shutil.copy(D + "/speed", D + "/tx/dev/shm/link_in/%s.bin" % hashlib.md5(b"1000\n").hexdigest()[:8])      # already copied by the other system
        copied = []; x.put = lambda path, data: (copied.append(path), L.Adaptive.put(x, path, data))
        before = len(pushed); x.open(); x.copier.join(20); assert x.trouble is None and len(copied) == 1 and all(open(D + "/tx" + x.path(s), "rb").read() == x.items[s]["data"] for s in x.new), (x.trouble, copied)
        assert set(x.boards) == {"tx", "rx"} and sys.stdout is real, "output is still silenced"
        assert len(pushed) - before == (2 if turn == 1 else 0), pushed
        for r in ("tx", "rx"):
            have = set(os.listdir(D + "/" + r + L.TESTS)); assert {os.path.basename(f) for f in L.FILES} | {"link_console.py"} <= have, have
            log = open(D + "/%s/dev/shm/adaptive_%s.log" % (r, r)).read(); assert "READY %s args: -u link_adaptive.py %s --addr %s --mode auto --aes" % (r, r, L.USRP[r]) in log, log
        if turn == 1: open(D + "/rx/dev/shm/adaptive_rx.log", "a").write("radio: no samples from the USRP for 2.5 s, stopping\n"); said = []; L.say = lambda *a: said.append(" ".join(map(str, a)))
        else: assert any("RX board, why its program stopped last time: radio: no samples" in q for q in said), said
        x.command("send 0,1,2"); assert open(D + "/tx/dev/shm/adaptive/cmd_tx").read() == "send 0,1,2\n"; os.unlink(D + "/tx/dev/shm/adaptive/cmd_tx")
    assert not [c for c in ran if "/root/tests" in c or "jupyter_notebooks" in c or "link_cache" in c], "touches files of the other system"
    subprocess.run(["sh", "-n", "-c", L.KILL], check=True); print("RESULT: PASS")
finally: shutil.rmtree(D, ignore_errors=True)
