#!/usr/bin/env python3
"""Laptop side of the adaptive link (board/tests/link_adaptive.py).
  prepare [files or folder] [--mode auto|16qam|0..7] [--channel auto|MHz] [--no-aes]
          boards, FPGAs, USRPs; quietest channel; signal check (gain, MCS); encryption + IQ of every file (the files are copied
          meanwhile; what is still in the board's RAM is not copied or made again); test transmission of the smallest file
  send [files or folder]     only the transmission; no name = everything in retina_images     status | stop
  calibrate <m>    the antennas stand <m> metres apart now: from then on the distance is estimated from the path loss"""
import hashlib, json, math, os, sys, threading, time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, HERE)
import boards, demo, quick_console, report, run_fast, run_link, run_quick, run_turbo
from boards import TESTS, USRP, shq
from run_fast import IN, OUT, Log, both, say
OLD_SOCK = demo.SOCK                                             # the system in fpga_link: only asked whether it is running
PROJECT = "/home/ahmed/Graduation Project 2/"
demo.SOCK = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "link_adaptive.sock")
demo.__file__ = os.path.abspath(__file__); demo.DEFAULT = PROJECT + "input.png"
demo.RESULTS = PROJECT + "fpga_link/results_updated"             # beside the results of the first system (Ahmed, 30 Dec 2026)
WORK, CACHE = "/dev/shm/adaptive", "/dev/shm/adaptive_cache"
OTHER_IN = "/dev/shm/link_in"                                    # files that the system in fpga_link already copied to the TX board: only read
PIECE = 40000                                                    # bytes copied at once: 0.5 s, so commands and log lines get through in between
FILES = ["board/tests/" + f for f in ("adaptive_radio.c", "fastops.c", "fastops.py", "fec.py", "link.py", "link_adaptive.py", "link_fast.py", "link_turbo.py", "link_turbo_quick.py", "measure.py", "measure_adaptive.py")]
CHANNELS = (2400, 2412, 2425, 2437, 2450, 2462, 2475)            # MHz; 2400 = the channel of all measurements so far
CALIBRATION = os.path.join(ROOT, "calibration.json")
KILL = run_quick.KILL.replace("P='", "P='[l]ink_adaptive|[m]easure_adaptive|").replace("[t]urbo_radio", "[t]urbo_radio|[a]daptive_radio")


def distance(loss):
    """Path loss -> metres, from the calibration and free-space loss (20 dB per factor 10). Indoors a rough estimate: walls and reflections count as distance."""
    try:
        c = json.load(open(CALIBRATION))
        return c["metres"] * 10 ** ((loss - c["loss"]) / 20)
    except (OSError, ValueError, KeyError, TypeError):
        return None


