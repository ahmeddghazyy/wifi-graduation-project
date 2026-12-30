#!/usr/bin/env python3
"""The link without a laptop: this program runs on each board and does what the laptop did before.

    python3 standalone.py auto        auto = TX or RX, by the USRP that is connected to this board (.101 = TX, .100 = RX)

TX board: sends the files in PICTURES on its own SD card.          RX board: listens all the time, saves every transmission
  button SW14 (short)  prepare: signal, gain, MCS, encryption         on its SD card in RECEIVED/0001, 0002, ... with the
  button SW13 (short)  send (prepares first when necessary)           names the files have on the TX board, and info.txt
  either one for 3 s   stop, also in the middle of a transmission
LED DS23:  one short flash every 3 s = waits for the prepare button     slow blinking = working, wait     on = ready     fast = data on the air
  three long flashes = finished     groups of short flashes = problem, the number of flashes says which one:
  2 = USRP or radio program     3 = no files in the folder     4 = the other board does not answer     5 = SD card     6 = a laptop uses this board
What happened is written to NOTES on the SD card.

link_adaptive.py does the transmission, unchanged; it gets the same commands as from the laptop. Slot 0 of every transmission is a list
with the names, sizes and MD5 of the files, so nothing had to change in the radio protocol. Files above PART bytes travel in parts.
The systems that are started from a laptop end link_adaptive.py by its command line before they begin, and this program stays away
until the laptop is gone."""
import ctypes
import fcntl
import glob
import hashlib
import json
import os
import queue
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PICTURES, RECEIVED, NOTES = Path("/home/xilinx/link_pictures"), Path("/home/xilinx/link_received"), Path("/home/xilinx/link_notes.txt")
RAM = Path("/dev/shm/standalone")               # the same folder as link.WORK
FPGA_DIR, FREQ = "/home/xilinx/wifi_aes", 2400e6                # both boards the same
USRP = {"tx": "192.168.10.101", "rx": "192.168.10.100"}
PART, TOTAL, SLOTS = 1900000, 60000000, 250     # bytes per part (the AES buffer holds 2 MB), bytes and parts per transmission
FREE = 100 << 20                                # this much stays free on the SD card
RADIO, EMPTY, SILENT, CARD, LAPTOP = 2, 3, 4, 5, 6                # flashes of the LED


class Stopped(Exception):
    """The stop button, during any work."""


class Trouble(Exception):
    def __init__(self, code, text):
        Exception.__init__(self, text)
        self.code = code


