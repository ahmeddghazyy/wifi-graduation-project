#!/usr/bin/env python3
"""Laptop, fast link: programs on the two boards stay running, so every image after the first start takes a few seconds.

    ./run_fast.sh [image] [--aes] [options for link_fast.py on both boards: --mcs 7 --rx-gain 0.8 ...]
Then: Enter = send the image again, a path = send that file, q = leave (the board programs are stopped).
"""
import hashlib, json, os, subprocess, sys, threading, time
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, HERE)
import run_link
from boards import find_boards, TESTS, shq

run_link.SYNC += [("board/tests/%s" % f, TESTS) for f in ("fec.py", "link_fast.py", "link_fast_radio.py", "link_console.py")]
IN, OUT = "/dev/shm/adaptive_in", "/dev/shm/adaptive_out"
T0 = time.time()


def say(*a):
    print("[%6.1f s]" % (time.time() - T0), *a, flush=True)


class Fast:
    """The board's console switched to a high baud rate (link_console.py)."""
    program = "link_fast.py"

    def __init__(self, board):
        self.board, self.ser, self.role = board, board.b.ser, board.role
        for baud in (921600, 460800, 115200):
            if self.open(baud):
                self.baud = baud
                return
        raise RuntimeError("%s board: link_console.py does not answer" % board.role)

    def open(self, baud):
        s = self.ser
        s.baudrate, s.timeout = 115200, 3
        self.board.b.resync()
        s.write(("cd %s && python3 link_console.py\n" % TESTS).encode())
        if b"@@CONSOLE@@" not in s.read_until(b"@@CONSOLE@@"):
            return False
        s.write(b"%d\n" % baud); s.flush(); time.sleep(0.25)
        s.baudrate = baud; s.reset_input_buffer(); time.sleep(0.05)
        s.write(b"PING\n")
        if s.read_until(b"PONG\n").endswith(b"PONG\n"):
            return True
        time.sleep(3.2); s.baudrate = 115200                      # the board gives up after 3 s
        return False

    def call(self, op, data=b"", timeout=20, **kw):
        s = self.ser
        s.timeout = timeout
        s.write(json.dumps(dict(op=op, n=len(data), md5=hashlib.md5(data).hexdigest(), **kw)).encode() + b"\n" + data)
        s.read_until(b"\x02")
        line = s.read_until(b"\n")
        if not line.endswith(b"\n"):
            raise RuntimeError("%s board: no answer to '%s'" % (self.role, op))
        r = json.loads(line.decode()); body = s.read(r["n"])
        if hashlib.md5(body).hexdigest() != r["md5"]:
            raise IOError("%s board: damaged answer to '%s'" % (self.role, op))
        if not r["ok"]:
            raise IOError("%s board: %s failed: %s" % (self.role, op, r.get("error", "checksum")))
        return r, body

    def retry(self, op, data=b"", **kw):
        for k in range(3):
            try:
                return self.call(op, data, **kw)
            except IOError:
                if k == 2:
                    raise
                time.sleep(0.2); self.ser.reset_input_buffer()

    def alive(self):
        """Is the board program running? ([] keeps pgrep from finding the shell that runs this very command.)"""
        return self.sh("pgrep -f '[p]ython3 -u %s %s' > /dev/null" % (self.program, self.role))[0] == 0

    def put_big(self, path, data, part=65536):
        """A large file in checked pieces: a damaged piece is sent again alone."""
        if len(data) <= part:
            return self.retry("put", data, path=path)
        tmp, n, t = "/dev/shm/_put", -(-len(data) // part), time.time()
        self.sh("rm -rf %s; mkdir -p %s %s" % (tmp, tmp, shq(os.path.dirname(path))))
        for i in range(n):
            self.retry("put", data[i * part:(i + 1) * part], path="%s/%05d" % (tmp, i))
            if n > 8 and (i % 8 == 7 or i == n - 1):
                print("\r   %s| %s: %3d %%  %.0f kB/s " % (self.role.upper(), os.path.basename(path), 100 * (i + 1) // n, min(len(data), (i + 1) * part) / 1e3 / (time.time() - t)), end="" if i < n - 1 else "\n", flush=True)
        rc, out = self.sh("cat %s/* > %s && rm -rf %s && md5sum < %s" % (tmp, shq(path), tmp, shq(path)))
        if rc or hashlib.md5(data).hexdigest() not in out:
            raise IOError("%s board: %s was not copied correctly" % (self.role, path))

    def sh(self, cmd, timeout=30):
        r, out = self.retry("sh", cmd=cmd, timeout=timeout)
        return r["rc"], out.decode("utf8", "replace")


class Log:
    def __init__(self, fast, path):
        self.f, self.path, self.at, self.rest = fast, path, 0, ""

    def lines(self, timeout=0.5):
        _, b = self.f.retry("wait", path=self.path, at=self.at, secs=timeout)
        self.at += len(b)
        text = self.rest + b.decode("utf8", "replace")
        out = text.split("\n"); self.rest = out.pop()
        for x in out:
            if x.strip() and "INFO] [U" not in x:
                print("   %s| %s" % (self.f.role.upper(), x.rstrip()), flush=True)
        return out

    def until(self, words, timeout):
        end = time.time() + timeout
        while time.time() < end:
            for x in self.lines():
                if any(w in x for w in words):
                    return x
            if not self.f.alive():
                self.lines(0.1)
                raise RuntimeError("%s stopped on the %s board: see its lines above" % (self.f.program, self.f.role.upper()))
        raise RuntimeError("%s board: nothing within %d s" % (self.f.role.upper(), timeout))


def both(fn, *items):
    """fn on both boards at the same time."""
    out, err = {}, []
    def work(x):
        try:
            out[x.role] = fn(x)
        except Exception as e:
            err.append(e)
    ts = [threading.Thread(target=work, args=(x,)) for x in items]
    [t.start() for t in ts]; [t.join() for t in ts]
    if err:
        raise err[0]
    return out


class System:
    """Both boards ready: programs running, FPGA loaded, USRP open, self tests passed. send() then only does the work."""
    COMBINED = "/home/ahmed/Graduation Project 2/wifi_aes_combined/out/wifi_aes_small/wifi_aes_small"
    AES_DIR = "/home/ahmed/Graduation Project 2/AES_Military_Demo_New/"
    BOARD_AES = "/home/xilinx/wifi_aes"            # own folder: link.py keeps finding only its own sys_stage5.bit

    PROGRAM = "link_fast.py"

    def __init__(self, extra=(), aes=False, say=say):
        t0 = time.time()
        self.aes, self.there = aes, {}
        say("looking for the two boards and their USRPs ...")
        bs = find_boards()
        for r in ("tx", "rx"):
            say("  OK  %s board on %s, its USRP answers on %s" % (r.upper(), bs[r].port, bs[r].addr))
        f = both(self._console, bs["tx"], bs["rx"])
        self.tx, self.rx = f["tx"], f["rx"]
        say("  OK  fast connection: TX %d baud, RX %d baud" % (self.tx.baud, self.rx.baud))
        for x in (self.tx, self.rx):
            speed = x.sh("cat /sys/class/net/eth0/speed")[1].strip()
            if speed != "1000":
                raise RuntimeError("%s board: Ethernet to the USRP runs at %s Mbit/s instead of 1000: check the cable" % (x.role.upper(), speed))
        self.args = " ".join(shq(x) for x in extra)
        if aes:
            say("  copying the WiFi + AES design where it is missing (first time: about a minute) ...")
            both(self._put_aes, self.tx, self.rx)
            self.args += " --aes --fpga-dir " + self.BOARD_AES
        say("  loading the FPGAs and opening the USRPs ...")
        self.logs = {}
        try:
            both(self._start, self.tx, self.rx)
        except Exception:
            self.close()                               # give the consoles back
            raise
        say("  OK  both programs are running" + (", AES self test passed on both boards" if aes else ""))
        self.setup_time = time.time() - t0

    @staticmethod
    def _console(b):
        b.sh("pkill -f 'link_fast.py'; pkill -f 'link.py'; pkill -f link_radio.py; pkill -f link_fast_radio.py; pkill -f link_turbo; sleep 0.5; "
             "rm -rf %s /dev/shm/fast_*.log; mkdir -p %s %s /dev/shm/link" % (OUT, IN, OUT))
        run_link.sync(b)
        return Fast(b)

    def _put_aes(self, x):
        B = ROOT + "/board/fpga/"
        files = {"sys_stage5.bit": self.COMBINED + ".bit", "sys_stage5.hwh": self.COMBINED + ".hwh",
                 "board_test.py": self.AES_DIR + "board_test/board_test.py", "aes_ctr_model.py": self.AES_DIR + "image_test/aes_ctr_model.py"}
        files.update({n: B + n for n in ("pynq_common.py", "pynq_tx.py", "pynq_rx.py", "decode_rx_dma.py")})
        have = x.sh("cd %s 2>/dev/null && md5sum *" % self.BOARD_AES)[1]
        for name, src in files.items():
            data = open(src, "rb").read()
            if hashlib.md5(data).hexdigest() + "  " + name not in have:
                x.put_big(self.BOARD_AES + "/" + name, data)

    def _start(self, x):
        x.program = self.PROGRAM
        x.sh("cd %s && (nohup python3 -u " % TESTS + self.PROGRAM + " %s %s > /dev/shm/fast_%s.log 2>&1 < /dev/null &)" % (x.role, self.args, x.role))
        self.logs[x.role] = Log(x, "/dev/shm/fast_%s.log" % x.role)
        self.logs[x.role].until(["READY"], 60)

    def send(self, image):
        """-> dict with the received bytes and every measured time (seconds)."""
        data = open(image, "rb").read()
        md5 = hashlib.md5(data).hexdigest()
        ext = os.path.splitext(image)[1].lower() or ".bin"
        t = [time.time()]
        if md5 not in self.there:
            self.there[md5] = "%s/%s%s" % (IN, md5[:8], ext)
            self.tx.retry("put", data, path=self.there[md5])
        t.append(time.time())
        for x in self.logs.values():
            x.lines(0)                              # left over from a send that failed: must not count for this one
        self.tx.retry("sh", cmd="echo 'send %s' > /dev/shm/link/cmd" % self.there[md5])
        def follow(x):
            line = self.logs[x.role].until(["TIMES", "FAILED"], 90)
            if "FAILED" in line:
                raise RuntimeError(line.strip())
            return json.loads(line.split("TIMES ")[1])
        r = both(follow, self.tx, self.rx)
        t.append(time.time())
        _, got = self.rx.retry("get", path="%s/received%s" % (OUT, ext))
        t.append(time.time())
        os.makedirs(os.path.join(ROOT, "received"), exist_ok=True)
        path = os.path.join(ROOT, "received", "received_%s%s" % (time.strftime("%Y%m%d_%H%M%S"), ext))
        with open(path, "wb") as f:
            f.write(got)
        return dict(path=path, same=got == data, md5=md5, bytes=len(data), tx=r["tx"], rx=r["rx"],
                    upload=t[1] - t[0], link=t[2] - t[1], download=t[3] - t[2], total=t[3] - t[0])

    def on_air_bytes(self, n=12000):
        """Start of the encrypted data as the receiver got it from the air (for the picture)."""
        return self.rx.retry("get", path=OUT + "/over_the_air.bin", max=n)[1] if self.aes else b""

    def close(self):
        for x in (self.tx, self.rx):
            try:
                # [l]: a plain "link_fast" also matches the shell that runs this line, and pkill would end it
                x.sh("pkill -f '[l]ink_fast'; pkill -f '[l]ink_turbo'; for i in $(seq 40); do pgrep -f '[l]ink_fast|[l]ink_turbo|[t]urbo_radio' > /dev/null || exit 0; "
                     "sleep 0.1; done; pkill -9 -f '[l]ink_fast|[l]ink_turbo|[t]urbo_radio'; true")
                x.call("quit")
                x.ser.baudrate = 115200
            except Exception:
                pass


def show(path):
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def main():
    args = sys.argv[1:]
    image = os.path.abspath(args.pop(0)) if args and not args[0].startswith("-") else "/home/ahmed/Graduation Project 2/input.png"
    if not os.path.isfile(image):
        sys.exit("no such file: " + image)
    aes = "--aes" in args
    s = System([x for x in args if x != "--aes"], aes)
    try:
        while True:
            print(); say("sending", image)
            r = s.send(image)
            say("RESULT: %s   %s" % ("IDENTICAL TO THE ORIGINAL" if r["same"] else "DIFFERENT FROM THE ORIGINAL", r["path"]))
            say("TIME: %.2f s from Enter to the file on the laptop = laptop to TX board %.2f + board to board %.2f + RX board to laptop %.2f"
                % (r["total"], r["upload"], r["link"], r["download"]))
            show(r["path"])
            if not sys.stdin.isatty():
                return
            while True:
                w = input("\nEnter = send again, a file path = send that file, q = leave: ").strip().strip("'\"")
                if w == "q":
                    return
                if not w or os.path.isfile(os.path.expanduser(w)):
                    image = os.path.abspath(os.path.expanduser(w)) if w else image
                    break
                print("no such file:", w)
    finally:
        s.close()


if __name__ == "__main__":
    main()
