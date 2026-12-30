#!/usr/bin/env python3
"""The laptop program (prepare, send, stop, report) with two made-up boards: the real board code runs in here over channel.py's channel.
Opens no window and touches no serial port. About 30 s.   test_laptop.py [folder for the report]"""
import json, os, queue, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
sys.dont_write_bytecode = True
H = Path(__file__).resolve().parent; sys.path[:0] = [str(H), str(H / "../tools")]
import channel as C, adaptive as L
TMP = Path(os.environ.get("ADAPTIVE_SIM", "/tmp/none")); demo = L.demo
demo.SOCK, demo.LOG, demo.RESULTS, demo.__file__ = str(TMP / "sock"), str(TMP / "service.log"), str(TMP / "results"), os.path.abspath(__file__)
L.OLD_SOCK, L.CALIBRATION = str(TMP / "old"), str(TMP / "calibration.json"); L.ROOT = L.run_turbo.ROOT = str(TMP); L.IN = L.run_quick.IN = str(TMP / "in"); L.run_turbo.OUT = str(TMP / "board/out")
AES = "--aes" in sys.argv or os.environ.get("ADAPTIVE_AES")          # with the software AES only small files: it is slow
if "--aes" in sys.argv: sys.argv.remove("--aes"); os.environ["ADAPTIVE_AES"] = "1"
PICS = [L.PROJECT + "fpga_link/retina_images/" + f for f in ("retina_01_original.png", "retina_08_glaucoma.png", "video_10s.mp4")[:2 if AES else 3]]


class Board:
    def __init__(s, role): s.role, s.text, s.cmd = role, b"", queue.Queue()
    def alive(s): return True
    def put_big(s, path, data, part=0): Path(path).parent.mkdir(exist_ok=True); Path(path).write_bytes(data)
    def sh(s, cmd, timeout=0):
        if "measure_adaptive.py" in cmd:                         # the real measurement; the SNR per packet is made up (no samples here)
            import measure_adaptive as MA, pickle, numpy as np
            for _ in range(30):                                  # as the real command does
                if (C.A.WORK / "job.pkl").exists(): break
                time.sleep(.1)
            job = pickle.loads((C.A.WORK / "job.pkl").read_bytes()); m = MA.measure(job, [int(x) for x in cmd.split("measure_adaptive.py ")[1].split(";")[0].split(",")]); r = np.random.default_rng(1); t0 = job["trains"][0]["start"]
            for i, t in enumerate(x for x in job["trains"] if "numbers" in x): m["points"] += [((t["start"] - t0) / 5e3 + j, round(34 + float(r.normal(0, 1)), 2), int(n in t["got"]), t["slot"], i + 1) for j, n in enumerate(t["numbers"])]
            m.update(cfo=900., level=-12.4, noise=-52.); s.measured = "MEASURED " + json.dumps(m) + "\nEND\n"
        if cmd.startswith("rm -f ") and "job.pkl" in cmd and (C.A.WORK / "job.pkl").exists(): (C.A.WORK / "job.pkl").unlink()
        if cmd.startswith("cat ") and "measured" in cmd: return 0, s.measured
        s.retry("sh", cmd=cmd); return 0, ""
    def call(s, *a, **k): raise OSError
    def retry(s, op, data=b"", **k):
        if op == "wait":
            end = time.time() + k["secs"]
            while len(s.text) <= k["at"] and time.time() < end: time.sleep(.01)
            return {}, s.text[k["at"]:]
        if op == "get": b = Path(k["path"]).read_bytes(); return {}, b[k.get("at", 0):][:k.get("max", 1 << 30)]
        if op == "sh":
            if k["cmd"].startswith("echo "): s.cmd.put(k["cmd"][5:k["cmd"].index(" > ")].strip("'"))
            return {}, b""
        raise ValueError(op)


