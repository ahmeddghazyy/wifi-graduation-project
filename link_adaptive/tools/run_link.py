#!/usr/bin/env python3
"""ONE COMMAND on the laptop: send an image from the TX board to the RX board and show what arrived.

    python3 tools/run_link.py                         (sends Graduation Project 2/input.png)
    python3 tools/run_link.py /path/photo.png --mcs 7
Extra options after the file go to link.py on both boards (--mcs, --rx-gain, --tx-gain, --freq, --skip 3,17 ...).

Steps: find the two boards on /dev/ttyUSB* -> copy new/changed scripts (old ones are backed up on the board) ->
copy the image to the TX board -> start link.py rx, wait until it is ready -> start link.py tx -> show both logs
live -> fetch the received file -> compare MD5 with the original -> open it.
"""
import hashlib, os, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from boards import find_boards, TESTS, FPGA, shq

SYNC = [("board/tests/link.py", TESTS), ("board/tests/link_radio.py", TESTS), ("board/tests/ow_tx_headless.py", TESTS),
        ("board/fpga/pynq_tx.py", TESTS), ("board/fpga/pynq_common.py", TESTS),
        ("board/fpga/pynq_common.py", FPGA), ("board/fpga/pynq_tx.py", FPGA), ("board/fpga/pynq_rx.py", FPGA),
        ("board/fpga/decode_rx_dma.py", FPGA)]
BACKUP = "/home/xilinx/backup_before_link"
T0 = time.time()


def say(*a):
    print("[%6.1f s]" % (time.time() - T0), *a, flush=True)


def md5(path):
    return hashlib.md5(open(path, "rb").read()).hexdigest()


def sync(b):
    remote = dict(line.split()[::-1] for line in b.sh("md5sum %s 2>/dev/null" % " ".join(
        "%s/%s" % (d, os.path.basename(f)) for f, d in SYNC))[1].splitlines() if len(line.split()) == 2)
    for f, d in SYNC:
        dest = "%s/%s" % (d, os.path.basename(f))
        if remote.get(dest) != md5(os.path.join(ROOT, f)):
            if dest in remote:                                   # keep the board's old version, once
                b.sh("mkdir -p %s%s && cp -n %s %s%s/" % (BACKUP, d, dest, BACKUP, d))
            b.push([os.path.join(ROOT, f)], d)
            say("%s board: %s %s" % (b.role.upper(), "updated" if dest in remote else "added", dest))


def follow(b, log, pos, tag):
    text, pos = b.tail(log, pos)
    for line in text.splitlines():
        if line.strip():
            print("   %s| %s" % (tag, line.rstrip()), flush=True)
    return text, pos


def main():
    args = sys.argv[1:]
    image = os.path.abspath(args.pop(0)) if args and not args[0].startswith("-") else "/home/ahmed/Graduation Project 2/input.png"
    extra = " ".join(shq(x) for x in args)
    if not os.path.isfile(image):
        sys.exit("no such file: " + image)
    say("image %s, %d bytes, md5 %s" % (image, os.path.getsize(image), md5(image)))
    bs = find_boards()
    tx, rx = bs["tx"], bs["rx"]
    say("TX board on %s (USRP %s), RX board on %s (USRP %s)" % (tx.port, tx.addr, rx.port, rx.addr))
    for b in (tx, rx):
        b.sh("pkill -f 'link.py' ; pkill -f link_radio.py; pkill -f arq_fast.py; pkill -f radio.py; sleep 0.5; "
             "mkdir -p /dev/shm/link /home/xilinx/link_in; rm -rf /dev/shm/link_out /dev/shm/link_*.log; mkdir -p /dev/shm/link_out")
        sync(b)
    name = os.path.basename(image).replace(" ", "_")
    if md5(image) not in tx.sh("md5sum /home/xilinx/link_in/%s 2>/dev/null" % name)[1]:
        say("copying the image to the TX board over UART ...")
        tmp = os.path.join("/dev/shm", name)
        open(tmp, "wb").write(open(image, "rb").read())
        tx.push([tmp], "/home/xilinx/link_in")
        os.remove(tmp)

    rx.start("cd %s && python3 -u link.py rx --out-dir /dev/shm/link_out %s" % (TESTS, extra), "/dev/shm/link_rx.log")
    say("receiver starting ...")
    rpos, tpos, rlog = 0, 0, ""
    while "READY" not in rlog:
        t, rpos = follow(rx, "/dev/shm/link_rx.log", rpos, "RX")
        rlog += t
        if not rx.running("link.py rx") and "READY" not in rlog:
            sys.exit("the receiver stopped before it was ready: see the RX lines above")
        if time.time() - T0 > 180:
            sys.exit("the receiver is not ready after 3 minutes")
    t_go = time.time()
    tx.start("cd %s && python3 -u link.py tx /home/xilinx/link_in/%s %s" % (TESTS, name, extra), "/dev/shm/link_tx.log")
    say("transmitter started")
    tlog = ""
    while time.time() - t_go < 600:
        t, tpos = follow(tx, "/dev/shm/link_tx.log", tpos, "TX")
        tlog += t
        t, rpos = follow(rx, "/dev/shm/link_rx.log", rpos, "RX")
        rlog += t
        rx_alive, tx_alive = rx.running("link.py rx"), tx.running("link.py tx")
        if "COMPLETE" not in rlog and not rx_alive:
            say("the receiver program stopped: stopping the transmitter")
            tx.sh("pkill -f 'link.py tx'; pkill -f link_radio.py")
            break
        if ("DONE" in tlog or "gave up" in tlog or not tx_alive) and ("COMPLETE" in rlog or not rx_alive):
            break
    t_end = time.time()
    while rx.running("link.py rx") and time.time() - t_end < 15:     # the receiver stays a few seconds after the end
        time.sleep(1)
    tlog += follow(tx, "/dev/shm/link_tx.log", tpos, "TX")[0]
    rlog += follow(rx, "/dev/shm/link_rx.log", rpos, "RX")[0]
    out = os.path.join(ROOT, "received")
    os.makedirs(out, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    for b, n in ((tx, "tx"), (rx, "rx")):
        b.pull(["/dev/shm/link_%s.log" % n], os.path.join(out, "logs_" + stamp))
    if "COMPLETE" not in rlog:
        say("RESULT: the image did NOT arrive complete. Logs: %s" % os.path.join(out, "logs_" + stamp))
        sys.exit(1)
    ext = os.path.splitext(name)[1] or ".bin"
    say("fetching the received file from the RX board over UART ...")
    rx.pull(["/dev/shm/link_out/received" + ext], out)
    got = os.path.join(out, "received_%s%s" % (stamp, ext))
    os.replace(os.path.join(out, "received" + ext), got)
    same = md5(got) == md5(image)
    for line in (tlog + "\n" + rlog).splitlines():
        if "DONE:" in line or "COMPLETE:" in line:
            say(line.strip())
    say("RESULT: %s  (%s, md5 %s)" % ("IMAGE IDENTICAL TO THE ORIGINAL" if same else "FILE DIFFERS FROM THE ORIGINAL", got, md5(got)))
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        subprocess.Popen(["xdg-open", got], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    sys.exit(0 if same else 1)


if __name__ == "__main__":
    main()
