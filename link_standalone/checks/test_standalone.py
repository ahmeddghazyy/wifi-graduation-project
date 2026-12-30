#!/usr/bin/env python3
"""standalone.py on this laptop: both boards with the real protocol code over the made-up channel, folders instead of the SD cards, presses
instead of buttons; then the real start / stop of a program, the buttons and the LED with stand-ins for Linux's files. No board, no USRP."""
import json, os, queue, shutil, signal, struct, subprocess, sys, tempfile, threading, time, traceback
from pathlib import Path
sys.dont_write_bytecode = True
H = Path(__file__).resolve().parent; sys.path.insert(0, str(H))
import channel as C, standalone as S, test_fast_offline as F
A = C.A


class Killed(BaseException): pass


class Aes:                                                       # as fast as the FPGA; the real AES model needs 10 s for a part of 1.9 MB
    limit = 2 << 20; m = F.M; seal, open = F.L.Aes.seal, F.L.Aes.open
    class e:
        @staticmethod
        def crypt(d, iv): return (C.np.frombuffer(d, C.np.uint8) ^ C.np.random.default_rng(list(iv)).integers(0, 256, len(d), dtype=C.np.uint8)).tobytes(), 0.0


class SimRadio(C.Radio):
    dead = False
    def send(s, *a):
        if s.dead: raise Killed()
        return C.Radio.send(s, *a)
    def listen(s, *a):
        if s.dead: raise Killed()
        return C.Radio.listen(s, *a)


class SimWorker:
    """Instead of the program link_adaptive.py: the same code in a thread, its log lines in a queue."""
    here = {}
    def __init__(s, role, ch, out):
        s.role, s.ch, s.q, s.last, s.cmd = role, ch, queue.Queue(), [], queue.Queue(); s.radio = SimRadio(role, ch); other = SimWorker.here.get("rx" if role == "tx" else "tx")
        s.radio.peer = other.radio if other else C.Radio("rx" if role == "tx" else "tx", ch)
        if other: other.radio.peer = s.radio
        SimWorker.here[role] = s; s.a = C.args(out_dir=str(out), patience=1.5); s.th = threading.Thread(target=s.work, name=role, daemon=True); s.th.start()
    def work(s):
        try:
            if s.role == "rx": A.Receiver(s.a, s.radio, C.Fpga("rx", s.ch), Aes()).run(lambda: s.radio.dead)
            else:
                t = A.Transmitter(s.a, s.radio, C.Fpga("tx", s.ch), Aes()); A.log("READY tx")
                while not s.radio.dead:
                    try: t.command(s.cmd.get(timeout=.05))
                    except queue.Empty: pass
        except Killed: pass
    def line(s, timeout):
        try: return s.q.get(timeout=timeout) if timeout else s.q.get_nowait()
        except queue.Empty: return ""
    def alive(s): return s.th.is_alive() or not s.q.empty()
    def tell(s, text): s.cmd.put(text)
    def stop(s): s.radio.dead = True; s.th.join(5); assert not s.th.is_alive()
def log(*t):
    w = SimWorker.here.get(threading.current_thread().name)
    if w: w.q.put("   1.000 " + " ".join(map(str, t)))


class SimLed:
    state, code = "", 0
    def __init__(s): s.all = []
    def show(s, name, code=0, once=()): s.state, s.code = name, code; s.all.append((name, code, bool(once)))


