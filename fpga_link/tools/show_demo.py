#!/usr/bin/env python3
"""The whole demonstration on the screen, done with the real mouse and keyboard: opens a command window and a live log,
prepares ten retina images and a video once, sends one image, all ten together and the video, plays it, stops. Do not touch mouse and keyboard meanwhile.
  show_demo.py          SIMULATION (checks/sim.py), no boards needed
  show_demo.py --real   both boards and USRPs: prepare.sh, send.sh, stop.sh
  --shots <folder>      also save a picture of the windows after every step"""
import os, subprocess, sys, tempfile, time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE); sys.path.insert(0, HERE)
import screen
REAL = "--real" in sys.argv
SHOTS = sys.argv[sys.argv.index("--shots") + 1] if "--shots" in sys.argv else None
SENDS = [" retina_images/retina_01_original.png", " retina_images/*.png", " test_video/clip_10s.mp4"]      # one image, ten together, a video
CMD = dict(prepare="./prepare.sh", send="./send.sh", stop="./stop.sh") if REAL else {k: "./checks/sim.py " + k for k in ("prepare", "send", "stop")}
LIVE = ROOT + "/received/demo_service.log" if REAL else "/tmp/fpga_link_sim/live.log"
d, tmp = screen.Desk(), tempfile.mkdtemp(prefix="show_demo_")


def say(*t): print(time.strftime("%H:%M:%S"), *t, flush=True)


def terminal(name, box, zoom, start):
    rc, before = "%s/%s.rc" % (tmp, name.split()[0]), d.windows()
    with open(rc, "w") as f:
        f.write("cd '%s'\nPS1='\\[\\e[1;32m\\]fpga_link $\\[\\e[0m\\] '\nHISTFILE=/dev/null\nN=0\nPROMPT_COMMAND='echo \"$N $?\" > %s/done; N=$((N+1))'\nPS0='$(echo x >> %s/started)'\n%s\n" % (ROOT, tmp, tmp, start))
    subprocess.run(["gnome-terminal", "--window", "--title=" + name, "--zoom=%s" % zoom, "--", "bash", "--rcfile", rc, "-i"], check=True, stderr=subprocess.DEVNULL)
    w = d.new_window(before)
    for _ in range(4):                                            # a window that is still opening ignores this
        d.place(w, *box)
        if abs(d.box(w)[2] - box[2]) < 60:
            break
    return w


def state():
    try:
        with open(tmp + "/done") as f: return [int(x) for x in f.read().split()]
    except (OSError, ValueError):
        return []


def started():
    try: return os.path.getsize(tmp + "/started")
    except OSError: return 0


def run(w, cmd, timeout):
    """Type the command, wait until its prompt is back -> exit code."""
    n = state()[0]; end = time.time() + timeout
    for _ in range(3):                                            # somebody touched the keyboard: clear the line, type again
        old = started(); say("typing:", cmd); d.type(w, cmd); t = time.time() + 3
        while started() == old and time.time() < t:
            time.sleep(0.1)
        if started() != old:
            break
        d.key(w, ord("c"), ("Control",)); time.sleep(0.5); n = state()[0]
    else:
        raise RuntimeError("could not type the command (keyboard or mouse in use?)")
    while time.time() < end:
        s = state()
        if len(s) == 2 and s[0] > n:
            say("  finished, exit code", s[1]); return s[1]
        time.sleep(0.1)
    raise RuntimeError("no end of '%s' in %d s" % (cmd, timeout))


def shot(w, name):
    if SHOTS: d.picture(w, "%s/%s.png" % (SHOTS, name))


def main():
    if d.locked():
        sys.exit("the screen is locked")
    os.makedirs(os.path.dirname(LIVE), exist_ok=True); open(LIVE, "w").close()
    log = terminal("2 LIVE LOG", (1300, 70, 1230, 1300), 1.05, "PROMPT_COMMAND=; clear; exec tail -n +1 -F '%s' 2>/dev/null" % LIVE)
    com = terminal("1 COMMANDS", (90, 70, 1190, 600), 1.15, "clear")
    time.sleep(1); d.click(com, 0.5, 0.6)
    run(com, "ls /dev/ttyUSB*     # are the boards connected?", 10); time.sleep(1.5)
    bad = run(com, CMD["prepare"] + " retina_images/*.png test_video/*.mp4", 900); shot(com, "prepare")
    if bad:
        sys.exit("prepare failed: see the window")
    time.sleep(2); results, views = [], []
    for k, pic in enumerate(SENDS):
        for v in reversed(views):                                 # close the previous pictures (opened by us)
            d.click(v, 0.5, 0.52); d.key(v, ord("w"), ("Control",)); time.sleep(0.8)
        d.click(com, 0.3 + 0.2 * k, 0.6); before = d.windows()
        results.append(run(com, CMD["send"] + pic, 120))
        shot(com, "send%d" % (k + 1)); shot(log, "log%d" % (k + 1)); views = []
        for name in ("comparison", "report"):                     # before / encrypted / after, then the measured data
            v = d.new_window(before, 40, word=name + ".png"); views.append(v); d.place(v, 150, 100, 2250, 1300); time.sleep(1.5); shot(v, "%s%d" % (name, k + 1))
            for x, y in ((0.2, 0.3), (0.5, 0.3), (0.8, 0.3), (0.3, 0.7)):
                bx, by, bw, bh = d.box(v); d.mouse(bx + bw * x, by + bh * y); time.sleep(0.8)
        if pic.endswith(".mp4"):                                  # the received video plays by itself
            film = d.new_window(list(before) + views, word="received"); say("playing the received video"); time.sleep(5)
            shot(film, "video"); time.sleep(6); d.key(film, ord("q"), ("Control",))
    d.click(com, 0.5, 0.6)
    stop = run(com, CMD["stop"], 60); shot(com, "end")
    ok = results == [0, 0, 0] and stop == 0
    say("RESULT: %s   one prepare, sends: %s" % ("PASS" if ok else "FAIL", results)); sys.exit(not ok)


if __name__ == "__main__":
    was_english = d.english()
    try:
        main()
    finally:
        d.language(was_english)                                   # the keyboard language as it was
