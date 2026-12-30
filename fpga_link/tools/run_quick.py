"""Laptop side of link_turbo_quick.py: both boards ready in seconds. Everything that can run at the same time does:
both boards; and on the TX board copying the files while its program is still starting. Sending is run_turbo.Turbo's, unchanged."""
import hashlib, json, os, threading, time
import quick_console, run_fast, run_link, run_turbo
from boards import USRP
from run_fast import IN, OUT, ROOT, TESTS, Log, both, say, shq

PROGRAM = "board/tests/link_turbo_quick.py"
SYNC = run_link.SYNC + [(PROGRAM, TESTS), ("board/tests/measure_quick.py", TESTS)]
CMD, CACHE = "/dev/shm/link/cmd", "/dev/shm/link_cache"
# first the python programs: they close the USRP; a radio that is still there after 1.5 s (waiting for a signal) is ended too
KILL = ("P='[l]ink_fast|[l]ink_turbo|[l]ink[.]py|[l]ink_radio[.]py|[m]easure(_quick)?[.]py'; A=\"$P|[t]urbo_radio\"; gone() { for i in $(seq $1); do pgrep -f \"$A\" > /dev/null || exit 0; sleep 0.05; done; }; "
        "pkill -f \"$P\"; gone 30; pkill -f \"$A\"; gone 40; pkill -9 -f \"$A\"; true")