class Pair:
    """Both boards."""
    def __init__(s, tmp, loss=63.4, **k):
        s.tmp, s.ch, s.notes, s.end, s.busy = tmp, C.Channel(loss=loss, **k), [], False, False; SimWorker.here.clear(); A.log = log
        S.RAM = tmp / "ram"; S.PICTURES, S.RECEIVED = tmp / "tx_sd", tmp / "rx_sd"; S.PICTURES.mkdir(); A.WORK = tmp / "ram/work"; A.WORK.mkdir(parents=True); A.CACHE = tmp / "ram/cache"; S.note = lambda x: s.notes.append(x)
        s.press, s.rpress, s.led, s.rled = queue.Queue(), queue.Queue(), SimLed(), SimLed(); s.starts = 0
        def start(role):
            s.starts += 1; return SimWorker(role, s.ch, tmp / ("ram/out_" + role))
        s.rx = S.Listener("rx", s.rled, s.rpress, lambda: start("rx"), lambda: s.busy); s.tx = S.Sender("tx", s.led, s.press, lambda: start("tx"), lambda: s.busy); s.rx.QUIET = 6.0
        s.err = []
        def go(x):
            try: x.run(lambda: s.end)
            except BaseException: s.err.append(traceback.format_exc())
        s.ts = [threading.Thread(target=go, args=(x,), daemon=True) for x in (s.rx, s.tx)]; s.ts[0].start(); s.until(lambda: s.rx.w and s.rled.state == "ready"); s.ts[1].start(); s.until(lambda: s.led.state == "stopped")
    def until(s, f, t=40):
        end = time.time() + t
        while not f():
            assert not s.err, s.err; assert time.time() < end, "waited too long; notes: %s, LED %s %s" % (s.notes[-6:], s.led.all[-3:], s.rled.all[-3:]); time.sleep(.01)
    def said(s, word, n=1): s.until(lambda: sum(word in x for x in s.notes) >= n)
    def same(s, no):
        d = S.RECEIVED / ("%04d" % no); a = {p.name: p.read_bytes() for p in S.PICTURES.iterdir() if not p.name.startswith(".")}; b = {p.name: p.read_bytes() for p in d.iterdir()}
        info = b.pop("info.txt").decode(); assert a == b, (sorted(a), sorted(b)); assert info.startswith("COMPLETE, every MD5 is right"), info
    def close(s):
        s.end = True; [t.join(20) for t in s.ts]; assert not s.err, s.err; s.tx.close(); s.rx.close()


def fill(sizes, names=None):
    for i, n in enumerate(sizes): (S.PICTURES / (names[i] if names else "picture %d.png" % i)).write_bytes(os.urandom(n))


def usual(tmp):
    p = Pair(tmp); fill((67476, 52700, 3), ["retina 01.png", "عين يمين.jpg", "small"]); (S.PICTURES / ".hidden").write_bytes(b"x")
    p.press.put("prepare"); p.said("prepared 3 files"); p.until(lambda: p.led.state == "ready"); assert not S.RECEIVED.exists()
    p.press.put("send"); p.said("SAVED"); p.said("SENT"); p.same(1); assert ("air", 0, False) in p.led.all and ("ready", 0, True) in p.led.all and ("air", 0, False) in p.rled.all
    p.press.put("send"); p.said("SAVED", 2); p.same(2); assert (tmp / "rx_sd/0001").exists(); assert p.starts == 2
    p.until(lambda: p.led.state == "ready"); (S.PICTURES / "small").unlink(); (S.PICTURES / "new.png").write_bytes(b"n" * 5000); p.press.put("prepare"); p.said("prepared 3 files", 2); p.press.put("send"); p.said("SAVED", 3); p.same(3)
    p.until(lambda: p.led.state == "ready"); (S.PICTURES / "new.png").unlink(); p.press.put("prepare"); p.said("prepared 2 files"); p.press.put("send"); p.said("SAVED", 4); p.same(4); assert p.starts == 3, "fewer files: the radio program starts again"
    p.close(); assert not list((tmp / "ram/keep").iterdir())


def send_alone(tmp):                                              # one button is enough; a photo above the AES buffer travels in parts
    p = Pair(tmp); fill((4300000, 1900000)); p.press.put("send"); p.said("SAVED"); p.same(1); p.said("SENT 2 files"); p.close()


def stop(tmp):
    p = Pair(tmp); fill((1500000, 1200000)); p.press.put("send"); p.until(lambda: p.led.state == "air"); p.until(lambda: p.ch.sent > 5); p.press.put("stop"); p.said("stopped"); t = time.time()
    p.until(lambda: p.led.state == "stopped" and p.tx.w is None); assert p.led.all[-1][0] == "stopped"; time.sleep(.6); assert p.tx.w is None, "started again by itself after stop"
    p.said("NOT COMPLETE"); info = (S.RECEIVED / "0001/info.txt").read_text(); assert info.startswith("NOT COMPLETE") and "MISSING" in info, info
    p.press.put("send"); p.said("SAVED", 2); p.same(2); p.press.put("stop"); p.said("stopped", 2)
    p.press.put("prepare"); p.until(lambda: p.led.state == "busy"); p.press.put("stop"); p.said("stopped", 3); p.close()