class Adaptive(run_quick.Quick):
    PROGRAM = "link_adaptive.py"
    FILES = ()                                                    # copied while the boards are still starting

    def __init__(self, extra=(), aes=True, say=say):
        t0 = time.time(); extra = list(extra)
        def option(name, value):
            if name in extra:
                i = extra.index(name); value = extra[i + 1]; del extra[i:i + 2]
            return value
        self.mode, self.channel = option("--mode", "auto"), option("--channel", "auto")
        if "--measure" in extra: extra.remove("--measure")          # demo.py's option for the other system
        self.args = " ".join(shq(x) for x in extra + ["--mode", self.mode]) + (" --aes --fpga-dir " + self.BOARD_AES if aes else "")
        self.aes, self.items, self.logs, self.boards, self.opened, self.test, self.here, self.failed = aes, {}, {}, {}, [], None, set(), None
        self.new, self.copier = self.enter(self.FILES)[1], None
        self.open(); self.setup(); self.finish(self.new)
        self.setup_time = time.time() - t0

    def open(self):
        ports, err = quick_console.ports(), []
        def work(port):
            try: self.board(port)
            except Exception as e: err.append(e)
        ts = [threading.Thread(target=work, args=(p,)) for p in ports]; [t.start() for t in ts]; [t.join() for t in ts]
        missing = [r for r in ("tx", "rx") if r not in self.boards]
        if err or missing:
            self.close()
            raise err[0] if err else RuntimeError("no board reaches the %s USRP (%s): USRP on? cable?" % (missing[0], USRP[missing[0]]) if ports else "no /dev/ttyUSB*: are the boards connected?")

    def board(self, port):
        x = quick_console.Quick(port); x.program = self.PROGRAM; self.opened.append(x)
        x.sh(KILL)
        dest = {"%s/%s" % (TESTS, os.path.basename(f)): os.path.join(ROOT, f) for f in FILES}
        A, B = USRP["tx"], USRP["rx"]
        out = x.sh("bash -c " + shq("mkdir -p %s; rm -rf %s %s; mkdir -p %s %s %s; ip -4 -o addr show eth0 | grep -q ' 192.168.10.1/' || { ip addr replace 192.168.10.1/24 brd + dev eth0; sleep 1; }; "
            "for n in 1 2 3; do for a in %s %s; do (ping -c1 -W1 $a > /dev/null 2>&1 && echo USRP $a) & done; wait -n && break; wait; done; echo SPEED $(cat /sys/class/net/eth0/speed); "
            "md5sum %s 2>/dev/null; grep -E 'radio: (no samples|recv|uhd|no memory)|Error|stopped' %s_[tr]x.log 2>/dev/null | tail -n 3 | sed 's/^/BEFORE: /'; cp -n %s/* %s/ 2>/dev/null; cd %s && md5sum * 2>/dev/null; true" % (TESTS, OUT, WORK, IN, OUT, WORK, A, B, " ".join(dest), WORK, OTHER_IN, IN, IN)))[1]
        role = [r for r, a in (("tx", A), ("rx", B)) if "USRP %s\n" % a in out]
        if len(role) != 1: return
        x.role = role[0]; self.boards[x.role] = x; setattr(self, x.role, x)
        say("  OK  %s board on %s, its USRP answers" % (x.role.upper(), port))
        for l in out.splitlines():
            if l.startswith("BEFORE: "): say("  %s board, why its program stopped last time: %s" % (x.role.upper(), l[8:].strip()))
        if "SPEED 1000\n" not in out: raise RuntimeError("%s board: Ethernet to the USRP does not run at 1000 Mbit/s: check the cable" % x.role.upper())
        for d, f in dest.items():
            if run_link.md5(f) + "  " + d not in out: x.put_big(d, open(f, "rb").read())
        if self.aes: self._put_aes(x)
        self.logs[x.role] = Log(x, "%s_%s.log" % (WORK, x.role))
        x.sh("cd %s && rm -f %s_%s.log && (nohup python3 -u %s %s --addr %s %s > %s_%s.log 2>&1 < /dev/null &)" % (TESTS, WORK, x.role, self.PROGRAM, x.role, USRP[x.role], self.args, WORK, x.role))
        if x.role == "tx":
            self.here = {tuple(l.split()) for l in out.splitlines() if len(l.split()) == 2 and "/" not in l}      # (md5, name) still in the board's RAM
            self.copy(self.new)
        self.wait(x, "READY", 90)                                 # the first start compiles the radio program: about 15 s more

    def wait(self, x, word, timeout):
        """Next log line with this word. While files are being copied the console may not be held for waiting."""
        end, log = time.time() + timeout, self.logs[x.role]
        while time.time() < end:
            busy = x.role == "tx" and self.copier and self.copier.is_alive()
            for line in log.lines(0 if busy else 0.5):
                if word + " " in line: return line
                if "FAILED" in line: raise RuntimeError(line.strip())
            if busy: time.sleep(0.15)
            elif not x.alive():
                log.lines(0.1); raise RuntimeError("the program on the %s board stopped: see its lines above" % x.role.upper())
        raise RuntimeError("%s board: no %s within %d s" % (x.role.upper(), word, timeout))

    # ---------- commands ----------
    def tell(self, x, text):
        x.retry("sh", cmd="echo %s > %s/cmd_%s" % (shq(text), WORK, x.role))

    def command(self, text): self.tell(self.tx, text)

    def ask(self, x, text, word, timeout=30):
        self.logs[x.role].lines(0); self.tell(x, text)
        return json.loads(self.wait(x, word, timeout).split(word + " ", 1)[1])

    # ---------- files ----------
    def enter(self, files):
        """File names -> (their slots, the slots that are new). Nothing is copied yet."""
        slots, new = [], []
        for image in files:
            data = open(image, "rb").read(); md5, ext = hashlib.md5(data).hexdigest(), os.path.splitext(image)[1].lower() or ".bin"
            slot = next((s for s, i in self.items.items() if i["md5"] == md5 and i["ext"] == ext), None)
            if slot is None:
                if len(data) > run_turbo.MAX_FILE: raise RuntimeError("%s has %d bytes: at most %d per file" % (os.path.basename(image), len(data), run_turbo.MAX_FILE))
                slot = len(self.items); new.append(slot); self.items[slot] = dict(image=image, md5=md5, data=data, ext=ext, upload=0.0, times=None, there=threading.Event())
            slots.append(slot)
        return slots, new

    def path(self, slot): return "%s/%s%s" % (IN, self.items[slot]["md5"][:8], self.items[slot]["ext"])

    def order(self, slots): return sorted(slots, key=lambda s: -len(self.items[s]["data"]))      # the largest first: the board makes its packets while the others are copied

    def copy(self, slots):
        """In the background: these files to the TX board, except those that are still there."""
        self.trouble = None
        def work():
            try:
                for s in self.order(slots):
                    it, path, t = self.items[s], self.path(s), time.time()
                    if (it["md5"], os.path.basename(path)) not in self.here:
                        self.put(path, it["data"]); self.here.add((it["md5"], os.path.basename(path)))
                    it["upload"] = time.time() - t; it["there"].set()
            except Exception as e: self.trouble = e
        self.copier = threading.Thread(target=work, daemon=True); self.copier.start()

    def put(self, path, data):
        """put_big in smaller pieces, with a short pause after each: others also need the console."""
        x, tmp = self.tx, "/dev/shm/_adaptive_put"; x.sh("rm -rf %s; mkdir -p %s" % (tmp, tmp))
        for i in range(0, len(data), PIECE):
            x.retry("put", data[i:i + PIECE], path="%s/%05d" % (tmp, i // PIECE)); time.sleep(0.004)
        rc, out = x.sh("cat %s/* > %s && rm -rf %s && md5sum < %s" % (tmp, shq(path), tmp, shq(path)))
        if rc or hashlib.md5(data).hexdigest() not in out: raise IOError("TX board: %s was not copied correctly" % path)

    def finish(self, slots):
        """The board encrypts every file and makes its packets as soon as it is there."""
        todo, left = self.order(slots), set(slots); end, log = time.time() + 60 + 40 * len(slots), self.logs["tx"]
        while left:
            if self.trouble: raise self.trouble
            while todo and self.items[todo[0]]["there"].is_set(): s = todo.pop(0); self.command("load %d %s" % (s, self.path(s)))
            busy = self.copier.is_alive()
            for line in log.lines(0 if busy else 0.3):
                if "FAILED" in line: raise RuntimeError(line.strip())
                if "LOADED {" not in line: continue
                t = json.loads(line[line.index("{"):]); left.discard(t["slot"]); it = self.items[t["slot"]]; it["times"] = t
                say("  prepared: %-34s %7d bytes  %s, %s" % (os.path.basename(it["image"])[:34], t["bytes"], "copied in %.1f s" % it["upload"] if it["upload"] > .1 else "was on the board",
                    "packets from its memory" if t["cached"] else "encrypted + packets in %.2f s" % t["total"]))
            if busy: time.sleep(0.15)
            elif time.time() > end or left and not self.tx.alive():
                log.lines(0.1); raise RuntimeError("the program on the TX board stopped or does not answer: see its lines above")

    def load_many(self, files, start=False):
        slots, new = self.enter(files)
        if new:
            try: self.copy(new); self.finish(new)
            except Exception:
                for s in new: self.items.pop(s, None)
                raise
        return slots

    def tune(self, mhz): both(lambda x: self.ask(x, "freq %.0f" % (mhz * 1e6), "FREQ"), self.tx, self.rx); self.mhz = mhz

    def setup(self):
        """Channel, gains, MCS."""
        if self.channel == "auto":
            best, n = None, both(lambda x: self.ask(x, "scan 100 " + ",".join("%d" % (f * 1000000) for f in CHANNELS), "SCAN"), self.tx, self.rx)
            for k, f in enumerate(CHANNELS):
                busy, mean = max(r[k]["busy"] for r in n.values()), max(r[k]["mean"] for r in n.values())
                say("  channel %d MHz: %4.1f %% busy, mean level %.0f" % (f, busy * 100, mean))
                key = (round(busy, 2), round(20 * math.log10(max(mean, 1)) / 3))      # differences under 1 % / 3 dB do not count: the first one stays
                if best is None or key < best[0]: best = (key, f)
            self.tune(best[1])
        else: self.tune(float(self.channel))
        p = self.probe = self.ask(self.tx, "probe", "PROBE", 40); d = distance(p["loss"])
        say("  OK  channel %.0f MHz, SNR %d dB, level %d dBFS, receiver gain %d dB, transmitter %.0f dB -> MCS%d (%s)%s" % (self.mhz, p["snr"], p["level"], p["rx_gain"], p["tx_gain"], p["mcs"], report.MCS[p["mcs"]],
            "" if d is None else ", about %.1f m" % d))

    # ---------- sending ----------
    def follow(self, x, words=("TIMES",), timeout=0):
        """demo / run_turbo ask for 20 s; a weak link may need longer. When one side fails, the other one is not waited for."""
        end, log = time.time() + 240, self.logs[x.role]
        while time.time() < end:
            for line in log.lines():
                if "FAILED" in line: self.failed = line.strip(); raise RuntimeError(self.failed)
                if any(w + " {" in line for w in words): return json.loads(line[line.index("{"):])
            if self.failed: raise RuntimeError(self.failed)
            if not x.alive():
                log.lines(0.1); self.failed = "the program on the %s board stopped" % x.role.upper(); raise RuntimeError(self.failed)
        raise RuntimeError("%s board: nothing within 240 s" % x.role.upper())

    def send(self, slots, fetch=True):
        """Only the transmission; "same" = the MD5 of the received files, taken on the RX board. The files themselves come with fetch()."""
        self.failed = None
        self.rx.sh("rm -f %s/job.pkl %s/measured.txt" % (WORK, WORK))
        r = run_turbo.Turbo.send(self, slots, False); r["mhz"] = self.mhz; stamp = time.strftime("%Y%m%d_%H%M%S")
        for f in r["files"]: f["path"] = "%s/received/received_%s_%d%s" % (ROOT, stamp, f["slot"], self.items[f["slot"]]["ext"])
        return r

    def fetch(self, r):
        """The received files over USB to the laptop, compared byte by byte. The RX board measures its samples at the same time."""
        self.rx.sh("cd %s && (for i in $(seq 30); do [ -e %s/job.pkl ] && break; sleep 0.1; done; PYTHONPATH=%s timeout 60 taskset -c 1 nice -n 19 python3 measure_adaptive.py %s; echo END) > %s/measured.txt 2>&1 < /dev/null &" % (
            TESTS, WORK, self.BOARD_AES if self.aes else "/home/xilinx/jupyter_notebooks", ",".join(str(f["slot"]) for f in r["files"]), WORK))
        t, where = time.time(), {f["slot"]: f["path"] for f in r["rx"]["files"]}
        for f in r["files"]:
            got = self.rx.retry("get", path=where[f["slot"]])[1]
            os.makedirs(os.path.dirname(f["path"]), exist_ok=True)
            with open(f["path"], "wb") as o: o.write(got)
            f["same"] = got == self.items[f["slot"]]["data"]
        r["same"] = all(f["same"] for f in r["files"]); r["download"] = time.time() - t
        if not r["same"]: print("NOT IDENTICAL after copying to the laptop: " + ", ".join(os.path.basename(f["image"]) for f in r["files"] if not f["same"]), flush=True)

    def measure(self, slots):
        """SNR, damaged packets and bit errors of the last send, measured on the RX board since fetch(). None if not possible."""
        end, out = time.time() + 60, ""
        while time.time() < end and not out.rstrip().endswith("END"): out = self.rx.sh("cat %s/measured.txt" % WORK)[1]; time.sleep(0.2)
        line = next((x for x in out.splitlines() if x.startswith("MEASURED {")), None)
        if line is None: print("no measurement: " + out.strip()[-600:], flush=True); return None
        return json.loads(line[9:])

    def close(self):
        def end(x):
            try: x.sh(KILL); x.call("quit"); x.ser.baudrate = 115200; x.ser.close()
            except Exception: pass
        both(end, *self.opened)


# ---------- result ----------
def used(tr):
    return ", ".join("MCS%d x %d" % (k, sum(x["mcs"] == k for x in tr)) for k in sorted({x["mcs"] for x in tr}))


def steps(r):
    """The line under the pictures and after send.sh: as before, with the Block ACKs instead of the rounds."""
    t = r["tx"]; return [x if not x.endswith("round(s)") else "%d Block ACKs, %s" % (len(t["trace"]), used(t["trace"])) for x in old_steps(r)]


def lines(r):
    """What only this system has: text for the report"""
    t, tr = r["tx"], r["tx"]["trace"]; d = distance(t["loss"]); full = [x for x in tr if x["round"] == 1]; span = lambda v: "%.0f" % min(v) if round(min(v)) == round(max(v)) else "%.0f to %.0f" % (min(v), max(v))
    return ["ADAPTIVE LINK   chosen for every block from its signal", "  Block ACK           %d, one after every block of at most 64 packets" % len(tr),
            "  modulation          %s  (blocks)" % used(tr), "  FEC                 convolutional code of the MCS + %s Reed-Solomon packets per block" % span([x["sent"] - x["k"] for x in full]),
            "  gains               receiver %s dB, transmitter %s dB" % (span([x["rx_gain"] for x in tr]), span([x["tx_gain"] for x in tr]))] + (["  distance            about %.1f m (estimated from the path loss)" % d] if d else [])


def track(r):
    """Modulation and signal path block by block. The path loss does not depend on the gains: +6 dB is about twice the distance in the open,
    or something (a person, a wall) in between. Single readings vary by 1 to 2 dB, so 3 dB for at least two blocks counts as a movement."""
    tr = r["tx"]["trace"]; t0 = tr[0]["t"]; ms = [(x["t"] - t0) * 1e3 for x in tr]; mid = lambda v: sorted(v)[len(v) // 2]
    loss = [mid([y["loss"] for y in tr[max(0, i - 1):i + 2]]) if 0 < i < len(tr) - 1 else x["loss"] for i, x in enumerate(tr)]
    first = mid([x["loss"] for x in tr[:5]]); path = [v - first for v in loss]; name = lambda k: "MCS%d %s" % (k, report.MCS[k]); out = []
    for k in sorted({x["mcs"] for x in tr}, reverse=True):
        out.append("%-16s %3d block%s %4d packets" % (name(k), sum(x["mcs"] == k for x in tr), "s," if sum(x["mcs"] == k for x in tr) > 1 else ", ", sum(x["sent"] for x in tr if x["mcs"] == k)))
    ch = [i for i in range(1, len(tr)) if tr[i]["mcs"] != tr[i - 1]["mcs"]]; room = 5
    out.append("changes: %s" % (len(ch) or "none, the same modulation all the time"))
    for i in ch[:room] if len(ch) <= room else ch[:room - 1]:      # the Block ACK before the change decided it
        out.append(" %5.2f s  %-15s > %-15s SNR %d" % (ms[i] / 1e3, name(tr[i - 1]["mcs"]), name(tr[i]["mcs"]), tr[i - 1]["snr"]))
    if len(ch) > room: out.append(" ... %d more, see blocks.png" % (len(ch) - room + 1))
    state, moves = 0, []
    for i, p in enumerate(path):
        now = 0 if abs(p) < 3 else 1 if p > 0 else -1
        if now != state and (i + 1 == len(path) or (0 if abs(path[i + 1]) < 3 else 1 if path[i + 1] > 0 else -1) == now) and len(path) > 1:
            part = path[i:next((j for j in range(i, len(path)) if (abs(path[j]) < 3) == (now != 0)), len(path))]; top = max(part, key=abs); d = distance(first + top)
            moves.append(" %5.2f s  %s" % (ms[i] / 1e3, "back to the signal of the start" if not now else "%.0f dB %s%s" % (abs(top), "weaker: farther or blocked" if now > 0 else "stronger: closer", ", ~%.1f m" % d if d else "")))
            state = now
    out.append("movement: " + ("seen in the signal" if moves else "none seen (path within 3 dB)")); out += moves[:3] + ([" ... %d more" % (len(moves) - 3)] if len(moves) > 3 else [])
    return dict(ms=ms, mcs=[x["mcs"] for x in tr], path=path, end=max(ms[-1] + tr[-1]["took"] * 1e3, 1), lines=out,
                title="modulation of every block: " + ("%d change%s" % (len(ch), "s" * (len(ch) > 1)) if ch else "no change"))


def make_report(folder, r, m, prep, stamp, note=""):
    """report.png + report.txt in the form of the first system; trace.json; blocks.png = signal, MCS, gain and loss block by block"""
    json.dump(r["tx"], open(os.path.join(folder, "trace.json"), "w"))
    try: blocks_picture(folder, r, stamp, note)
    except Exception as e: print("blocks.png: %r" % e, flush=True)
    return old_report(folder, dict(r, extra=lines(r), track=track(r)), m, prep, stamp, note)


def blocks_picture(folder, r, stamp, note=""):
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.ticker import MaxNLocator
    t, tr = r["tx"], r["tx"]["trace"]; INK, SOFT, GRID, BLUE, ORANGE = report.INK, report.SOFT, report.GRID, report.BLUE, report.ORANGE
    fig = Figure(figsize=(14, 10), dpi=100, facecolor="white"); FigureCanvasAgg(fig); x = list(range(1, len(tr) + 1))
    fig.text(.07, .965, "Adaptive link: %d file%s in %.2f s, %.2f Mbit/s, %s" % (t["files"], "s" * (t["files"] > 1), t["total"], t["bytes"] * 8e-6 / t["total"], "all bytes identical" if r["same"] else "NOT IDENTICAL"), fontsize=17, fontweight="bold", color=INK)
    fig.text(.07, .94, "%s   |   one point = one block and its Block ACK   %s" % (stamp, note), fontsize=11, color=SOFT)
    rows = (("Signal quality (SNR, dB)", [q["snr"] for q in tr], "line"), ("Chosen modulation and code rate", [q["mcs"] for q in tr], "step"), ("Receiver gain (dB)", [q["rx_gain"] for q in tr], "step"), ("Lost packets in the block (%)", [100 * (1 - q["got"] / q["sent"]) if q["sent"] > 32 else 0 for q in tr], "bar"))
    for i, (title, y, kind) in enumerate(rows):
        ax = fig.add_axes((.13, .745 - i * .225, .83, .155)); ax.set_title(title, loc="left", fontsize=12, color=INK); ax.set_axisbelow(True); ax.grid(axis="y", color=GRID, lw=.8); ax.tick_params(colors=SOFT, labelsize=10)
        for s in ("top", "right"): ax.spines[s].set_visible(False)
        for s in ("left", "bottom"): ax.spines[s].set_color(GRID)
        if kind == "bar": ax.bar(x, y, width=.7, color=ORANGE); ax.set_ylim(0, max(10, max(y) * 1.1)); ax.set_xlabel("block number, in sending order", color=SOFT)
        else:
            ax.plot(x, y, color=BLUE, lw=2, drawstyle="steps-post" if kind == "step" else "default", marker="o", ms=5 if len(x) < 60 else 0)
        if i == 1: ax.set_ylim(-.5, 7.5); ax.set_yticks(range(8)); ax.set_yticklabels(["MCS%d  %s" % (k, n) for k, n in enumerate(report.MCS)], fontsize=8.5)
        elif kind != "bar": ax.set_ylim(min(y) - 3, max(y) + 3)
        ax.set_xlim(.4, len(x) + .6); ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    fig.savefig(os.path.join(folder, "blocks.png"))


old_steps, old_report = demo.steps, report.report
demo.steps, report.report = steps, make_report


def expand(args):
    """Folders -> their files (as prepare_all.sh of fpga_link does); no file at all -> the retina pictures and the video of the project."""
    out, files = [], 0
    for i, a in enumerate(args):
        value = i and args[i - 1] in ("--mode", "--channel")
        if os.path.isdir(a) and not value:
            fs = [os.path.join(a, n) for n in sorted(os.listdir(a)) if not n.startswith(".") and n != "SOURCES.md" and os.path.isfile(os.path.join(a, n)) and 0 < os.path.getsize(os.path.join(a, n)) <= run_turbo.MAX_FILE]
            out += fs; files += len(fs)
        else: out.append(a); files += os.path.isfile(a) and not value
    return out if files else expand([PROJECT + "fpga_link/retina_images"]) + out


def main():
    cmd, rest = (sys.argv[1:2] or ["help"])[0], sys.argv[2:]
    if cmd == "serve": Adaptive.FILES = [x for x in rest if not x.startswith("-") and os.path.isfile(x)]; demo.serve(rest, Adaptive)
    elif cmd == "prepare":
        mine, demo.SOCK = demo.SOCK, OLD_SOCK; other = demo.ask(dict(op="status"), 5); demo.SOCK = mine
        if other: sys.exit("The other system (fpga_link) is using the boards. Nothing was changed. Run its ./stop.sh first.")
        if any(x.startswith("--") for x in rest) and (demo.ask(dict(op="status"), 5) or {}).get("ready"): sys.exit("already prepared with its own options: run ./stop.sh first")
        sys.exit(demo.prepare(expand(rest)))
    elif cmd == "send": sys.exit(demo.send(expand(rest)))     # no name = the whole folder; a file that is new since prepare is prepared first
    elif cmd == "stop": print("stopped" if demo.ask(dict(op="stop"), 40) else "nothing was running")
    elif cmd == "status": print(demo.ask(dict(op="status"), 5) or "nothing is prepared")
    elif cmd == "calibrate":
        try: metres = float(rest[0]); assert metres > 0
        except (IndexError, ValueError, AssertionError): sys.exit("calibrate <distance between the antennas in metres>")
        runs = sorted(d for d in os.listdir(demo.RESULTS) if os.path.exists(os.path.join(demo.RESULTS, d, "trace.json"))) if os.path.isdir(demo.RESULTS) else []
        if not runs: sys.exit("send something first: the path loss of the last transmission is used")
        loss = json.load(open(os.path.join(demo.RESULTS, runs[-1], "trace.json")))["trace"]; loss = sorted(x["loss"] for x in loss)[len(loss) // 2]; json.dump(dict(metres=metres, loss=loss, run=runs[-1]), open(CALIBRATION, "w"))
        print("saved: %.1f dB (relative) at %.2f m, from the transmission %s" % (loss, metres, runs[-1]))
    else: print(__doc__)


if __name__ == "__main__":
    main()