class Sim(L.Adaptive):
    def open(self):
        import test_fast_offline as F
        self.tx, self.rx = Board("tx"), Board("rx"); t0 = time.time()
        ch = C.Channel(loss=55.4, script=[(6, lambda c: c.__dict__.update(best=22., loss=62.)), (9, lambda c: c.__dict__.update(best=17., loss=67.)), (17, lambda c: c.__dict__.update(best=35., loss=55.4))])      # carried away and back during the first send
        noisy = {2400e6: .3, 2437e6: .0}
        def noise(s, ms): return dict(quiet=14., mean=20., busy=noisy.get(getattr(s, "hz", 0), .05))
        def freq(s, hz): s.hz = hz; return hz
        C.Radio.noise, C.Radio.freq = noise, freq
        l = self.sim = C.Link(TMP / "board", ch, F.Aes() if self.aes else None, 26.8, None, mode=self.mode)
        def log(*t): b = self.rx if threading.current_thread().name == "rx" else self.tx; b.text += ("%8.3f " % (time.time() - t0) + " ".join(map(str, t)) + "\n").encode()
        C.A.log = log
        def command():
            try: return self.rx.cmd.get_nowait()
            except queue.Empty: return ""
        l.rx.commands = command
        def tx():
            while l.tx.command(self.tx.cmd.get()): pass
        threading.Thread(target=tx, daemon=True).start()
        self.logs = dict(tx=L.Log(self.tx, "x"), rx=L.Log(self.rx, "x")); self.copy(self.new)
    def put(self, path, data): time.sleep(.2); self.tx.put_big(path, data)
    def close(self): self.sim.close()


def main():
    global TMP
    d = tempfile.mkdtemp(prefix="adaptive_laptop_"); env = dict(os.environ, ADAPTIVE_SIM=d, DISPLAY="", WAYLAND_DISPLAY="")
    def do(*a): r = subprocess.run([sys.executable, os.path.abspath(__file__)] + list(a), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=150); print(r.stdout); return r
    try:
        p = do("prepare", *PICS, *([] if AES else ["--no-aes"])); assert p.returncode == 0 and "READY" in p.stdout and "channel 2437 MHz, SNR" in p.stdout
        again = do("prepare", *PICS, "--mode", "16qam"); assert "stop.sh first" in again.stdout
        s = do("quiet_send"); assert s.returncode == 0, s.stdout
        a = json.loads(s.stdout.strip().splitlines()[-1]); assert a["same"] and len(a["files"]) == len(PICS) and a["mhz"] == 2437
        for _ in range(100):
            if "results: " + a["folder"] in open(d + "/service.log").read(): break
            time.sleep(.2)
        print("\n".join(x for x in open(d + "/service.log").read().splitlines() if x.startswith(("not possible", "Trace", "  File", "Type", "Key", "Value", "Name", "Attr", "results"))))
        x = open(a["folder"] + "/report.txt").read(); print(x); assert AES or "weaker: farther" in x and "back to the signal of the start" in x and "MCS7 64-QAM 5/6 >" in x, "movement not in the report"
        if not AES:                                              # send.sh without a name: the whole folder, also what was not prepared (no DISPLAY: no window)
            w = do("send"); n = len(L.expand([])); assert w.returncode == 0 and w.stdout.count("  IDENTICAL ") == n and "DIFFERENT" not in w.stdout, w.stdout[-900:]; print("whole folder: %d files" % n)
            for _ in range(150):
                if open(d + "/service.log").read().count("results: ") > 1: break
                time.sleep(.2)
        c = do("calibrate", "1.5"); assert "1.50 m" in c.stdout; TMP = Path(d); L.CALIBRATION = d + "/calibration.json"
        loss = json.load(open("%s/results/%s/trace.json" % (d, c.stdout.split("transmission ")[1].split()[0])))["trace"]; loss = sorted(x["loss"] for x in loss)[len(loss) // 2]; assert abs(L.distance(loss) - 1.5) < 1e-6 and abs(L.distance(loss + 6.02) - 3) < .01
        assert not AES or len(os.listdir(a["folder"] + "/encrypted")) == 2; assert "stopped" in do("stop").stdout
        if len(sys.argv) > 1: shutil.copytree(a["folder"], sys.argv[1], dirs_exist_ok=True)
        print("RESULT: PASS")
    finally:
        do("stop"); shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    os.nice(10)
    if len(sys.argv) < 2 or os.path.isabs(sys.argv[1]): main()
    elif sys.argv[1] == "serve": Sim.FILES = [x for x in sys.argv[2:] if not x.startswith("-") and os.path.isfile(x)]; demo.serve(sys.argv[2:], Sim)
    elif sys.argv[1] == "quiet_send": a = demo.ask(dict(op="send", images=[], show=False), 140); print(json.dumps(a)); sys.exit(not a or "error" in a)
    else: L.main()