def problems(tmp):
    p = Pair(tmp); p.press.put("prepare"); p.said("no files"); assert p.led.code == S.EMPTY
    fill((80000,)); p.ch.down = True; p.press.put("prepare"); p.until(lambda: p.led.code == S.SILENT); p.ch.down = False                      # RX board is off
    p.press.put("prepare"); p.said("prepared 1 files"); p.ch.down = True; n = len(p.notes); p.press.put("send"); p.until(lambda: p.led.code == S.SILENT and p.led.state == "error"); p.ch.down = False
    p.press.put("send"); p.said("SAVED"); p.same(1); p.until(lambda: p.led.state == "ready")
    p.tx.tried = -1e9; p.tx.w.radio.dead = True; p.until(lambda: p.led.state == "stopped"); p.said("radio program ended")                    # USRP lost its power: starts again by itself
    p.press.put("send"); p.said("SAVED", 2); p.same(2)
    p.until(lambda: p.led.state == "ready"); p.busy = True; p.tx.w.radio.dead = p.rx.w.radio.dead = True; p.until(lambda: p.led.code == p.rled.code == S.LAPTOP); n = p.starts; time.sleep(.5); p.tx.tried = p.rx.tried = -1e9; time.sleep(.5); assert p.starts == n
    p.busy = False; p.tx.tried = p.rx.tried = -1e9; p.until(lambda: p.led.state == "stopped" and p.rled.state == "ready"); p.press.put("send"); p.said("SAVED", 3); p.same(3)
    free, S.FREE = S.FREE, 1 << 60; p.until(lambda: p.led.state == "ready"); p.press.put("send"); p.until(lambda: p.rled.code == S.CARD and p.rled.state == "error"); S.FREE = free; assert len(list(S.RECEIVED.iterdir())) == 3
    p.until(lambda: p.led.state == "ready"); (S.RECEIVED / "0004.part").mkdir(); p.press.put("send"); p.said("SAVED", 4); p.same(5); p.until(lambda: p.rled.state == "ready")            # after a power cut while saving
    p.close()


def far(tmp): p = Pair(tmp, best=20.); fill((150000, 90000)); p.press.put("send"); p.said("SAVED"); p.same(1); p.close()


def names(tmp):
    for bad, want in (("../../etc/passwd", "_.._etc_passwd"), ("/a/b", "_a_b"), ("..", "file"), ("a\nb", "a_b"), ("", "file"), ("x" * 300, "x" * 200)): assert S.clean(bad) == want, (bad, S.clean(bad))
    S.RECEIVED, S.RAM = tmp / "sd", tmp / "ram"; S.note = lambda x: None; x = S.Listener("rx", SimLed(), queue.Queue(), None); (tmp / "ram").mkdir()
    for i, d in enumerate((b"not json", b"data")): (tmp / ("k%d" % i)).write_bytes(d); x.have[i] = tmp / ("k%d" % i)
    x.store(True); assert (S.RECEIVED / "0001/file_001.bin").read_bytes() == b"data" and "NOT COMPLETE" in (S.RECEIVED / "0001/info.txt").read_text()


