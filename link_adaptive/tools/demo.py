#!/usr/bin/env python3
"""Two steps for a demonstration (see prepare.sh, send.sh, stop.sh):
  prepare [files] [--no-aes]  everything that can be done before: boards, FPGAs, USRPs, checks, and for every file:
                              encryption, parity, WiFi packets and IQ samples. Stays ready in the background.
  send [files]                only the transmission: radio, receiving, decryption, check, ACK. No name = all prepared files,
                              together in one transmission. A file that is not prepared yet is prepared first.
  status / stop
The preparation is timed on its own; the time 'send' prints is the transmission only, and it says so."""
import json, os, socket, subprocess, sys, threading, time, traceback
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, HERE)
SOCK = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "fpga_link_demo.sock")
NOTE = ""                                                       # written on the pictures (checks/sim.py: simulation)
RESULTS = os.path.join(ROOT, "results")
LOG = os.path.join(ROOT, "received", "demo_service.log")
DEFAULT = "/home/ahmed/Graduation Project 2/input.png"


def ask(req, timeout=120):
    """Request to the background service -> answer, or None when it is not running."""
    s = socket.socket(socket.AF_UNIX); s.settimeout(timeout)
    try:
        s.connect(SOCK)
    except OSError:
        return None
    with s:
        s.sendall(json.dumps(req).encode() + b"\n")
        return json.loads(s.makefile().readline() or '{"error": "the background program stopped: see received/demo_service.log"}')


def is_video(path):
    return os.path.splitext(path)[1].lower() in (".mp4", ".mkv", ".avi", ".mov", ".webm")


