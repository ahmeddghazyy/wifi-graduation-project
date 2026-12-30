"""Laptop side of link_turbo.py: load() prepares files on the TX board, send() is only the transmission."""
import hashlib, json, os, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_fast, run_link
from run_fast import IN, OUT, ROOT, TESTS, both, shq

run_link.SYNC += [("board/tests/%s" % f, TESTS) for f in ("fastops.c", "fastops.py", "link_turbo.py", "turbo_radio.c", "measure.py")]

SLOW = threading.Lock()
MAX_FILE = 2000000                                               # the AES buffer on the board holds 2 MB


class Turbo(run_fast.System):
    PROGRAM = "link_turbo.py"

    def __init__(self, *a, **k):
        self.items = {}                                           # slot -> dict(image, md5, data, times)
        run_fast.System.__init__(self, *a, **k)

    @staticmethod
    def _console(b):
        """Only link_console.py goes over the slow console; every other new or changed file over the fast one."""
        b.sh("pkill -f 'link_fast'; pkill -f 'link_turbo'; pkill turbo_radio; pkill -f 'link.py'; pkill -f link_radio.py; sleep 0.5; "
             "rm -rf %s /dev/shm/fast_*.log; mkdir -p %s %s /dev/shm/link" % (OUT, IN, OUT))
        dest = {"%s/%s" % (d, os.path.basename(f)): os.path.join(ROOT, f) for f, d in run_link.SYNC}
        con = TESTS + "/link_console.py"
        if run_link.md5(dest[con]) not in b.sh("md5sum " + con)[1]:
            with SLOW:                                            # boards.py silences the whole program while it copies
                b.push([dest[con]], TESTS)
        x = run_fast.Fast(b)
        have = x.sh("md5sum %s 2>/dev/null" % " ".join(dest))[1]
        for d, f in dest.items():
            if run_link.md5(f) + "  " + d not in have:
                old = d in have
                if old:                                           # keep the board's first version, once
                    x.sh("mkdir -p %s%s && cp -n %s %s%s/" % (run_link.BACKUP, os.path.dirname(d), d, run_link.BACKUP, os.path.dirname(d)))
                x.put_big(d, open(f, "rb").read())
                run_fast.say("%s board: %s %s" % (b.role.upper(), "updated" if old else "added", d))
        return x

    def command(self, text):
        self.tx.retry("sh", cmd="echo %s > /dev/shm/link/cmd" % shq(text))

    def follow(self, x, words=("TIMES",), timeout=60):
        line = self.logs[x.role].until(list(words) + ["FAILED"], timeout)
        if "FAILED" in line:
            raise RuntimeError(line.strip())
        return json.loads(line[line.index("{"):])

    def load(self, image, slot=None):
        """Copy the file to the TX board, encrypt it there and make its packets and IQ. -> its slot number"""
        data = open(image, "rb").read(); md5 = hashlib.md5(data).hexdigest()
        for s, x in self.items.items():
            if x["md5"] == md5 and x["ext"] == (os.path.splitext(image)[1].lower() or ".bin"):
                return s
        if len(data) > MAX_FILE:
            raise RuntimeError("%s has %d bytes: at most %d per file" % (os.path.basename(image), len(data), MAX_FILE))
        slot = len(self.items) if slot is None else slot
        ext, t = os.path.splitext(image)[1].lower() or ".bin", time.time()
        path = "%s/%s%s" % (IN, md5[:8], ext)
        self.tx.put_big(path, data); up = time.time() - t
        self.logs["tx"].lines(0)
        self.command("load %d %s" % (slot, path))
        times = self.follow(self.tx, ("LOADED",))
        self.items[slot] = dict(image=image, md5=md5, data=data, ext=ext, upload=up, times=times)
        return slot

    def send(self, slots, fetch=True):
        """Only the transmission. -> dict(tx = times, rx = times with one entry per file, files = [...])"""
        for x in self.logs.values():
            x.lines(0)
        t0 = time.time()
        self.command("send " + ",".join(map(str, slots)))
        r = both(lambda x: self.follow(x, timeout=20), self.tx, self.rx); t1 = time.time()
        by = {f["slot"]: f for f in r["rx"]["files"]}
        out = []
        os.makedirs(ROOT + "/received", exist_ok=True)
        for s in slots:
            f, it = by[s], self.items[s]
            one = dict(slot=s, image=it["image"], bytes=len(it["data"]), same=f["md5"] == it["md5"], repaired=f["repaired"], decrypt=f["decrypt"], after=f["after"])
            if fetch:                                             # compare the real bytes, not only the board's MD5
                got = self.rx.retry("get", path=f["path"])[1]
                one["path"] = "%s/received/received_%s_%d%s" % (ROOT, time.strftime("%Y%m%d_%H%M%S"), s, it["ext"])
                with open(one["path"], "wb") as o:
                    o.write(got)
                one["same"] = got == it["data"]
            out.append(one)
        return dict(tx=r["tx"], rx=r["rx"], files=out, same=all(x["same"] for x in out), confirm=t1 - t0, download=time.time() - t1)

    def measure(self, slots):
        """After send(): SNR, bit errors and packets of that send, measured on the RX board (needs --measure). None if not possible."""
        rc, out = self.rx.sh(timeout=60, cmd="cd %s && for i in $(seq 30); do [ -e /dev/shm/link/job.pkl ] && break; sleep 0.1; done; "
                                "PYTHONPATH=%s taskset -c 1 nice -n 19 python3 measure.py %s 2>&1; rm -f /dev/shm/link/job.pkl /dev/shm/link/train*.bin" % (TESTS, self.BOARD_AES if self.aes else "/home/xilinx/jupyter_notebooks", ",".join(map(str, slots))))
        line = next((x for x in out.splitlines() if x.startswith("MEASURED {")), None)
        if line is None:
            # core 1 only: on core 0 it can take the time that the connection to the USRP needs
            print("no measurement: " + out.strip()[-600:], flush=True); return None
        return json.loads(line[9:])

    def on_air_bytes(self, slot=0, n=12000):
        return self.rx.retry("get", path="%s/over_the_air_%d.bin" % (OUT, slot), max=n)[1] if self.aes else b""