def program(tmp):
    """The class Worker with a real program: start line, FIFO, stop, a program that ignores the stop signal, an end without a reason, and the kill commands of both laptop systems."""
    S.RAM, S.HERE = tmp / "ram", tmp / "code"; S.RAM.mkdir(); S.HERE.mkdir(); real = (H / "../board/tests/link_adaptive.py").read_text(); assert '"--freq"' not in real and '("freq", float' in real
    (S.HERE / "link_adaptive.py").write_text("""import os, signal, sys, time
if "stubborn" in os.environ.get("KIND", ""): signal.signal(signal.SIGTERM, signal.SIG_IGN)
if "broken" in os.environ.get("KIND", ""): print("no USRP answers"); sys.exit(1)
f = %r + "/cmd_" + sys.argv[1]
if os.path.exists(f): os.unlink(f)
os.mkfifo(f); d = os.open(f, os.O_RDWR); print("  0.1 READY", *sys.argv[1:], flush=True)
for l in os.fdopen(d): print("  0.2 GOT {" + l.strip() + "}", flush=True)
""" % str(S.RAM))
    led = SimLed(); S.note = lambda x: None; x = S.Station("tx", led, queue.Queue(), lambda: S.Worker("tx", "192.168.10.101"), lambda: False); x.open()
    x.w.tell("probe"); assert "GOT {probe}" in x.wait("GOT", 5); assert not S.laptop(), "takes its own program for a laptop's"
    cmd = open("/proc/%d/cmdline" % x.w.p.pid, "rb").read().replace(b"\0", b" ").decode()
    a = subprocess.run([sys.executable, "-B", "-c", "import sys; sys.argv=['x','rx']; sys.path[:0]=[%r,%r]; import argparse, link_adaptive as A\nclass Ok(Exception): pass\ndef f(s): raise Ok(s)\nA.fifo=f\nsys.argv=['x']+%r\ntry: A.main()\nexcept Ok: print('options ok')" % (str(H / "../board/tests"), str(H / "../board/fpga"), cmd.split("link_adaptive.py ")[1].split())], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True); assert "options ok" in a.stdout, a.stdout
    pid = x.w.p.pid; w = x.w; x.close(); assert w.p.poll() is not None and not os.path.exists("/proc/%d" % pid)
    for where in ("/home/ahmed/link_adaptive/tools", "/home/ahmed/Graduation Project 2/fpga_link/tools"):      # both systems must be able to end it: pattern of their KILL
        kill = subprocess.run([sys.executable, "-B", "-c", "import sys; sys.path.insert(0,%r)\ntry:\n import adaptive as m\nexcept ImportError:\n import run_quick as m\nprint(m.KILL)" % where], stdout=subprocess.PIPE, universal_newlines=True).stdout
        pattern = kill.split("P='")[1].split("'")[0]; import re; assert re.search(pattern, cmd), (where, pattern, cmd); assert not re.search(pattern, "/usr/bin/python3 -u /opt/jammy/root/standalone/standalone.py auto"), "would end standalone.py itself"
    os.environ["KIND"] = "stubborn"; x.open(); w = x.w; t = time.time(); x.close(); assert w.p.poll() == -9 and time.time() - t < 8
    os.environ["KIND"] = "broken"; assert not x.guard(x.open) and led.code == S.RADIO and x.w is None and "no USRP answers" in x.error[1], x.error
    os.environ["KIND"] = ""; code = "import sys,time; sys.path[:0]=[%r]; import standalone as S; from pathlib import Path; S.RAM,S.HERE=Path(%r),Path(%r); w=S.Worker('rx','1'); print(w.p.pid, flush=True); w.line(5); time.sleep(60)" % (str(H / "../board/tests"), str(S.RAM), str(S.HERE))
    q = subprocess.Popen([sys.executable, "-B", "-c", code], stdout=subprocess.PIPE, universal_newlines=True); pid = int(q.stdout.readline()); time.sleep(.5); q.kill(); q.wait(); time.sleep(.5); assert not os.path.exists("/proc/%d" % pid), "the radio stays on when standalone.py is killed"
    q = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)", "link_console.py"]); time.sleep(.2); assert S.laptop(); q.kill(); q.wait(); assert not S.laptop()


