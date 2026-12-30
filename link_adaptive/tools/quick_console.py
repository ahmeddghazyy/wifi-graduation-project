"""Open the fast console of a board in about two seconds: every step goes on as soon as the board answers, no fixed waiting times.
When the board does not answer as expected (just switched on, other program on the console) the slow and patient way of boards.py is used."""
import glob, hashlib, os, re, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boards, run_fast
from boards import TESTS, USRP, shq

USER = PASSWORD = "xilinx"
CONSOLE = os.path.join(run_fast.ROOT, "board/tests/link_console.py")


class NotReady(Exception): pass


def expect(ser, words, timeout):
    """Read until one of the regular expressions matches the end of the text -> (its number, text)."""
    end, text = time.time() + timeout, b""
    while time.time() < end:
        text += ser.read(max(1, ser.in_waiting))
        for i, w in enumerate(words):
            if re.search(w, text):
                return i, text
    raise NotReady("no answer (%r)" % text[-80:])


PIECE = 131072
SLOW = threading.Lock()


class Quick(run_fast.Fast):
    def __init__(self, port):
        self.role, self.board, self.baud = port, None, 921600
        self.lock, self.last, self.live = threading.RLock(), time.time(), True
        try:
            self.quick(port)
        except (NotReady, OSError) as e:
            run_fast.say("  %s: %s, trying the slow way ..." % (port, e))
            if getattr(self, "ser", None): self.ser.close()
            with SLOW:                                            # one board at a time: boards.py silences the whole program while it copies
                b = boards.Board(port); b.role = port
                b.sh("mkdir -p " + TESTS)                         # first time on this board
                if hashlib.md5(open(CONSOLE, "rb").read()).hexdigest() not in b.sh("md5sum %s/link_console.py" % TESTS)[1]:
                    b.push([CONSOLE], TESTS)
            run_fast.Fast.__init__(self, b)
        threading.Thread(target=self.stay, daemon=True).start()

    def call(self, op, data=b"", timeout=20, **kw):
        with self.lock:
            self.live = self.live and op != "quit"
            try:
                return run_fast.Fast.call(self, op, data, timeout, **kw)
            finally:
                self.last = time.time()

    def stay(self):
        """The board's console ends after 60 s of silence: copying 2 MB from the other board + the report took longer (27 Dec 2026)."""
        while self.live:
            time.sleep(2)
            if time.time() - self.last > 20 and self.lock.acquire(blocking=False):
                try:
                    if self.live: self.call("sh", cmd="true")
                except Exception:
                    pass                                          # the next real command reports it
                finally:
                    self.lock.release()

    def retry(self, op, data=b"", **kw):
        """A whole file comes in pieces: one wrong byte on the cable costs one piece, not 2 MB again."""
        if op != "get" or "max" in kw:
            return run_fast.Fast.retry(self, op, data, **kw)
        out, at = [], kw.pop("at", 0)
        while True:
            r, b = run_fast.Fast.retry(self, op, data, at=at, max=PIECE, **kw); out.append(b); at += len(b)
            if len(b) < PIECE: return r, b"".join(out)

    def quick(self, port):
        import serial
        s = self.ser = serial.Serial(port, 115200, timeout=0.02)
        PROMPT, LOGIN = rb"[$#>] ?$", rb"login: ?$"
        try:
            s.reset_input_buffer(); s.write(b"\r\n"); k, _ = expect(s, (PROMPT, LOGIN), 0.7)
        except NotReady:                                          # still in the fast console of a program that was killed on the laptop
            s.baudrate = self.baud; s.write(b'\n{"op": "quit", "n": 0}\n'); s.flush(); time.sleep(0.5)
            s.baudrate = 115200; s.reset_input_buffer(); s.write(b"\r\n"); k, _ = expect(s, (PROMPT, LOGIN), 1.0)
        if k == 1:                                                # after a reboot
            s.write(USER.encode() + b"\n"); expect(s, (rb"assword: ?$",), 5)
            s.write(PASSWORD.encode() + b"\n"); expect(s, (PROMPT,), 8)
        # quotes inside the words: the echo of this very line must not look like the answer
        s.write((" sudo -p '@@''PW@@' sh -c 'cd %s; md5sum link_console.py; exec python3 link_console.py'\r\n" % TESTS).encode())
        k, text = expect(s, (rb"@@CONSOLE@@", rb"@@PW@@"), 8)
        if k == 1:
            s.write(PASSWORD.encode() + b"\n"); k, more = expect(s, (rb"@@CONSOLE@@",), 8); text += more
        old = hashlib.md5(open(CONSOLE, "rb").read()).hexdigest().encode() not in text
        s.write(b"%d\n" % self.baud); s.flush(); time.sleep(0.13)      # the board switches 0.1 s after the number
        s.baudrate = self.baud; time.sleep(0.05); s.reset_input_buffer(); s.write(b"PING\n")
        expect(s, (rb"PONG\n",), 2)
        if old:
            self.call("quit"); s.close(); raise NotReady("link_console.py on the board is a different version")


def ports(): return sorted(glob.glob("/dev/ttyUSB*"))


if __name__ == "__main__":                                        # only open, name and close both boards
    t = time.time()
    def one(p):
        x = Quick(p); a = time.time() - t; r = x.sh("id -un; hostname")[1].split(); x.call("quit"); x.ser.close(); print("%s open after %.2f s, console runs as %s, %d baud" % (p, a, r[0], x.baud))
    T = [threading.Thread(target=one, args=(p,)) for p in ports()]; [x.start() for x in T]; [x.join() for x in T]
