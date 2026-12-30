"""Laptop side: talk to the two ZC702 boards over UART (uses wifi_examples/grc_secure/uart_link.py, unchanged).

    from boards import find_boards        ->  {"tx": Board, "rx": Board}   (by the USRP each board can reach)
    b.sh("command")                       ->  (exit code, output text)
    b.push([local files], "/board/dir"), b.pull(["/board/file"], "local dir")
    b.start("command", "/dev/shm/x.log")  ->  runs in the background on the board;  b.running("pattern")
"""
import contextlib, glob, io, os, re, sys, time

sys.path.insert(0, "/home/ahmed/Graduation Project 2/wifi_examples/grc_secure")
import uart_link

USRP = {"tx": "192.168.10.101", "rx": "192.168.10.100"}
TESTS, FPGA = "/opt/jammy/root/adaptive", "/home/xilinx/jupyter_notebooks"


class Board:
    def __init__(self, port):
        self.port = port
        self.login()
        self.b = uart_link.Board(port, 115200, "xilinx", "xilinx").ensure_shell()
        self.role = self.addr = None
        if self.sh("test $(id -u) = 0")[0]:                    # the scripts need root (FPGA, chroot)
            self.b.ser.write(b"sudo -s\r\n"); time.sleep(1.0)
            if "assword" in self.b.ser.read(4096).decode("utf8", "replace"):
                self.b.ser.write(b"xilinx\r\n"); time.sleep(1.5)
            self.b.ensure_shell()
            if self.sh("test $(id -u) = 0")[0]:
                raise RuntimeError("%s: could not become root on the board" % port)

    def login(self):
        """Log in when the console shows 'login:' (after a reboot). uart_link's own login misses 'Password: '."""
        import serial
        s = serial.Serial(self.port, 115200, timeout=0.3)
        try:
            s.write(b"\r\n"); time.sleep(0.4)
            if not s.read(8192):                                 # link_console.py still at high speed (laptop program was killed)?
                s.baudrate = 921600; s.write(b'\n{"op": "quit", "n": 0}\n'); s.flush(); time.sleep(0.6)
                s.baudrate = 115200; s.reset_input_buffer()
            for _ in range(3):
                s.write(b"\r\n"); time.sleep(0.8)
                if not s.read(8192).decode("utf8", "replace").rstrip().endswith("login:"):
                    return
                s.write(b"xilinx\r\n"); time.sleep(1.0); s.read(8192)
                s.write(b"xilinx\r\n"); time.sleep(2.5); s.read(8192)
        finally:
            s.close()

    def sh(self, cmd, timeout=60):
        text = self.b.command_marker("%s; printf '@@%%s@@%%s\\n' RC $?" % cmd, r"@@RC@@\d+", timeout)
        rc = int(re.findall(r"@@RC@@(\d+)", text)[-1])
        text = re.sub(r"@@RC@@\d+", "", text).replace(uart_link.PROMPT, "")
        return rc, uart_link.ANSI.sub("", text).strip()

    def usrp_net(self):
        """After a reboot eth0 has only PYNQ's 192.168.2.99: add the address for the USRP (as link.py and usrp_net.sh do)."""
        if self.sh("ip -4 -o addr show eth0 | grep -q ' 192.168.10.1/'")[0]:
            self.sh("ip addr replace 192.168.10.1/24 brd + dev eth0; sleep 1")

    def quiet(self, fn, *a):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            ok = fn(*a)
        if not ok:
            raise RuntimeError("%s: %s" % (self.port, buf.getvalue().strip()))

    def push(self, files, dest):
        for f in files:
            self.quiet(self.b.push_one, f, dest, False)

    def pull(self, files, out_dir):
        for f in files:
            self.quiet(self.b.pull_one, f, out_dir)

    def start(self, cmd, log):
        return self.sh("nohup sh -c %s > %s 2>&1 < /dev/null & echo started" % (shq(cmd), log))

    def running(self, pattern):
        return self.sh("pgrep -f %s > /dev/null" % shq(pattern))[0] == 0

    def tail(self, log, skip):
        """New text of a log file from byte `skip` on -> (text, new skip)."""
        rc, out = self.sh("tail -c +%d %s 2>/dev/null | head -c 20000; echo; echo @@SIZE@@$(stat -c %%s %s 2>/dev/null)" % (skip + 1, log, log))
        m = re.search(r"@@SIZE@@(\d*)", out)
        text = out[:m.start()].rstrip("\n") if m else out
        return text, skip + len(text.encode()) if text else skip


def shq(s):
    return "'" + s.replace("'", "'\\''") + "'"


def find_boards(ports=None):
    """Open every /dev/ttyUSB*, and name each board by the USRP it reaches."""
    out = {}
    for port in ports or sorted(glob.glob("/dev/ttyUSB*")):
        b = Board(port)
        b.usrp_net()
        for role, addr in USRP.items():
            if b.sh("ping -c1 -W1 %s > /dev/null" % addr, 20)[0] == 0:
                b.role, b.addr = role, addr
                out[role] = b
    missing = [r for r in USRP if r not in out]
    if missing:
        raise RuntimeError("no board reaches the %s USRP (%s): USRP on? cable?" % (missing[0], USRP[missing[0]]))
    return out