class Quick(run_turbo.Turbo):
    PROGRAM = os.path.basename(PROGRAM)
    FILES = ()                                                    # prepared during the start
    GROUP = 2000000                                               # bytes in one transmission: 1.5 MB in one 2.6-3.0 s, in two 3.1-5.3 s (5 of each, 27 Dec 2026)

    def __init__(self, extra=(), aes=False, say=say):
        t0 = time.time(); self.t0 = t0
        self.aes, self.there, self.items, self.logs, self.boards, self.opened, self.test = aes, {}, {}, {}, {}, [], None
        extra = list(extra) + ([] if "--reserve" in extra else ["--reserve", "0.4"])      # parity for a second round, prepared with the rest
        extra += [] if "--fb-timeout" in extra else ["--fb-timeout", "1.3"]               # repairing the video takes up to 1 s; asking earlier sent all again
        self.args = " ".join(shq(x) for x in extra) + (" --aes --fpga-dir " + self.BOARD_AES if aes else "")
        self.key = self.cache_key()
        ports, err, slots = quick_console.ports(), [], []
        def work(port):
            try:
                self.board(port)
            except Exception as e:
                err.append(e)
        ts = [threading.Thread(target=work, args=(p,)) for p in ports]
        [t.start() for t in ts]; [t.join() for t in ts]
        missing = [r for r in ("tx", "rx") if r not in self.boards]
        if err or missing:
            self.close()
            raise err[0] if err else RuntimeError("no board reaches the %s USRP (%s): USRP on? cable?" % (missing[0], USRP[missing[0]]) if ports else "no /dev/ttyUSB*: are the boards connected?")
        self.setup_time = time.time() - t0
        say("  OK  both boards ready, %d file(s) prepared" % len(self.items))

    def cache_key(self):
        """Everything a prepared file depends on besides the file itself and its slot."""
        h = hashlib.md5(self.args.encode())
        for f in sorted({os.path.join(ROOT, f) for f, _ in SYNC} | ({self.COMBINED + ".bit", self.AES_DIR + "image_test/aes_ctr_model.py", self.AES_DIR + "board_test/board_test.py"} if self.aes else set())):
            h.update(open(f, "rb").read())
        return h.hexdigest()[:12]

    def board(self, port):
        """One board from the console to the running program (the TX board: also its files)."""
        x = quick_console.Quick(port); x.program = self.PROGRAM; self.opened.append(x)
        x.sh(KILL)
        dest = {"%s/%s" % (d, os.path.basename(f)): os.path.join(ROOT, f) for f, d in SYNC}
        A, B = USRP["tx"], USRP["rx"]
        look = ("rm -rf %s /dev/shm/fast_*.log %s; mkdir -p %s %s /dev/shm/link; "
                "ip -4 -o addr show eth0 | grep -q ' 192.168.10.1/' || { ip addr replace 192.168.10.1/24 brd + dev eth0; sleep 1; }; "
                "for n in 1 2 3; do for a in %s %s; do (ping -c1 -W1 $a > /dev/null 2>&1 && echo USRP $a) & done; wait -n && break; wait; done; "
                "md5sum %s 2>/dev/null; echo SPEED $(cat /sys/class/net/eth0/speed); cd %s 2>/dev/null && md5sum *; ls -d %s/%s/*/item 2>/dev/null; kill $(jobs -p) 2>/dev/null; true"
                % (OUT, CMD, IN, OUT, A, B, " ".join(dest), IN, CACHE, self.key))
        out = x.sh("bash -c " + shq(look))[1]
        role = [r for r, a in (("tx", A), ("rx", B)) if "USRP %s\n" % a in out]
        if len(role) != 1:
            return
        x.role = role[0]; self.boards[x.role] = x; setattr(self, x.role, x)
        say("  OK  %s board on %s, its USRP answers" % (x.role.upper(), port))
        if "SPEED 1000\n" not in out:
            raise RuntimeError("%s board: Ethernet to the USRP does not run at 1000 Mbit/s: check the cable" % x.role.upper())
        for d, f in dest.items():
            if run_link.md5(f) + "  " + d not in out:
                if "  " + d + "\n" in out:                        # keep the board's first version, once
                    x.sh("mkdir -p %s%s && cp -n %s %s%s/" % (run_link.BACKUP, os.path.dirname(d), d, run_link.BACKUP, os.path.dirname(d)))
                x.put_big(d, open(f, "rb").read()); say("%s board: new version of %s" % (x.role.upper(), d))
        if self.aes:
            self._put_aes(x)
        self.logs[x.role] = Log(x, "/dev/shm/fast_%s.log" % x.role)
        cache = " --cache " + self.key if x.role == "tx" else ""
        x.sh("cd %s && (nohup python3 -u %s %s --addr %s %s%s > /dev/shm/fast_%s.log 2>&1 < /dev/null &)" % (TESTS, self.PROGRAM, x.role, USRP[x.role], self.args, cache, x.role))
        if x.role == "tx":
            self.cached = {l.split("/")[-2] for l in out.splitlines() if l.endswith("/item")}
            self.here = {tuple(l.split()) for l in out.splitlines() if len(l.split()) == 2 and "/" not in l}      # (md5, name) still in the board's RAM
            x.sh("for i in $(seq 100); do [ -p %s ] && break; sleep 0.05; done" % CMD)
            self.load_many(self.FILES, start=True)
        else:
            self.logs[x.role].until(["READY"], 60)
            say("  OK  RX board is receiving")

    # ---------- files ----------
    def load(self, image, slot=None):
        return self.load_many([image])[0]

    def load_many(self, files, start=False):
        """Copy, and let the board prepare one file while the next one is copied. -> slot numbers"""
        slots, wait = [], []
        try:
            for image in files:
                data = open(image, "rb").read(); md5, ext = hashlib.md5(data).hexdigest(), os.path.splitext(image)[1].lower() or ".bin"
                slot = next((s for s, i in self.items.items() if i["md5"] == md5 and i["ext"] == ext), None)
                if slot is None:
                    if len(data) > run_turbo.MAX_FILE:
                        raise RuntimeError("%s has %d bytes: at most %d per file" % (os.path.basename(image), len(data), run_turbo.MAX_FILE))
                    mine = {int(c.split(".")[1]): c for c in self.cached if c.startswith(md5) and c.endswith(ext if ext != ".bin" else "")}
                    slot = next((s for s in sorted(mine) if s not in self.items), None); entry = mine.get(slot); t = time.time()
                    if slot is None:                              # a number that no prepared file in the cache wants
                        used = set(self.items) | {int(c.split(".")[1]) for c in self.cached}
                        slot = next(s for s in range(256) if s not in used) if len(used) < 256 else next(s for s in range(256) if s not in self.items)
                        path = "%s/%s%s" % (IN, md5[:8], ext)
                        if (md5, os.path.basename(path)) not in self.here:
                            self.tx.put_big(path, data, 100000)
                    self.items[slot] = dict(image=image, md5=md5, data=data, ext=ext, upload=time.time() - t, times=None); wait.append(slot)
                    self.command("cached %d %s" % (slot, entry) if entry else "load %d %s" % (slot, path))
                slots.append(slot)
            self.collect(set(wait), start)
        except Exception:
            for s in wait: self.items.pop(s, None)
            raise
        return slots

    def collect(self, slots, ready):
        """Wait for the LOADED line of every slot (and for READY at the start)."""
        end, log = time.time() + 60 + 15 * len(slots), self.logs["tx"]
        while slots or ready:
            for line in log.lines():
                if "FAILED" in line:
                    raise RuntimeError(line.strip())
                if "READY" in line:
                    ready = False
                if "LOADED {" in line:
                    t = json.loads(line[line.index("{"):]); slots.discard(t["slot"]); self.items[t["slot"]]["times"] = t
                    it = self.items[t["slot"]]
                    say("  prepared: %-34s %7d bytes  %s" % (os.path.basename(it["image"])[:34], t["bytes"], "was still there (%.0f ms)" % (t["total"] * 1e3) if t.get("cached") else
                        "copied in %.2f s, encrypted and prepared in %.2f s" % (it["upload"], t["total"])))
            if (slots or ready) and (time.time() > end or not self.tx.alive()):
                log.lines(0.1); raise RuntimeError("the program on the TX board stopped or does not answer: see its lines above")

    def send(self, slots, fetch=True):
        """demo.py sends everything twice as a test. Once is enough here: the second request gets the result of the first."""
        if not fetch and self.test:
            r, self.test = self.test, None; return r
        r = self.send_groups(slots, fetch)
        self.test = r if not fetch and self.test is None and r["same"] else None
        return r

    def groups(self, slots):
        out, size = [[]], 0
        for x in slots:
            n = len(self.items[x]["data"])
            if out[-1] and size + n > self.GROUP:
                out.append([]); size = 0
            out[-1].append(x); size += n
        return out

    def follow(self, x, words=("TIMES",), timeout=60):
        line = self.logs[x.role].until(list(words) + ["FAILED"], timeout)
        if "FAILED" in line:
            raise RuntimeError(line.strip())
        return dict(json.loads(line[line.index("{"):]), clock=float(line.split()[0]))      # the board's own time of this line

    def send_groups(self, slots, fetch):
        """More than GROUP bytes: several transmissions directly one after the other, one result. total = first command to last ACK, pauses included."""
        gs = self.groups(slots)
        self.rx.sh("rm -rf /dev/shm/link/jobs /dev/shm/link/job.pkl /dev/shm/link/train*.bin" + ("; mkdir /dev/shm/link/jobs" if len(gs) > 1 else ""))
        if len(gs) == 1:
            return run_turbo.Turbo.send(self, slots, fetch)
        rs = []
        for g in gs:
            if rs and "--measure" in self.args:                   # the receiver listens again when it has put the samples away
                self.rx.sh("for i in $(seq 100); do [ -d /dev/shm/link/jobs/%d ] && break; sleep 0.02; done" % min(last))
            rs.append(run_turbo.Turbo.send(self, g, False)); last = g
        ts = [r["tx"] for r in rs]; t = time.time()
        first = dict(packets=sum(x["trace"][0]["packets"] for x in ts)); add = lambda k: sum(x[k] for x in ts)
        tx = dict(total=ts[-1]["clock"] - ts[0]["clock"] + ts[0]["total"], air=add("air"), rounds=max(x["rounds"] for x in ts), packets=add("packets"), files=add("files"), bytes=add("bytes"),
                  trace=[first] + [y for x in ts for y in x["trace"][1:]], parts=[x["total"] for x in ts])
        files = [f for r in rs for f in r["files"]]
        if fetch:
            where = {f["slot"]: f["path"] for r in rs for f in r["rx"]["files"]}
            for f in files:
                it = self.items[f["slot"]]; got = self.rx.retry("get", path=where[f["slot"]])[1]
                f["path"] = "%s/received/received_%s_%d%s" % (ROOT, time.strftime("%Y%m%d_%H%M%S"), f["slot"], it["ext"])
                with open(f["path"], "wb") as o: o.write(got)
                f["same"] = got == it["data"]
        return dict(tx=tx, rx=rs[-1]["rx"], files=files, same=all(f["same"] for f in files), confirm=t - t, download=time.time() - t)

    def measure(self, slots):
        gs = self.groups(slots); self.end = time.time() + 28       # for everything: 1.68 MB at MCS5 need 21.6 s, and stop.sh waits at most 40 s
        if len(gs) == 1:
            return self.measure_one(slots)
        ms = []
        for g in gs:
            self.rx.sh("cd /dev/shm/link && for i in $(seq 30); do [ -d jobs/%d ] && break; sleep 0.1; done; mv jobs/%d/* . " % (min(g), min(g)))
            ms.append(self.measure_one(g))
        self.rx.sh("rm -rf /dev/shm/link/jobs")
        return join(ms)

    def measure_one(self, slots):
        """Turbo.measure with a time limit: after a long send with several rounds it took minutes, and everything else had to wait."""
        sh = self.rx.sh
        self.rx.sh = lambda timeout=30, cmd="": sh(cmd.replace("nice -n 19 python3 measure.py", "timeout %d nice -n 19 python3 measure_quick.py" % max(3, self.end - time.time())), timeout)
        try:
            return run_turbo.Turbo.measure(self, slots)
        finally:
            del self.rx.sh

    def close(self):
        def end(x):
            try:
                x.sh(KILL); x.call("quit"); x.ser.baudrate = 115200; x.ser.close()
            except Exception:
                pass
        both(end, *self.opened)


def join(ms):
    """The measurements of several transmissions as one (None when one of them is missing)."""
    if not all(m and "first_got" in m for m in ms):
        return None
    out, at = dict(ms[0], points=[], files=[f for m in ms for f in m["files"]]), 0.0
    for m in ms:
        out["points"] += [[p[0] + at] + list(p[1:]) for p in m["points"]]; at = max([p[0] for p in out["points"]] or [0]) + 50
    for k in ("first_sent", "first_got", "first_damaged", "first_missing", "trains", "calls"):
        out[k] = sum(m[k] for m in ms)
    for k, size in (("ber_first", lambda m: sum(f["blob"] for f in m["files"])), ("ber_received", lambda m: m["first_sent"])):
        out[k] = sum((m[k] or 0) * size(m) for m in ms) / sum(map(size, ms))
    return out