def frames(path, w, n=6):
    """n pictures out of a video, two in a row -> one image"""
    import cv2
    from PIL import Image
    v = cv2.VideoCapture(path); total = int(v.get(cv2.CAP_PROP_FRAME_COUNT)); got = []
    for i in range(n):
        v.set(cv2.CAP_PROP_POS_FRAMES, int((i + .5) * total / n)); ok, f = v.read()
        if not ok:
            raise ValueError("frame %d of %s cannot be read" % (int((i + .5) * total / n), path))
        got.append(fit(Image.fromarray(f[:, :, ::-1]), w // 2 - 3))
    h = got[0].height + 6; out = Image.new("RGB", (w, h * ((n + 1) // 2)), "white")
    for i, g in enumerate(got):
        out.paste(g, (i % 2 * (w // 2 + 3), i // 2 * h))
    return out


def fit(im, w):
    from PIL import Image
    im = im.convert("RGB"); k = w / max(im.size)
    return im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS)


def picture(r, cipher, folder, title=""):
    """Every file before (original), encrypted (its bytes as they were on the air) and after (received) -> folder/comparison.png
    One file: side by side; several: one column per file."""
    from PIL import Image, ImageDraw, ImageFont
    import report
    def font(n, bold=""):
        try:
            return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf" % bold, n)
        except OSError:
            return ImageFont.load_default()
    fs, one = r["files"], len(r["files"]) == 1; W = 420 if one else max(150, min(420, 2300 // len(fs) - 20))
    def load(p):
        return frames(p, W) if is_video(p) else fit(Image.open(p), W)
    kinds = [("BEFORE: original at the transmitter", lambda f: load(f["image"]))]
    if any(cipher.values()):
        kinds.append(("ENCRYPTED: as on the air (first 12 kB of every file as pixels)" if not one else "ENCRYPTED: as on the air", lambda f: report.cipher_picture(cipher[f["slot"]]).resize((W, W), Image.NEAREST)))
    kinds.append(("AFTER: received and decrypted" if any(cipher.values()) else "AFTER: received", lambda f: load(f["path"])))
    top, cols, rows = 40, len(kinds) if one else len(fs), 1 if one else len(kinds)
    width = max(40 + cols * (W + 20) + 20, 1300)
    out = Image.new("RGB", (width, top + rows * (W + 50) + 130), "white"); d = ImageDraw.Draw(out)
    if title:
        d.rectangle((0, 0, width, 34), (190, 0, 0)); d.text((40, 5), title, "white", font(20, "-Bold"))
    for k, (label, make) in enumerate(kinds):
        for c, f in enumerate(fs):
            x, y = 40 + (k if one else c) * (W + 20), top + (0 if one else k) * (W + 50)
            if not c:
                d.text((x, y), label, "black", font(20))
            out.paste(make(f), (x, y + 30))
            if not one:
                d.text((x + 6, y + 33), str(c + 1), "white", font(22, "-Bold"), stroke_width=2, stroke_fill="black")
    y = top + 10 + rows * (W + 50)
    d.text((40, y), "%s   |   %s sent, received and confirmed in %.2f s" % ("IDENTICAL" if r["same"] else "NOT IDENTICAL", what(r), r["tx"]["total"]), "darkgreen" if r["same"] else "red", font(26))
    d.text((40, y + 45), "  |  ".join(steps(r)), "black", font(17))
    path = os.path.join(folder, "comparison.png"); out.save(path); return path


def what(r):
    return "1 file" if len(r["files"]) == 1 else "%d files" % len(r["files"])


def steps(r):
    t, size = r["tx"], sum(f["bytes"] for f in r["files"])
    dec = [f["decrypt"] for f in r["files"] if f["decrypt"]]
    return ["on the air %.0f ms" % (t["air"] * 1e3), "%d bytes" % size, "%d packets, %d lost and repaired" % (t["packets"], sum(f["repaired"] for f in r["files"])),
            "%d round(s)" % t["rounds"]] + (["AES decryption %.1f ms" % (sum(dec) * 1e3)] if dec else []) + ["%.1f Mbit/s" % (size * 8e-6 / t["total"])]


def prepared(it):
    """One line about a prepared file."""
    t = it["times"]
    return "%-32s %7d bytes: encryption %s, packets + parity + IQ %.2f s, copying to the board %.2f s" % (os.path.basename(it["image"])[:32], t["bytes"],
        "%.1f ms" % (t["encrypt"] * 1e3) if t["encrypt"] else "off", t["total"] - (t["encrypt"] or 0), it["upload"])


def serve(args, system=None):
    import run_fast, run_turbo
    names = [x for x in args if not x.startswith("-") and os.path.isfile(x)] or [DEFAULT]
    args = [x for x in args if x not in names]
    state, lock = dict(ready=False, error=None), threading.Lock()
    if os.path.exists(SOCK):
        os.unlink(SOCK)
    srv = socket.socket(socket.AF_UNIX); srv.bind(SOCK); srv.listen(4)
    box = {}
    def load(s, files):
        """-> (slots, seconds spent on files that were not prepared yet)"""
        slots, t, new = [], time.time(), 0
        for f in files:
            before = len(s.items); slots.append(s.load(f))
            if len(s.items) > before:
                new += 1; print("  prepared: " + prepared(s.items[slots[-1]]), flush=True)
        return list(dict.fromkeys(slots)), time.time() - t if new else 0.0
    def start():
        try:
            with lock:
                aes = "--no-aes" not in args
                s = box["s"] = (system or run_turbo.Turbo)([x for x in args if x != "--no-aes"] + ["--measure"], aes)
                slots, _ = load(s, names)
                print("  test transmission of the smallest file ...", flush=True)
                small = min(slots, key=lambda k: len(s.items[k]["data"]))
                for k in range(1):
                    r = s.send([small], fetch=False)
                    if not r["same"]:
                        raise RuntimeError("the test transmission arrived damaged")
                state.update(ready=True, setup=s.setup_time, aes=aes)
                print("  OK  %s in %.2f s, identical\nREADY" % (what(r), r["tx"]["total"]), flush=True)
        except Exception as e:
            traceback.print_exc(); state["error"] = str(e); print("NOT READY: %s" % e, flush=True)
    threading.Thread(target=start, daemon=True).start()
    def alive():                                       # the board console closes after 60 s of silence
        while True:
            time.sleep(15)
            if state["ready"] and lock.acquire(blocking=False):
                try:
                    for x in (box["s"].tx, box["s"].rx):
                        if not x.alive():
                            raise RuntimeError("the program on the %s board stopped" % x.role.upper())
                except Exception as e:
                    state.update(ready=False, error="%s: run prepare.sh again" % e)
                finally:
                    lock.release()
    threading.Thread(target=alive, daemon=True).start()
    while True:
        c, _ = srv.accept()
        with c:
            try:
                q = json.loads(c.makefile().readline())
                if q["op"] == "status":
                    a = dict(state)
                elif q["op"] == "stop":
                    if "s" in box:
                        with lock:
                            box["s"].close()
                    a = dict(ok=True)
                elif not state["ready"]:
                    a = dict(error=state["error"] or "still preparing")
                else:
                    with lock:
                        sy = box["s"]; slots, spent = load(sy, q["images"])
                        if q["op"] == "load":
                            a = dict(files=[prepared(sy.items[x]) for x in slots], spent=spent)
                        else:
                            slots = slots or sorted(sy.items)
                            a = sy.send(slots); a["prepared_now"] = spent
                            stamp = time.strftime("%Y%m%d_%H%M%S"); a["folder"] = os.path.join(RESULTS, stamp)
                        c.sendall(json.dumps(a).encode() + b"\n")          # the result first, the picture after it
                        if q["op"] == "load" or q.get("no_picture"):
                            continue
                        import report
                        folder = a["folder"]; os.makedirs(folder, exist_ok=True); made = []
                        sy.fetch(a)
                        m = sy.measure(slots)
                        cipher = {x: sy.on_air_bytes(x) for x in slots}
                        report.singles(folder, a, cipher)
                        for make in (lambda: picture(a, cipher, folder, NOTE), lambda: report.report(folder, a, m, [sy.items[x]["times"] for x in slots], stamp, NOTE)):
                            try:
                                made.append(make())
                            except Exception as e:                        # not a picture
                                print("not possible for these files: %r" % e, flush=True)
                        print("results: " + folder, flush=True)
                        if q.get("show"):
                            for p in made:
                                run_fast.show(p); time.sleep(0.7)
                            for f in a["files"]:
                                if is_video(f["path"]):
                                    run_fast.show(f["path"])              # play what was received
                    continue
                c.sendall(json.dumps(a).encode() + b"\n")
                if q["op"] == "stop":
                    os.unlink(SOCK); os._exit(0)
            except BrokenPipeError:
                pass
            except Exception as e:
                traceback.print_exc()
                try:
                    if state["ready"] and not all(x.alive() for x in (box["s"].tx, box["s"].rx)):
                        state.update(ready=False, error="a board program stopped (USRP connection?): run ./prepare.sh again")
                        e = state["error"]
                    c.sendall(json.dumps(dict(error=str(e))).encode() + b"\n")
                except OSError:
                    pass


def paths(args):
    """File names -> absolute paths; options stay as they are. Ends the program when a file does not exist."""
    out = []
    for i, x in enumerate(args):
        if os.path.isfile(x):
            out.append(os.path.abspath(x))
        elif x.startswith("-") or (i and args[i - 1].startswith("--") and args[i - 1] != "--no-aes"):
            out.append(x)
        else:
            sys.exit("no such file: " + x)
    return out


def prepare(args):
    args = paths(args); files = [x for x in args if os.path.isfile(x)]
    if (ask(dict(op="status"), 5) or {}).get("ready"):
        r = ask(dict(op="load", images=files)) if files else {}
        if "error" in r:
            print("FAILED:", r["error"]); return 1
        for x in r.get("files", []):
            print("  prepared: " + x)
        print("Everything is prepared. Now: ./send.sh"); return 0
    ask(dict(op="stop"), 30)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    t0 = time.time()
    with open(LOG, "w") as f:
        p = subprocess.Popen([sys.executable, "-u", os.path.abspath(__file__), "serve"] + args, stdin=subprocess.DEVNULL, stdout=f,
                             stderr=subprocess.STDOUT, start_new_session=True)
    with open(LOG) as f:
        while True:
            line = f.readline()
            if not line:
                if p.poll() is not None:
                    print("the background program stopped: see", LOG); return 1
                time.sleep(0.05); continue
            if "TIMES {" not in line and "LOADED {" not in line and "INFO]" not in line:
                print(line, end="", flush=True)
            if line.startswith("READY"):
                print("\nEverything is ready (%.0f s of preparation). Now send with:  ./send.sh" % (time.time() - t0)); return 0
            if line.startswith("NOT READY"):
                ask(dict(op="stop"), 30); return 1


def send(args):
    files = paths(args)
    r = ask(dict(op="send", images=files, show=True))
    if r is None:
        print("nothing is prepared: run ./prepare.sh first"); return 1
    if "error" in r:
        print("FAILED:", r["error"]); return 1
    if r["prepared_now"]:
        print("  (not prepared before: preparing took %.2f s, not part of the time below)" % r["prepared_now"])
    print()
    for f in r["files"]:
        print("  %-9s  %-34s %7d bytes  ->  %s" % ("IDENTICAL" if f["same"] else "DIFFERENT", os.path.basename(f["image"])[:34], f["bytes"], os.path.basename(f["path"])))
    print("\n  TRANSMISSION: %.2f s   (%s: sent, received%s, checked, ACK back at the transmitter)" % (r["tx"]["total"], what(r), ", decrypted" if r["files"][0]["decrypt"] else ""))
    print("     " + "\n     ".join(steps(r)))
    print("  Not included: the preparation, and copying the received files to the laptop over USB, which goes on now.")
    print("  Pictures and measured data open when it is done (about %.0f s):  %s/" % (4 + sum(f["bytes"] for f in r["files"]) / 7e4, r["folder"]))
    return 0 if r["same"] else 1


if __name__ == "__main__":
    cmd, rest = sys.argv[1], sys.argv[2:]
    if cmd == "serve":
        serve(rest)
    elif cmd == "stop":
        print("stopped" if ask(dict(op="stop"), 40) else "nothing was running")
    elif cmd == "status":
        print(ask(dict(op="status"), 5) or "nothing is prepared")
    else:
        sys.exit(dict(prepare=prepare, send=send)[cmd](rest))
