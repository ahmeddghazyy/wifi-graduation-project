"""Board end of the fast laptop connection (python 3.6, root): files and commands over the serial console at a high baud rate.
Started by tools/run_fast.py from the shell; on 'quit' or after 60 s of silence the console goes back to 115200.
Request: one JSON line {"op":..., "n": bytes that follow}; answer: one JSON line {"ok":..., "n": bytes that follow} + data."""
import hashlib
import json
import os
import select
import subprocess
import sys
import termios
import time
import tty

RATES = {b: getattr(termios, "B%d" % b) for b in (115200, 230400, 460800, 921600)}
FD = 0


def set_baud(b):
    t = termios.tcgetattr(FD)
    t[4] = t[5] = RATES[b]
    termios.tcsetattr(FD, termios.TCSADRAIN, t)


BUF = b""


def read(n=None, timeout=60.0):
    """n bytes, or one line when n is None. Raises EOFError after `timeout` s of silence."""
    global BUF
    while True:
        if n is None and b"\n" in BUF:
            line, BUF = BUF.split(b"\n", 1)
            return line
        if n is not None and len(BUF) >= n:
            out, BUF = BUF[:n], BUF[n:]
            return out
        if not select.select([FD], [], [], timeout)[0]:
            raise EOFError
        BUF += os.read(FD, 65536)


def write(data):
    while data:
        data = data[os.write(1, data[:4096]):]


def answer(data=b"", **kw):
    kw["n"], kw["md5"] = len(data), hashlib.md5(data).hexdigest()
    write(b"\x02" + json.dumps(kw).encode() + b"\n" + data)


def handle(q):
    op = q["op"]
    if op == "put":
        data = read(q["n"], 10)
        ok = hashlib.md5(data).hexdigest() == q["md5"]
        if ok:
            os.makedirs(os.path.dirname(q["path"]), exist_ok=True)
            with open(q["path"], "wb") as f:
                f.write(data)
        return dict(ok=ok), b""
    if op == "get":                                             # from offset `at`, at most `max` bytes
        with open(q["path"], "rb") as f:
            f.seek(q.get("at", 0))
            return dict(ok=True), f.read(q.get("max", 1 << 26))
    if op == "sh":
        p = subprocess.run(q["cmd"], shell=True, preexec_fn=lambda: os.sched_setaffinity(0, {0, 1}), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return dict(ok=True, rc=p.returncode), p.stdout
    if op == "wait":                                            # new text of a log, as soon as there is some
        end = time.time() + q["secs"]
        while time.time() < end and not (os.path.exists(q["path"]) and os.path.getsize(q["path"]) > q["at"]):
            time.sleep(0.01)
        return handle(dict(op="get", path=q["path"], at=q["at"])) if os.path.exists(q["path"]) else (dict(ok=True), b"")
    raise ValueError("unknown op " + op)


def main():
    old = termios.tcgetattr(FD)
    os.sched_setaffinity(0, {0})                                 # keep core 1 free for the decoder
    subprocess.run(["dmesg", "-n", "1"])                         # no kernel messages in between
    tty.setraw(FD)
    try:
        write(b"@@CONSOLE@@")
        baud = int(read(timeout=10))
        time.sleep(0.1)
        set_baud(baud)
        if read(timeout=3) != b"PING":
            return
        write(b"PONG\n")
        while True:
            line = read()
            if not line.strip():
                continue
            q = json.loads(line.decode())
            if q["op"] == "quit":
                answer(ok=True)
                time.sleep(0.2)
                return
            try:
                kw, data = handle(q)
            except Exception as e:                           # a bad request must not end the session
                kw, data = dict(ok=False, error=repr(e)), b""
            answer(data, **kw)
    except (EOFError, ValueError):
        pass
    finally:
        termios.tcsetattr(FD, termios.TCSAFLUSH, old)
        sys.stdout.flush()


if __name__ == "__main__":
    main()