def note(text):
    """One line for the screen and for the SD card (there is no clock without a network: seconds since the board was switched on)."""
    line = "%9.1f  %s" % (time.monotonic(), text)
    print(line, flush=True)
    try:
        if NOTES.exists() and NOTES.stat().st_size > 1 << 20:
            os.replace(str(NOTES), str(NOTES) + ".old")
        with open(str(NOTES), "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


# ---------- LED ----------
class Led(threading.Thread):
    SHOW = dict(stopped=((.06, 2.94),), busy=((.5, .5),), ready=((1., 0.),), air=((.06, .06),))

    def __init__(self, path=None):
        threading.Thread.__init__(self, daemon=True)
        self.state, self.code, self.once, self.changed, self.lock = "busy", 0, (), threading.Event(), threading.Lock()
        self.path, self.before = path or self.find(), None
        if self.path:
            m = re.search(r"\[(.+?)\]", self.read("trigger"))
            self.before = m.group(1) if m else None
            self.write("trigger", "none")
        self.start()

    @staticmethod
    def find():
        found = [p for p in sorted(glob.glob("/sys/class/leds/*")) if "mmc" not in p]
        return next((p for p in found if "ds23" in p.lower()), found[0] if found else None)

    def read(self, name):
        try:
            return open(os.path.join(self.path, name)).read()
        except OSError:
            return ""

    def write(self, name, text):
        try:
            with open(os.path.join(self.path, name), "w") as f:
                f.write(text)
        except OSError:
            pass

    def show(self, name, code=0, once=()):
        """once: seconds (on, off) that are shown one time first"""
        with self.lock:
            if (name, code) != (self.state, self.code) or once:
                self.state, self.code, self.once = name, code, once
                self.changed.set()

    def pattern(self):
        return ((.2, .25),) * (self.code - 1) + ((.2, 1.4),) if self.state == "error" else self.SHOW[self.state]

    def run(self):
        while True:
            with self.lock:
                self.changed.clear()
                steps, self.once = tuple(self.once) + tuple(self.pattern()), ()
            for on, off in steps:
                for value, seconds in (("1", on), ("0", off)):
                    if seconds:
                        if self.path:
                            self.write("brightness", value)
                        if self.changed.wait(seconds):
                            break
                if self.changed.is_set():
                    break

    def close(self):
        if self.path:
            self.write("brightness", "0")
            self.write("trigger", self.before or "none")


# ---------- buttons ----------
class Buttons(threading.Thread):
    """Short press on release, long press after LONG seconds while still held. A button that is down from the beginning (the switches
    SW15 are parallel to the buttons) does nothing until it has been up once."""
    LONG, SHORT = 3.0, 0.03
    KEYS, PINS = {108: "prepare", 103: "send"}, {12: "prepare", 14: "send"}      # SW14 = MIO12 = key "down", SW13 = MIO14 = key "up"
    EVENT = struct.Struct("llHHi")

    def __init__(self, start=True):
        threading.Thread.__init__(self, daemon=True)
        self.q, self.since, self.fired = queue.Queue(), {}, set()
        if start:
            self.start()

    def change(self, name, down, t):
        if down:
            self.since.setdefault(name, t)
            return
        t0 = self.since.pop(name, None)
        if name in self.fired:
            self.fired.discard(name)
        elif t0 is not None and t - t0 >= self.SHORT:
            self.q.put(name)

    def tick(self, t):
        for name, t0 in self.since.items():
            if name not in self.fired and t - t0 >= self.LONG:
                self.fired.add(name)
                self.q.put("stop")

    @staticmethod
    def inputs(folder="/sys/class/input"):
        """Event devices that have both keys."""
        out = []
        for d in sorted(glob.glob(folder + "/event*")):
            try:
                words = open(d + "/device/capabilities/key").read().split()
                bits, width = 0, 8 * struct.calcsize("l")
                for i, w in enumerate(reversed(words)):
                    bits |= int(w, 16) << (width * i)
                if all(bits >> k & 1 for k in Buttons.KEYS):
                    out.append("/dev/input/" + os.path.basename(d))
            except (OSError, ValueError, IndexError):
                pass
        return out

    @classmethod
    def pins(cls, folder="/sys/class/gpio"):
        """The same two pins directly, when Linux has no key device for them -> {name: path of its value}"""
        out = {}
        for chip in glob.glob(folder + "/gpiochip*"):
            try:
                if "zynq" not in open(chip + "/label").read():
                    continue
                base = int(open(chip + "/base").read())
                for pin, name in cls.PINS.items():
                    d = "%s/gpio%d" % (folder, base + pin)
                    if not os.path.exists(d):
                        with open(folder + "/export", "w") as f:
                            f.write(str(base + pin))
                    with open(d + "/direction", "w") as f:
                        f.write("in")
                    out[name] = d + "/value"
            except (OSError, ValueError):
                pass
        return out

    def run(self):
        RAM.mkdir(parents=True, exist_ok=True)
        path = str(RAM / "press")                                 # the same three words written by hand: echo send > /dev/shm/standalone/press
        if os.path.exists(path):
            os.unlink(path)
        os.mkfifo(path)
        fifo, files, text = os.open(path, os.O_RDWR | os.O_NONBLOCK), {}, b""
        for p in self.inputs():
            try:
                files[os.open(p, os.O_RDONLY | os.O_NONBLOCK)] = p
            except OSError as e:
                note("button device %s: %r" % (p, e))
        pins = {} if files else self.pins()
        level = {n: open(p).read().strip() == "1" for n, p in pins.items()}
        note("buttons: " + (", ".join(files.values()) or ", ".join(sorted(pins.values())) or "NOT FOUND, only " + path))
        for n, down in level.items():
            if down:
                note("button '%s' is down from the beginning: is switch SW15 off?" % n)
        while True:
            for fd in select.select([fifo] + list(files), [], [], 0.02 if pins else 0.05)[0]:
                try:
                    data = os.read(fd, self.EVENT.size * 64 if fd != fifo else 4096)
                except OSError as e:
                    if fd != fifo:
                        note("button device lost: %r" % e)
                        files.pop(fd)
                    continue
                if fd == fifo:
                    text += data
                    while b"\n" in text:
                        word, text = text.split(b"\n", 1)
                        if word.strip() in (b"prepare", b"send", b"stop"):
                            self.q.put(word.strip().decode())
                    continue
                for at in range(0, len(data) - self.EVENT.size + 1, self.EVENT.size):
                    _, _, kind, code, value = self.EVENT.unpack_from(data, at)
                    if kind == 1 and code in self.KEYS and value in (0, 1):
                        self.change(self.KEYS[code], value == 1, time.monotonic())
            for n, p in pins.items():
                down = open(p).read().strip() == "1"
                if down != level[n]:
                    level[n] = down
                    self.change(n, down, time.monotonic())
            self.tick(time.monotonic())


# ---------- link_adaptive.py ----------
def laptop():
    """A program that a laptop started on this board. Its console (link_console.py) is open as long as the laptop uses the board."""
    for p in glob.glob("/proc/[0-9]*/cmdline"):
        try:
            words = open(p, "rb").read().split(b"\0")
        except OSError:
            continue
        if any(os.path.basename(w) in (b"link_console.py", b"link_turbo_quick.py", b"link_turbo.py", b"link_fast.py", b"link.py", b"arq_fast.py") for w in words[:6]):
            return True
        if b"link_adaptive.py" in words and MARK.encode() not in words:
            return True
    return False


MARK = "link_turbo=may_stop_this"                                 # both laptop systems end programs with this word in their command line


class Worker:
    """link_adaptive.py as a program of its own: stopping it stops the radio, whatever it is doing."""

    def __init__(self, role, addr):
        self.role, self.q, self.last = role, queue.Queue(), []
        def with_parent():
            ctypes.CDLL(None).prctl(1, signal.SIGTERM)            # when this program is gone, the radio must not stay behind
        self.p = subprocess.Popen([sys.executable, "-u", "-X", MARK, "link_adaptive.py", role, "--addr", addr, "--freq", "%.0f" % FREQ, "--mode", "auto", "--aes", "--fpga-dir", FPGA_DIR,
                                   "--measure", "0", "--out-dir", str(RAM / "out")], cwd=str(HERE), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  universal_newlines=True, errors="replace", preexec_fn=with_parent)
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        log, size = open(str(RAM / "radio.log"), "w"), 0
        for line in self.p.stdout:
            size += len(line)
            if size > 4 << 20:                                    # RAM: the receiver may run for days
                log.close()
                os.replace(str(RAM / "radio.log"), str(RAM / "radio.log.old"))
                log, size = open(str(RAM / "radio.log"), "w"), 0
            log.write(line)
            log.flush()
            if line.strip() and "INFO] [U" not in line:
                self.last = self.last[-3:] + [line.strip()]
            self.q.put(line.rstrip("\n"))
        log.close()

    def line(self, timeout):
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return ""

    def alive(self):
        return self.p.poll() is None or not self.q.empty()

    def tell(self, text):
        try:
            fd = os.open(str(RAM / ("cmd_" + self.role)), os.O_WRONLY | os.O_NONBLOCK)
        except OSError:
            raise Trouble(RADIO, "the radio program does not take commands")
        try:
            os.write(fd, text.encode() + b"\n")
        finally:
            os.close(fd)

    def stop(self):
        if self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(6)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()


# ---------- both boards ----------
class Station:
    def __init__(self, role, led, presses, start, busy=laptop):
        """presses: queue of prepare | send | stop;  start: function -> Worker"""
        self.role, self.led, self.presses, self.make, self.busy = role, led, presses, start, busy
        self.w, self.wanted, self.tried, self.ready, self.loaded, self.error = None, True, -1e9, None, 0, None

    def problem(self, e):
        if (e.code, str(e)) != self.error:                        # once, not every 5 s
            note("PROBLEM (%d flashes): %s" % (e.code, e))
        self.error = e.code, str(e)
        self.led.show("error", e.code)

    def open(self):
        """The radio program runs and is ready."""
        if self.w and self.w.alive():
            return
        self.close()
        self.tried = time.monotonic()
        if self.busy():
            raise Trouble(LAPTOP, "a laptop is connected and uses this board")
        self.w, self.ready, self.loaded = self.make(), None, 0
        try:
            self.wait("READY", 120)                               # the very first start compiles the radio program
        except Trouble:
            self.close()
            raise
        note("radio ready")
        self.error = None

    def close(self):
        w, self.w, self.ready = self.w, None, None
        if w:
            w.stop()

    def wait(self, word, timeout, code=RADIO):
        """Next line of the radio program with this word. The stop button works meanwhile, other presses are forgotten."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            while not self.presses.empty():
                if self.presses.get() == "stop":
                    raise Stopped()
            line = self.w.line(0.1)
            if " " + word in line or line.startswith(word):
                return line
            if "FAILED" in line:
                raise Trouble(code, line.strip())
            if not line and not self.w.alive():
                raise Trouble(RADIO, "the radio program ended: " + " | ".join(self.w.last))
        raise Trouble(code, "nothing from the radio program within %d s" % timeout)

    def ask(self, text, word, timeout, code):
        self.w.tell(text)
        line = self.wait(word + " {", timeout, code)
        return json.loads(line[line.index("{"):])

    def guard(self, work):
        try:
            work()
            return True
        except Stopped:
            self.stop()
        except Trouble as e:
            self.problem(e)
        except OSError as e:
            self.problem(Trouble(CARD, repr(e)))
        if self.w and not self.w.alive():
            self.close()
        return False

    def stop(self):
        self.wanted = False
        self.close()
        shutil.rmtree(str(RAM / "in"), ignore_errors=True)
        os.sync()
        self.error = None
        self.led.show("stopped")
        note("stopped")

    def keep_open(self):
        """The radio program runs again by itself: after switching on, after a USRP without power, after a laptop."""
        if self.wanted and not (self.w and self.w.alive()):
            if self.w:
                self.problem(Trouble(LAPTOP, "ended by a laptop") if self.busy() else Trouble(RADIO, "the radio program ended: " + " | ".join(self.w.last)))
                self.close()
            if time.monotonic() - self.tried >= 5:
                if not self.error:
                    self.led.show("busy")
                if self.guard(self.open):
                    self.opened()


# ---------- transmitter ----------
class Sender(Station):
    def opened(self):
        self.led.show("stopped")                                  # radio on, nothing prepared: waits for a button

    def files(self):
        """Files of the folder into RAM, in parts -> [(slot, path, bytes)], the first one is the list."""
        try:
            found = sorted(p for p in PICTURES.iterdir() if p.is_file() and not p.name.startswith(".") and p.stat().st_size)
        except OSError:
            found = []
        if not found:
            raise Trouble(EMPTY, "no files in %s" % PICTURES)
        ram = RAM / "in"
        shutil.rmtree(str(ram), ignore_errors=True)
        ram.mkdir(parents=True)
        out, names, left, slot, total = [], [], [], 1, 0
        for p in found:
            size = p.stat().st_size
            need = -(-size // PART)
            if total + size > TOTAL or slot + need > SLOTS:
                left.append(p.name)
                continue
            data = p.read_bytes()
            parts = []
            for at in range(0, len(data), PART):
                q = ram / ("%d.bin" % slot)
                q.write_bytes(data[at:at + PART])
                out.append((slot, q, min(PART, len(data) - at)))
                parts.append(slot)
                slot += 1
            total += len(data)
            names.append(dict(name=p.name, bytes=len(data), md5=hashlib.md5(data).hexdigest(), slots=parts))
        if left:
            note("left out, more than %d MB in one transmission: %s" % (TOTAL // 1000000, ", ".join(left)))
        if not names:
            raise Trouble(EMPTY, "every file is larger than %d MB" % (TOTAL // 1000000))
        text = json.dumps(dict(files=names, left_out=left)).encode()
        if len(text) > PART:
            raise Trouble(EMPTY, "too many files")
        (ram / "0.list").write_bytes(text)
        return [(0, ram / "0.list", len(text))] + out, names

    def prepare(self):
        self.wanted, self.ready, t = True, None, time.monotonic()
        self.led.show("busy")
        self.open()
        parts, names = self.files()
        if self.loaded > len(parts):                              # fewer files than before: the old ones would still take their place in RAM
            self.close()
            self.open()
        for k in range(3):                                        # the other board may still be starting
            try:
                p = self.ask("probe", "PROBE", 60, SILENT)
                break
            except Trouble as e:
                if k == 2 or e.code != SILENT:
                    raise
        for slot, path, _ in [parts[0]] + sorted(parts[1:], key=lambda x: -x[2]):
            try:
                self.ask("load %d %s" % (slot, path), "LOADED", 120, RADIO)
            except Trouble:                                       # packets in RAM that do not fit are thrown away by the first try
                if not self.w.alive():
                    raise
                self.ask("load %d %s" % (slot, path), "LOADED", 120, RADIO)
        self.loaded, self.ready, self.error = len(parts), (len(parts), names), None
        self.led.show("ready")
        note("prepared %d files, %d bytes in %.1f s: SNR %d dB, level %d dBFS, MCS%d" % (len(names), sum(x["bytes"] for x in names), time.monotonic() - t, p["snr"], p["level"], p["mcs"]))

    def send(self):
        if not (self.ready and self.w and self.w.alive()):
            self.prepare()
        count, names = self.ready
        self.led.show("air")
        r = self.ask("send " + ",".join(map(str, range(count))), "TIMES", 1800, SILENT)
        self.error = None
        self.led.show("ready", once=((.7, .3),) * 3)
        note("SENT %d files, %d bytes in %.2f s, %.2f Mbit/s, %s" % (len(names), r["bytes"], r["total"], r["bytes"] * 8e-6 / r["total"], r["use"]))

    def run(self, once=lambda: False):
        while not once():
            self.keep_open()
            try:
                press = self.presses.get(timeout=0.1 if self.w else 0.5)
            except queue.Empty:
                while self.w and not self.w.q.empty():
                    self.w.line(0)
                continue
            if press == "stop":
                self.stop()
            else:
                self.guard(self.prepare if press == "prepare" else self.send)
                while not self.presses.empty():                   # pressed while it was working
                    if self.presses.get() == "stop":
                        self.stop()


# ---------- receiver ----------
def clean(name):
    """A name from the air must not leave its folder."""
    name = "".join(c if c.isprintable() and c not in "/\\" else "_" for c in str(name)).lstrip(".")
    while len(name.encode("utf8", "replace")) > 200:
        name = name[1:]
    return name or "file"


class Listener(Station):
    QUIET = 20.0                                                  # seconds without a packet: the rest of this transmission does not come any more

    def __init__(self, *a, **k):
        Station.__init__(self, *a, **k)
        self.have, self.heard, self.n = {}, 0.0, 0

    def opened(self):
        self.led.show("ready")

    def take(self, line):
        """COMPLETE <path>: ...   The file gets a name of its own at once, the next transmission uses the same path again."""
        path = Path(line.split("COMPLETE ", 1)[1].rsplit(": ", 1)[0])
        slot = int(re.search(r"_(\d+)\.", path.name).group(1))
        if slot in self.have:                                     # a new transmission, and the last one was not complete
            self.store(False)
        keep = RAM / "keep"
        keep.mkdir(parents=True, exist_ok=True)
        self.n += 1
        new = keep / ("%d_%d" % (self.n, slot))
        os.replace(str(path), str(new))
        self.have[slot] = new

    def store(self, complete):
        """From RAM to the next numbered folder on the SD card. The folder gets its number only when everything is written."""
        have, self.have = self.have, {}
        if not have:
            return
        t, size = time.monotonic(), sum(p.stat().st_size for p in have.values())
        try:
            RECEIVED.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(str(RECEIVED)).free < size + FREE:
                raise Trouble(CARD, "the SD card is full, not saved: %d bytes" % size)
            no = 1 + max([int(p.name[:4]) for p in RECEIVED.iterdir() if re.match(r"\d{4}(\.part)?$", p.name)] or [0])
            folder = RECEIVED / ("%04d.part" % no)
            folder.mkdir()
            text, good = self.write(folder, have)
            good = good and complete
            self.put(folder / "info.txt", ("%s\n\n" % ("COMPLETE, every MD5 is right" if good else "NOT COMPLETE") + "\n".join(text) + "\n").encode())
            os.replace(str(folder), str(RECEIVED / ("%04d" % no)))
            os.sync()
            note("SAVED %s: %d files, %d bytes in %.1f s, %s" % (RECEIVED / ("%04d" % no), len(text), size, time.monotonic() - t, "all right" if good else "NOT COMPLETE"))
            self.error = None
            self.led.show("ready", once=((.7, .3),) * 3 if good else ())
        finally:
            for p in have.values():
                if p.exists():
                    p.unlink()

    @staticmethod
    def put(path, data):
        with open(str(path), "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())

    def write(self, folder, have):
        """-> (one line per file, everything there and right)"""
        try:
            files = json.loads(have[0].read_bytes().decode("utf8"))["files"]
            files = [(clean(f["name"]), str(f["md5"]), [int(s) for s in f["slots"]]) for f in files]
        except (KeyError, ValueError, TypeError):
            files = None
        out, good, used = [], files is not None, {"info.txt"}
        if files is None:                                         # without the list: numbers instead of names
            files = [("file_%03d.bin" % s, None, [s]) for s in sorted(have) if s]
        for name, md5, slots in files:
            if any(s not in have for s in slots):
                out.append("MISSING      %s" % name)
                good = False
                continue
            data = b"".join(have[s].read_bytes() for s in slots)
            while name in used:
                name = "_" + name
            used.add(name)
            self.put(folder / name, data)
            real = hashlib.md5(data).hexdigest()
            good = good and real == md5
            out.append("%-12s %s  %9d bytes  %s" % ("OK" if real == md5 else "WRONG MD5" if md5 else "NO NAME", real, len(data), name))
        return out, good

    def step(self):
        line = self.w.line(0.2)
        now = time.monotonic()
        if "COMPLETE /" in line:
            self.take(line)
            self.heard = now
        elif "TIMES {" in line:
            self.led.show("busy")
            self.store(True)
        elif "Block ACK: file" in line:
            self.led.show("air")
            self.heard = now
        elif not line and now - self.heard > 2 and self.led.state == "air":
            self.led.show(*(("error", self.error[0]) if self.error else ("ready",)))      # not saved: stays visible until a transmission is saved
        if self.have and now - self.heard > self.QUIET:
            self.store(False)

    def run(self, once=lambda: False):
        while not once():
            self.keep_open()
            while not self.presses.empty():                       # the same buttons work here, too
                if self.presses.get() == "stop":
                    self.stop()
                else:
                    self.wanted, self.tried = True, -1e9
            if self.w and self.w.alive():
                self.guard(self.step)
            else:
                if self.have:
                    self.guard(lambda: self.store(False))
                time.sleep(0.2)


# ---------- start ----------
def which_board(led):
    """The USRP that answers says whether this is the TX or the RX board."""
    said = False
    while True:
        if subprocess.run("ip -4 -o addr show eth0 | grep -q ' 192.168.10.1/'", shell=True).returncode:
            subprocess.run("ip addr replace 192.168.10.1/24 brd + dev eth0", shell=True)
            time.sleep(0.5)
        for role, addr in USRP.items():
            if not subprocess.run(["ping", "-c1", "-W1", addr], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
                return role
        if not said:
            note("PROBLEM (%d flashes): no USRP answers yet: power? cable?" % RADIO)
            said = True
        led.show("error", RADIO)
        time.sleep(1)


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ("auto", "tx", "rx"):
        sys.exit(__doc__)
    RAM.mkdir(parents=True, exist_ok=True)
    lock = open(str(RAM / "lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("standalone.py is already running")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    led, station = Led(), None
    note("---- started, LED: %s" % (led.path or "NOT FOUND"))
    buttons = Buttons()
    try:
        role = sys.argv[1] if sys.argv[1] != "auto" else which_board(led)
        note("this is the %s board" % role.upper())
        led.show("busy")
        for p in (PICTURES,) if role == "tx" else (RECEIVED,):
            p.mkdir(parents=True, exist_ok=True)
        station = (Sender if role == "tx" else Listener)(role, led, buttons.q, lambda: Worker(role, USRP[role]))
        station.run()
    finally:
        if station:
            station.close()
        led.close()
        note("ended")


if __name__ == "__main__":
    main()
