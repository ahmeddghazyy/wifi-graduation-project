#!/usr/bin/env python3
"""Where does the time go? Runs the real commands (prepare, ./send.sh, ./stop.sh) with a stopwatch around every step on the
laptop and on both boards. The programs of the system are not changed: link_turbo_timed.py and this file wrap them from outside.
  time_report.py [--n1 10] [--nall 5] [files]     default: the ten retina images. The first file is also sent alone.
Result: time_reports/<time>/ raw steps (laptop / tx / rx .jsonl), timings.json, timings.txt (tools/time_table.py)."""
import functools, glob, json, os, subprocess, sys, threading, time
BORN = time.time() - (float(open("/proc/uptime").read().split()[0]) - int(open("/proc/self/stat").read().rsplit(")", 1)[1].split()[19]) / os.sysconf("SC_CLK_TCK"))
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, HERE)
import demo
DIR = os.environ.get("FPGA_TIMES", "")
LOCK = threading.Lock()


def note(name, t0, t1, extra=None):
    with LOCK, open(DIR + "/laptop.jsonl", "a") as f:
        f.write(json.dumps([name, t0, t1, extra]) + "\n")


def timed(owner, name, label=None, extra=None, static=False):
    fn = getattr(owner, name)
    @functools.wraps(fn)
    def run(*a, **k):
        t = time.time()
        try:
            return fn(*a, **k)
        finally:
            note(label or name, t, time.time(), extra(a, k) if extra else None)
    setattr(owner, name, staticmethod(run) if static else run)


def serve(args):
    """The background program of demo.py with a stopwatch."""
    import boards, report, run_fast, run_link, run_turbo
    run_link.SYNC += [("board/tests/link_turbo_timed.py", run_fast.TESTS)]
    role = lambda a, k: a[0].role
    class Timed(run_turbo.Turbo):
        PROGRAM = "link_turbo_timed.py"
        def _start(self, x):
            run_turbo.Turbo._start(self, x); self.clock(x)
        def clock(self, x):
            """Offset of the board's clock against the laptop's: the quickest of ten questions."""
            t, best = time.time(), None
            for _ in range(10):
                a = time.time(); b = float(x.sh("date +%s.%N")[1]); c = time.time()
                best = min(best or (9,), (c - a, b - (a + c) / 2))
            note("clock", t, time.time(), [x.role, best[1], best[0]])
        def close(self):
            t = time.time()
            for x in (self.tx, self.rx):
                self.clock(x)
                with open("%s/%s.jsonl" % (DIR, x.role), "wb") as f:
                    f.write(x.retry("get", path="/dev/shm/link/times.jsonl")[1])
            note("stopwatch: fetch", t, time.time())
            t = time.time(); run_turbo.Turbo.close(self); note("close", t, time.time())
    timed(run_fast, "find_boards"); timed(boards.Board, "__init__", "board login", lambda a, k: a[1])
    timed(run_turbo.Turbo, "_console", "console", role, static=True); timed(run_fast.Fast, "__init__", "fast console", lambda a, k: a[1].role)
    timed(run_fast.System, "_put_aes", "check aes files", lambda a, k: a[1].role); timed(run_fast.System, "_start", "board program", lambda a, k: a[1].role)
    timed(run_fast.Fast, "put_big", "copy to board", lambda a, k: [a[0].role, a[1], len(a[2])])
    timed(run_turbo.Turbo, "load", "load", lambda a, k: os.path.basename(a[1])); timed(run_turbo.Turbo, "command", "command", lambda a, k: a[1])
    timed(run_turbo.Turbo, "follow", "follow", lambda a, k: a[1].role); timed(run_turbo.Turbo, "send", "send", lambda a, k: list(a[1]))
    call = run_fast.Fast.call
    def get(self, op, *a, **k):
        t = time.time(); r = call(self, op, *a, **k)
        if op == "get": note("copy to laptop", t, time.time(), [self.role, k.get("path"), r[0]["n"]])
        return r
    run_fast.Fast.call = get
    timed(run_turbo.Turbo, "measure"); timed(run_turbo.Turbo, "on_air_bytes", "fetch encrypted")
    timed(report, "singles"); timed(demo, "picture"); timed(report, "report"); timed(run_fast, "show", extra=lambda a, k: os.path.basename(a[0]))
    note("service started", BORN, time.time())
    demo.serve(args, Timed)


def command(name, *cmd):
    print("\n\033[1;36m$ %s\033[0m" % " ".join(os.path.relpath(c, ROOT) if c.startswith("/") else c for c in cmd), flush=True)
    t = time.time(); rc = subprocess.call(cmd, cwd=ROOT); note("command: " + name, t, time.time())
    if rc: sys.exit("%s failed, exit code %d" % (name, rc))


def main():
    global DIR
    args, n = sys.argv[1:], dict(n1=10, nall=5)
    for k in n:
        if "--" + k in args:
            i = args.index("--" + k); n[k] = int(args[i + 1]); del args[i:i + 2]
    files = [os.path.abspath(x) for x in args] or sorted(glob.glob(ROOT + "/retina_images/*.png"))
    if (demo.ask(dict(op="status"), 5) or {}).get("ready"):
        sys.exit("the system is already prepared without the stopwatch: run ./stop.sh first")
    DIR = os.environ["FPGA_TIMES"] = os.path.join(ROOT, "time_reports", time.strftime("%Y%m%d_%H%M%S")); os.makedirs(DIR)
    me = os.path.abspath(__file__)
    command("prepare", sys.executable, me, "prepare", *files)
    try:
        for name, some, k in (("one", files[:1], n["n1"]), ("all", files, n["nall"])):
            command("send " + name, ROOT + "/send.sh", *some)
            t = time.time(); demo.ask(dict(op="status")); note("wait for pictures", t, time.time())     # answers when the report is finished
            for i in range(k):
                t = time.time(); r = demo.ask(dict(op="send", images=some, no_picture=True)); note("repeat " + name, t, time.time())
                if "error" in r or not r["same"]:
                    sys.exit("send failed: %s" % r.get("error", "not identical"))
                print("  %s, again %d/%d: %.3f s, identical" % (demo.what(r), i + 1, k, r["tx"]["total"]), flush=True)
    finally:
        command("stop", ROOT + "/stop.sh")
    print("\nraw steps: " + DIR)
    if os.path.exists(HERE + "/time_table.py"):
        subprocess.call([sys.executable, HERE + "/time_table.py", DIR])


if __name__ == "__main__":
    demo.__file__ = os.path.abspath(__file__)                      # demo.prepare starts "this file serve"
    if sys.argv[1:2] == ["serve"]: serve(sys.argv[2:])
    elif sys.argv[1:2] == ["prepare"]: sys.exit(demo.prepare(sys.argv[2:]))
    else: main()
