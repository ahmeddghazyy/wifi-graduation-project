#!/usr/bin/env python3
"""Puts the standalone version on both boards. The laptop is needed only for this, not for sending.
  check                  only looks: buttons, LED, space on the SD card, what is there already. Changes nothing
  install [folder]       copies the program to both boards and the files of the folder to the TX board's SD card
  start | stop           runs / ends the program on both boards now (until the next power off)
  autostart on | off     the program starts by itself when a board is switched on, or no longer
  status                 the last notes of both boards and the last received transmission"""
import glob, hashlib, os, re, sys, threading
sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, "/home/ahmed/link_adaptive/tools")
import adaptive as L                                             # the fast console over the USB cable; only used, never changed
from boards import USRP, shq
PICTURES = "/home/ahmed/Graduation Project 2/fpga_link/retina_images"
DEST, SD_IN, SD_OUT, NOTES, UNIT = "/opt/jammy/root/standalone", "/home/xilinx/link_pictures", "/home/xilinx/link_received", "/home/xilinx/link_notes.txt", "/etc/systemd/system/link-standalone.service"
RUNS, SERVICE = "pgrep -f '[s]tandalone.py (auto|tx|rx)' > /dev/null", "systemctl %s link-standalone"
LOOK = r"""for a in 101 100; do ping -c1 -W1 192.168.10.$a > /dev/null 2>&1 && echo USRP $a; done
python3 - <<'END'
import glob, os, sys
sys.path.insert(0, %r)
keys = []
for d in glob.glob("/sys/class/input/event*"):
    keys.append("%%s: %%s, keys %%s" %% (os.path.basename(d), open(d + "/device/name").read().strip(), open(d + "/device/capabilities/key").read().strip()))
print("input devices: " + ("; ".join(keys) or "none"))
print("GPIO: " + ("; ".join("%%s %%s from %%s" %% (os.path.basename(c), open(c + "/label").read().strip(), open(c + "/base").read().strip()) for c in glob.glob("/sys/class/gpio/gpiochip*")) or "none"))
print("LEDs: " + (", ".join(map(os.path.basename, glob.glob("/sys/class/leds/*"))) or "none"))
s = os.statvfs("/home/xilinx"); print("SD card: %%d MB free" %% (s.f_bavail * s.f_frsize >> 20))
print("bitstream with AES: " + ("there" if glob.glob("/home/xilinx/wifi_aes/*.bit") else "MISSING")); print("systemd: " + ("yes" if os.path.isdir("/run/systemd/system") else "NO"))
END
echo program: $([ -e %s/standalone.py ] && echo installed || echo not installed), $(%s && echo running || echo not running), autostart $([ -e /etc/systemd/system/multi-user.target.wants/link-standalone.service ] && echo on || echo off)
""" % (DEST, DEST, RUNS)
END = "if [ -e %s ]; then %s; fi; pkill -f '[s]tandalone.py (auto|tx|rx)'; for i in $(seq 60); do %s || break; sleep .2; done; ! %s" % (UNIT, SERVICE % "stop", RUNS, RUNS)


def files():
    out = {DEST + "/" + os.path.basename(f): f for f in glob.glob(ROOT + "/board/tests/*") if os.path.isfile(f)}
    return out


class Boards:
    def __init__(self):
        for sock, folder in ((L.OLD_SOCK, "Graduation Project 2/fpga_link"), (L.demo.SOCK, "link_adaptive")):
            mine, L.demo.SOCK = L.demo.SOCK, sock; r = L.demo.ask(dict(op="status"), 5); L.demo.SOCK = mine
            if r: sys.exit('The program of "/home/ahmed/%s" is using the boards. Nothing was changed. End it first:\n  "/home/ahmed/%s/stop.sh"' % (folder, folder))
        self.b, self.all, err = {}, [], []
        def work(port):
            try:
                x = L.quick_console.Quick(port); self.all.append(x)
                out = x.sh("ip -4 -o addr show eth0 | grep -q ' 192.168.10.1/' || { ip addr replace 192.168.10.1/24 brd + dev eth0; sleep 1; }; for a in %s; do ping -c1 -W1 $a > /dev/null 2>&1 && echo USRP $a; done; true" % " ".join(USRP.values()))[1]
                role = [r for r, a in USRP.items() if "USRP %s\n" % a in out + "\n"]
                if len(role) == 1: x.role = role[0]; self.b[x.role] = x
            except Exception as e: err.append(e)
        ts = [threading.Thread(target=work, args=(p,)) for p in L.quick_console.ports()]; [t.start() for t in ts]; [t.join() for t in ts]
        if err or set(self.b) != {"tx", "rx"}:
            self.close(); sys.exit("PROBLEM: %s" % (err[0] if err else "only %s found: are both boards and both USRPs on, and both USB cables connected?" % (sorted(self.b) or "nothing")))
    def close(self):
        for x in self.all:
            try: x.call("quit"); x.ser.close()
            except Exception: pass
    def each(self, cmd, timeout=30, must=True):
        out = {}
        for r in ("tx", "rx"):
            rc, text = self.b[r].sh(cmd, timeout)
            if rc and must: raise RuntimeError("%s board: %s" % (r.upper(), text.strip()[-600:] or "failed"))
            out[r] = text.strip()
        return out


