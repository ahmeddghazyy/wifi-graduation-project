#!/usr/bin/env python3
"""tools/setup_boards.py and backup_sd.sh without boards and without an SD card: the commands for the boards really run, in a shell of this
laptop, inside a temporary folder and with stand-ins for ip, ping, systemctl, sudo and lsblk."""
import contextlib, hashlib, io, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
sys.dont_write_bytecode = True
H = Path(__file__).resolve().parent; sys.path.insert(0, str(H / "../tools")); import setup_boards as B
D = tempfile.mkdtemp(prefix="standalone_setup_"); started = []


def tool(name, text): open(D + "/bin/" + name, "w").write("#!/bin/bash\n" + text + "\n"); os.chmod(D + "/bin/" + name, 0o755)
class Quick:
    def __init__(s, port): s.r = "tx" if port == "a" else "rx"; s.root = D + "/" + s.r; s.ser = io.StringIO()
    def sh(s, cmd, timeout=30):
        for a in ("/opt/jammy", "/home/xilinx", "/etc/systemd", "/run/systemd"): cmd = cmd.replace(a, s.root + a)
        r = subprocess.run(["sh", "-c", cmd], env=dict(PATH=D + "/bin:/usr/bin:/bin", ROLE=s.r, FAKE=D), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=timeout)
        return r.returncode, r.stdout.replace(s.root, "")
    def put_big(s, path, data): p = s.root + path; os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "wb").write(data)
    def call(s, op, **k): pass


def run(*args):
    sys.argv = ["setup.sh"] + list(args); o = io.StringIO()
    with contextlib.redirect_stdout(o): B.main()
    return o.getvalue()


def fails(*args):
    try: run(*args)
    except (SystemExit, RuntimeError) as e: return str(e)
    raise AssertionError("no error: %s" % (args,))


