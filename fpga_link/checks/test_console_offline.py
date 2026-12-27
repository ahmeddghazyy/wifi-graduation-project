#!/usr/bin/env python3
"""link_console.py (board) + run_fast.Fast (laptop) over a pseudo terminal instead of the UART. A few seconds."""
import os, pty, select, signal, subprocess, sys, threading, time, tty
sys.dont_write_bytecode = True
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, H + "/../tools")
import run_fast
signal.alarm(25)
m, s = pty.openpty(); tty.setraw(s)
p = subprocess.Popen(["python3", H + "/../board/tests/link_console.py"], stdin=s, stdout=s, start_new_session=True)
class Ser:
    timeout = 3
    def write(self, b): threading.Thread(target=self._w, args=(b,)).start()
    def _w(self, b):
        while b: b = b[os.write(m, b[:1000]):]
    def read(self, n):
        o = b""
        while len(o) < n and select.select([m], [], [], self.timeout)[0]: o += os.read(m, min(n - len(o), 65536))
        return o
    def read_until(self, t):
        o = b""
        while not o.endswith(t) and select.select([m], [], [], self.timeout)[0]: o += os.read(m, 1)
        return o
    def reset_input_buffer(self): pass
f = run_fast.Fast.__new__(run_fast.Fast); f.ser, f.role = Ser(), "test"
assert f.ser.read_until(b"@@CONSOLE@@").endswith(b"@@CONSOLE@@"); print("console started")
f.ser.write(b"921600\n"); time.sleep(0.4); f.ser.write(b"PING\n"); assert f.ser.read_until(b"PONG\n") == b"PONG\n"; print("baud handshake")
D = "/dev/shm/_console_test"; d = os.urandom(200000)
f.call("put", d, path=D + "/x.bin"); print("put")
assert f.call("get", path=D + "/x.bin")[1] == d; print("get: identical")
assert f.sh("echo hi; exit 3") == (3, "hi\n"); print("shell")
log = run_fast.Log(f, D + "/log"); f.sh("(sleep 0.3; echo 'a READY b' > %s/log) > /dev/null 2>&1 &" % D)
t = time.time(); assert "a READY b" in log.lines(3); print("log line seen after %.2f s" % (time.time() - t))
try: f.call("get", path="/nope"); raise SystemExit("no error?")
except IOError as e: print("error reported:", e)
f.call("quit"); print("console exit code", p.wait(5)); subprocess.run(["rm", "-r", D]); print("RESULT: PASS")