def buttons(tmp):
    b = S.Buttons(start=False); got = lambda: [b.q.get() for _ in range(b.q.qsize())]
    b.change("send", True, 10.); b.tick(10.2); b.change("send", False, 10.3); assert got() == ["send"]
    b.change("send", True, 11.); b.change("send", False, 11.01); b.change("send", True, 11.02); b.tick(11.1); b.change("send", False, 11.2); b.change("send", True, 11.21); b.change("send", False, 11.22); assert got() == ["send"], "bouncing contact"
    b.change("prepare", True, 20.); b.tick(22.9); assert not got(); b.tick(23.1); assert got() == ["stop"]; b.tick(27); b.change("prepare", False, 28.); assert not got()
    b.change("prepare", False, 30.); b.tick(40.); assert not got(), "was down from the beginning"
    d = tmp / "input"
    bit = 8 * struct.calcsize("l"); key = lambda *k: " ".join("%x" % (sum(1 << (x - w * bit) for x in k if x // bit == w)) for w in reversed(range(4)))
    for n, k in (("event0", (30,)), ("event1", (103, 108))): (d / n / "device/capabilities").mkdir(parents=True); (d / n / "device/capabilities/key").write_text(key(*k) + "\n")
    assert S.Buttons.inputs(str(d)) == ["/dev/input/event1"], S.Buttons.inputs(str(d))
    S.RAM = tmp / "ram"; S.note = lambda x: None; pipe = tmp / "event"; os.mkfifo(str(pipe)); hold = os.open(str(pipe), os.O_RDWR); real = S.Buttons.inputs; S.Buttons.inputs = staticmethod(lambda: [str(pipe)]); b = S.Buttons()      # a real key device's bytes
    def key_event(code, v): os.write(hold, S.Buttons.EVENT.pack(1, 2, 1, code, v) + S.Buttons.EVENT.pack(1, 2, 0, 0, 0))
    key_event(108, 1); time.sleep(.1); key_event(108, 2); key_event(108, 0); assert b.q.get(timeout=2) == "prepare"; key_event(103, 1); time.sleep(.1); key_event(103, 0); assert b.q.get(timeout=2) == "send"
    f = os.open(str(S.RAM / "press"), os.O_WRONLY); os.write(f, b"send\nrubbish\nstop\n"); assert [b.q.get(timeout=2) for _ in range(2)] == ["send", "stop"]
    g = tmp / "gpio"; (g / "gpiochip906").mkdir(parents=True); (g / "gpiochip906/label").write_text("zynq_gpio\n"); (g / "gpiochip906/base").write_text("906\n")      # Linux without a key device
    for n in (918, 920): (g / ("gpio%d" % n)).mkdir(); (g / ("gpio%d/value" % n)).write_text("0\n")
    pins = S.Buttons.pins(str(g)); assert pins == dict(prepare=str(g / "gpio918/value"), send=str(g / "gpio920/value")), pins
    def level(n, v): p = Path(pins[n] + ".new"); p.write_text(v); os.replace(str(p), pins[n])
    level("send", "1"); S.Buttons.inputs, S.Buttons.pins = staticmethod(lambda: []), classmethod(lambda c: pins); b = S.Buttons(); time.sleep(.2); level("send", "0"); time.sleep(.1); assert b.q.empty()
    level("send", "1"); time.sleep(.15); level("send", "0"); assert b.q.get(timeout=2) == "send"; S.Buttons.inputs = real; pins.clear(); time.sleep(.1)


def led(tmp):
    (tmp / "trigger").write_text("none mmc0 [heartbeat]"); (tmp / "brightness").write_text("0"); l = S.Led(str(tmp)); seen = []; real = l.write; l.write = lambda n, t: (seen.append((time.time(), n, t)), real(n, t))
    def flashes(sec): seen.clear(); time.sleep(sec); return sum(x[2] == "1" for x in seen)
    l.show("error", 4); time.sleep(7.5); on = [t for t, n, v in seen if v == "1"]; gaps = [i for i in range(1, len(on)) if on[i] - on[i - 1] > 1.1]; assert len(gaps) >= 2 and gaps[1] - gaps[0] == 4, (gaps, seen); l.show("air"); assert flashes(2) >= 8; l.show("ready", once=((.1, .1),) * 3); time.sleep(.8); seen.clear(); time.sleep(.5); assert all(x[2] == "1" for x in seen)
    l.close(); assert (tmp / "trigger").read_text() == "heartbeat"


def one(name):
    tmp = Path(tempfile.mkdtemp(prefix="standalone_"))
    t = time.time()
    try: globals()[name](tmp); return name, "", time.time() - t
    except BaseException: return name, traceback.format_exc()[-1800:], time.time() - t
    finally: shutil.rmtree(str(tmp), ignore_errors=True)


if __name__ == "__main__":
    os.nice(10); names_ = sys.argv[1:] or ["usual", "send_alone", "stop", "problems", "far", "names", "program", "buttons", "led"]; bad = 0
    ps = [(n, subprocess.Popen([sys.executable, "-B", __file__, "-one", n], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)) for n in names_] if names_[0] != "-one" else []
    if not ps: r = one(names_[1]); print("%s %-11s %.1f s %s" % ("FAIL" if r[1] else "PASS", r[0], r[2], r[1]), flush=True); os._exit(bool(r[1]))
    for n, p in ps: print(p.communicate()[0].strip(), flush=True); bad += bool(p.returncode)
    print("RESULT:", "FAIL" if bad else "PASS"); sys.exit(bool(bad))