try:
    os.makedirs(D + "/bin"); B.L.quick_console.Quick, B.L.quick_console.ports, B.L.demo.ask = Quick, lambda: ["a", "b"], lambda *a: None
    tool("ip", "exit 0"); tool("ping", 'case "$ROLE $*" in "tx "*.101*|"rx "*.100*) exit 0;; esac; exit 1'); tool("systemctl", 'echo "$ROLE $*" >> $FAKE/systemctl; exit 0'); tool("sleep", 'exec /usr/bin/sleep 0.2')
    # pgrep / pkill look only at the programs that this test started on "this board"; like the real ones they also see a command line that contains the pattern
    tool("pgrep", 'p="${@: -1}"; tr "\\0" " " < /proc/$PPID/cmdline | grep -qE -- "$p" && exit 0; for i in $(cat $FAKE/pids_$ROLE 2>/dev/null); do [ -e /proc/$i ] && tr "\\0" " " < /proc/$i/cmdline 2>/dev/null | grep -qE -- "$p" && exit 0; done; exit 1')
    tool("pkill", 'for i in $(cat $FAKE/pids_$ROLE 2>/dev/null); do kill $i 2>/dev/null; done; exit 0')
    tool("python3", 'case "$*" in *standalone.py*) echo $$ >> $FAKE/pids_$ROLE; exec -a "python3 $*" /usr/bin/sleep 60;; esac; exec /usr/bin/python3 "$@"')
    for r in ("tx", "rx"):
        for d in ("/home/xilinx/wifi_aes", "/opt/jammy/root", "/etc/systemd/system", "/run/systemd/system"): os.makedirs(D + "/" + r + d)
        open(D + "/%s/home/xilinx/wifi_aes/x.bit" % r, "w").close()
    before = sorted(str(p) for p in Path(D).rglob("*")); o = run("check"); assert before == sorted(str(p) for p in Path(D).rglob("*")), "check changed something"
    assert o.count("not installed, not running, autostart off") == 2 and o.count("bitstream with AES: there") == 2 and "USRP 101" in o and "MB free" in o and "systemd: yes" in o, o
    assert "not installed yet" in fails("start") and "not installed yet" in fails("autostart", "on")
    o = run("install"); assert o.count("files right") == 2, o; have = {p.name for p in Path(D + "/tx/home/xilinx/link_pictures").iterdir()}; assert len(have) == 11 and "SOURCES.md" not in have, have
    assert not (Path(D) / "rx/home/xilinx/link_pictures").exists() or not list((Path(D) / "rx/home/xilinx/link_pictures").iterdir())
    for r in ("tx", "rx"):
        for f in (H / "../board/tests").glob("*.*"): assert Path(D + "/" + r + B.DEST + "/" + f.name).read_bytes() == f.read_bytes()
    small = Path(D) / "my pictures"; small.mkdir(); (small / "عين 1.png").write_bytes(b"1"); o = run("install", str(small)); assert o.count(" 0 of them new") == 1 and "1 of them new" in o and "also in the folder" in o, o
    run("start"); time.sleep(1.2); pid = {r: open(D + "/pids_" + r).read().split() for r in ("tx", "rx")}; assert all(len(v) == 1 for v in pid.values()), pid; run("start"); time.sleep(1); assert pid == {r: open(D + "/pids_" + r).read().split() for r in pid}, "started twice"
    assert run("status").count("running") == 2 and "not running" not in run("status"); assert run("check").count("installed, running, autostart off") == 2
    run("stop"); assert run("status").count("not running") == 2 and not os.path.exists("/proc/" + pid["tx"][0])
    assert not os.path.exists(D + "/systemctl"); run("autostart", "on"); assert open(D + "/systemctl").read().count("enable link-standalone") == 2 and Path(D + "/tx" + B.UNIT).read_bytes() == (H / "../board/link-standalone.service").read_bytes()
    run("start"); time.sleep(.8); assert open(D + "/systemctl").read().count(" start link-standalone") == 2; run("stop"); assert open(D + "/systemctl").read().count(" stop link-standalone") == 2
    run("autostart", "off"); assert not os.path.exists(D + "/tx" + B.UNIT) and open(D + "/systemctl").read().count("disable") == 2
    d = Path(D + "/rx/home/xilinx/link_received"); [((d / n).mkdir(), (d / n / "info.txt").write_text(n + " text")) for n in ("0001", "0012", "0013.part")]; assert "last received: /home/xilinx/link_received/0012" in run("status")
    B.L.demo.ask = lambda *a: dict(ready=True); assert "Nothing was changed" in fails("install"); B.L.demo.ask = lambda *a: None
    B.L.quick_console.ports = lambda: ["a"]; assert "only ['tx'] found" in fails("check")
    # ---------- backup_sd.sh ----------
    card, out = D + "/card", D + "/backup"; data = os.urandom(3 << 20) + bytes(5 << 20); open(card, "wb").write(data); size = len(data)
    line = 'NAME="sda" TRAN="sata" TYPE="disk" SIZE="500000000000" RM="0"\nNAME="..%s" TRAN="usb" TYPE="disk" SIZE="31000000000" RM="1"\n' % card
    tool("sudo", 'exec "$@"'); tool("lsblk", 'case "$*" in *-P*) cat $FAKE/disks;; *"-dnbo SIZE"*) echo %d;; esac' % size); open(D + "/disks", "w").write(line)
    def backup(*a, answer="y\n"): return subprocess.run(["bash", str(H / "../backup_sd.sh")] + list(a), input=answer, env=dict(PATH=D + "/bin:/usr/bin:/bin", FAKE=D, OUT=out), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    r = backup("tx"); assert r.returncode == 0 and "OK: complete and checked" in r.stdout, r.stdout; f = next(Path(out).glob("tx_board*.zst")); assert subprocess.run(["zstd", "-dcq", str(f)], stdout=subprocess.PIPE).stdout == data
    assert backup("rx", answer="n\n").returncode == 1 and not list(Path(out).glob("rx*")); assert backup().returncode == 1
    tool("dd", 'cat "$FAKE/card" | head -c 4000000'); r = backup("rx"); assert r.returncode == 1 and "Do not rely on" in r.stdout, r.stdout
    open(D + "/disks", "w").write(line + line); assert "Found 2" in backup("rx").stdout; open(D + "/disks", "w").write(line.split("\n")[0] + "\n"); assert "Found 0" in backup("rx").stdout
    print("RESULT: PASS")
finally:
    for r in ("tx", "rx"):
        for p in (open(D + "/pids_" + r).read().split() if os.path.exists(D + "/pids_" + r) else ()):
            try: os.kill(int(p), 15)
            except OSError: pass
    shutil.rmtree(D, ignore_errors=True)