def show(out):
    for r in out: print("%s board\n  %s" % (r.upper(), out[r].replace("\n", "\n  ")), flush=True)


def install(b, folder):
    pictures = [os.path.join(folder, n) for n in sorted(os.listdir(folder)) if os.path.isfile(os.path.join(folder, n)) and not n.startswith(".") and n != "SOURCES.md"]
    if not pictures: sys.exit("no files in " + folder)
    b.each(END, 40)
    b.each("mkdir -p %s %s %s; [ -e /home/xilinx/wifi_aes ]" % (DEST, SD_IN, SD_OUT))
    for r in ("tx", "rx"):
        x, todo = b.b[r], files()
        if r == "tx": todo.update({SD_IN + "/" + os.path.basename(p): p for p in pictures})
        have = x.sh("md5sum %s 2>/dev/null; true" % " ".join(map(shq, todo)))[1]; n = 0
        for dest, f in todo.items():
            data = open(f, "rb").read()
            if hashlib.md5(data).hexdigest() + "  " + dest not in have: x.put_big(dest, data); n += 1
        bad = [d for d, f in todo.items() if hashlib.md5(open(f, "rb").read()).hexdigest() + "  " + d not in x.sh("md5sum %s; sync" % " ".join(map(shq, todo)))[1]]
        if bad: raise RuntimeError("%s board: not copied correctly: %s" % (r.upper(), bad))
        print("%s board: %d files right, %d of them new" % (r.upper(), len(todo), n), flush=True)
    extra = set(b.b["tx"].sh("ls -1 " + SD_IN)[1].splitlines()) - {os.path.basename(p) for p in pictures}
    if extra: print("also in the folder on the TX board, will be sent too: " + ", ".join(sorted(extra)))


def main():
    cmd, rest = (sys.argv[1:2] or [""])[0], sys.argv[2:]
    if cmd not in ("check", "install", "start", "stop", "autostart", "status") or cmd == "autostart" and rest not in (["on"], ["off"]): sys.exit(__doc__)
    folder = rest[0] if cmd == "install" and rest else PICTURES
    if cmd == "install" and not os.path.isdir(folder): sys.exit("no such folder: " + folder)
    b = Boards()
    try:
        if cmd == "check": show(b.each(LOOK, 40))
        elif cmd == "install": install(b, folder)
        elif cmd == "stop": b.each(END, 40); print("ended on both boards")
        elif cmd == "start":                                      # begins when this console is closed: before that the board counts as used by a laptop. "auto" in quotes: RUNS must not find this very command
            b.each("[ -e %s/standalone.py ] || { echo 'not installed yet'; exit 1; }; %s && exit 0; if [ -e %s ]; then (sleep 2; %s) > /dev/null 2>&1 < /dev/null & else cd %s; (sleep 2; exec setsid nohup python3 -u standalone.py \"auto\") > /dev/null 2>&1 < /dev/null & fi" % (DEST, RUNS, UNIT, SERVICE % "start", DEST))
            print("started on both boards. The LED of the RX board stays on and the LED of the TX board flashes once every 3 s when they are ready.")
        elif cmd == "autostart" and rest == ["on"]:
            b.each("[ -e %s/standalone.py ] || { echo 'not installed yet'; exit 1; }" % DEST)
            for x in b.b.values(): x.put_big(UNIT, open(ROOT + "/board/link-standalone.service", "rb").read())
            b.each("systemctl daemon-reload && systemctl enable link-standalone 2>&1 && sync"); print("both boards start the program by themselves from the next power on")
        elif cmd == "autostart":
            b.each("[ -e %s ] || exit 0; systemctl disable link-standalone 2>&1; rm -f %s; systemctl daemon-reload; sync" % (UNIT, UNIT)); print("autostart is off again; a program that runs now goes on until power off or stop")
        else:
            show(b.each("%s && echo running || echo not running; tail -n 12 %s 2>/dev/null; true" % (RUNS, NOTES)))
            print(b.b["rx"].sh("cd %s 2>/dev/null && d=$(ls -1d [0-9][0-9][0-9][0-9] 2>/dev/null | tail -n 1) && [ -n \"$d\" ] && echo \"last received: %s/$d\" && cat $d/info.txt" % (SD_OUT, SD_OUT))[1])
    finally: b.close()


if __name__ == "__main__":
    main()
