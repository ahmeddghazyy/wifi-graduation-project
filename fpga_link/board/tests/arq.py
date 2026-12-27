"""Automatic ACK/NACK image transfer over two USRPs. Run on PYNQ (outside jammy), as root, in /opt/jammy/root/tests.

    RX board first:  python3 arq.py rx --addr <RX USRP IP>
    TX board:        python3 arq.py tx photo.png --addr <TX USRP IP>

Data goes TX -> RX; RX answers "ACK" or "NACK 3,17" through the same FPGA + USRP chain. Only TX retries on a
timeout, so the two sides do not transmit at the same time.
"""
import argparse
import csv
import hashlib
import os
import pickle
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent          # /opt/jammy/root/tests
JAMMY = "/opt/jammy"
NOTEBOOKS = Path("/home/xilinx/jupyter_notebooks")


def fpga_dir():
    """Folder holding pynq_*.py, decode_rx_dma.py and sys_stage5.bit/.hwh (found under jupyter_notebooks)."""
    if os.environ.get("ARQ_FPGA_DIR"):
        return Path(os.environ["ARQ_FPGA_DIR"])
    found = sorted(p.parent for p in NOTEBOOKS.rglob("sys_stage5.bit"))
    if len(found) != 1:
        sys.exit("found sys_stage5.bit in %d folders %s: set --fpga-dir" % (len(found), [str(p) for p in found]))
    return found[0]
WORK = Path("/dev/shm/arq")                     # RAM, visible at the same path inside jammy
MAGIC = "ARQ1"


# ---------- running the existing tools ----------
def mount_jammy():
    for target, args in [("proc", ["-t", "proc", "proc"]), ("sys", ["-t", "sysfs", "sys"]),
                         ("dev", ["--bind", "/dev"]), ("dev/pts", ["--bind", "/dev/pts"]),
                         ("dev/shm", ["--bind", "/dev/shm"])]:
        path = "%s/%s" % (JAMMY, target)
        if subprocess.run(["mountpoint", "-q", path]).returncode:
            subprocess.run(["mount"] + args + [path], check=True)


def jammy(script, *args):
    """Run a GNU Radio script inside jammy, with a clean environment."""
    cmd = "cd /root/tests && exec python3 %s %s" % (script, " ".join(map(str, args)))
    env = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root"}
    subprocess.run(["chroot", JAMMY, "/bin/bash", "-c", cmd], env=env, check=True)


def pynq(*args):
    subprocess.run([sys.executable] + [str(x) for x in args], cwd=str(fpga_dir()), check=True)


def make_iq(path, out_dir, mcs):
    pynq("pynq_tx.py", path, out_dir, "--mcs", mcs)


def send(iq_path, a, repeat, interval):
    jammy("ow_tx_headless.py", iq_path, "--addr", a.addr, "--freq", a.freq, "--rate", a.rate,
          "--gain", a.tx_gain, "--lead", 1.0, "--interval", interval, "--repeat", repeat)


def receive(a, timeout):
    """Wait up to `timeout` s for a signal, decode it -> {seq: (seq, total, data)} of good chunks."""
    raw, iq, store = WORK / "raw.bin", WORK / "rx_iq.bin", WORK / "chunks.pkl"
    for p in (raw, iq, store):
        if p.exists():
            p.unlink()
    jammy("rx_trigger.py", raw, "--addr", a.addr, "--freq", a.freq, "--rate", a.rate, "--gain", a.rx_gain,
          "--thresh", a.thresh, "--timeout", max(int(timeout), 1), "--max-samples", 15e6)
    if not raw.exists() or raw.stat().st_size < 4096:
        return {}
    import ow_rx_headless as cutter
    samples = np.memmap(str(raw), np.int16, mode="r").reshape(-1, 2)
    floor, packets = cutter.find_packets(samples)
    out, rows = cutter.cut(samples, packets, floor)
    print("cut: %d packets%s" % (len(rows), ", median SNR %.1f dB" % np.median([r[2] for r in rows]) if rows else ""),
          flush=True)
    if not rows:
        return {}
    out.tofile(str(iq))
    if np.median([r[1] for r in rows]) > 2500:       # long data packets, not a short reply: keep for testing
        out.tofile(str(WORK / "last_data.bin"))
    pynq(HERE / "arq.py", "decode", iq, WORK / "rx_out", int(round(a.freq / 1e6 * 20e6 / a.rate)), store)
    with open(store, "rb") as f:
        return pickle.load(f)


def decode(iq, out_dir, fc, store):
    """pynq_rx.py unchanged, but remember every good chunk it parses."""
    sys.path.insert(0, str(fpga_dir()))      # use the pynq_*.py that sit beside the bitstream
    import pynq_rx
    good, original = {}, pynq_rx.chunk_of

    def remember(mpdu, ln):
        ch = original(mpdu, ln)
        if ch:
            good[ch[0]] = ch
        return ch

    pynq_rx.chunk_of = remember

    start = pynq_rx.Slots.start

    def reset_and_start(dma, nbytes):
        # the receive DMA does not halt while descriptors are still waiting, so reset it before each segment
        dma.r.write(0x00, 4)
        while dma.r.read(0x00) & 4:
            pass
        start(dma, nbytes)

    pynq_rx.Slots.start = reset_and_start
    sys.argv = ["pynq_rx.py", iq, out_dir, "--fc", fc]
    pynq_rx.main()
    with open(store, "wb") as f:
        pickle.dump(good, f)


# ---------- protocol ----------
def write_subset(tx_dir, wanted, out_dir):
    """Copy only the wanted packets of tx_dir/tx_iq.bin (+ packets.csv) into out_dir."""
    import ow_tx_headless as txh
    packets = txh.load_packets(tx_dir / "tx_iq.bin")
    with open(tx_dir / "packets.csv") as f:
        rows = list(csv.DictReader(f))
    out_dir.mkdir(parents=True, exist_ok=True)
    gap = np.zeros((txh.GAP, 2), np.int16)
    with open(out_dir / "tx_iq.bin", "wb") as f_iq, open(out_dir / "packets.csv", "w") as f_csv:
        f_csv.write("index,psdu_bytes,iq_samples\n")
        for i in wanted:
            f_iq.write(packets[i].tobytes())
            f_iq.write(gap.tobytes())
            f_csv.write("%d,%s,%s\n" % (i, rows[i]["psdu_bytes"], rows[i]["iq_samples"]))
    return len(rows)


def reply_text(total, have):
    missing = [i for i in range(total) if i not in have]
    if not missing:
        return "%s %d ACK" % (MAGIC, total)
    return "%s %d NACK %s" % (MAGIC, total, ",".join(map(str, missing[:200])))   # fits one packet


def parse_reply(chunks, total):
    """-> [] for ACK, list of missing packets for NACK, None if there is no valid reply."""
    for _, _, data in chunks.values():
        w = data.decode("ascii", "ignore").split()
        if len(w) >= 3 and w[0] == MAGIC and w[1] == str(total):
            if w[2] == "ACK":
                return []
            if w[2] == "NACK" and len(w) > 3:
                return [int(x) for x in w[3].split(",") if x.isdigit() and int(x) < total]
    return None


def run_tx(a):
    tx_dir = WORK / "tx"
    make_iq(Path(a.file).resolve(), tx_dir, a.mcs)
    with open(tx_dir / "packets.csv") as f:
        total = len(list(csv.DictReader(f)))
    skip = {int(x) for x in a.skip.split(",") if x}
    wanted = [i for i in range(total) if i not in skip]     # --skip: left out of round 1 to test the NACK
    for r in range(1, a.rounds + 1):
        write_subset(tx_dir, wanted, WORK / "round")
        time.sleep(a.turnaround)                 # give the other side time to start listening
        print("== round %d: sending %d of %d packets" % (r, len(wanted), total), flush=True)
        send(WORK / "round" / "tx_iq.bin", a, max(a.repeat, -(-100 // len(wanted))), 1.2)   # >= 100 bursts
        end = time.time() + a.reply_timeout
        answer = None
        while answer is None and time.time() < end:     # WiFi can trigger the receiver: keep listening
            answer = parse_reply(receive(a, end - time.time()), total)
        if answer == []:
            print("ACK: done. sha256", hashlib.sha256(Path(a.file).read_bytes()).hexdigest())
            return True
        if answer:
            wanted = answer
        else:
            print("no reply: sending the same packets again")
    print("gave up after %d rounds" % a.rounds)
    return False


def run_rx(a):
    have, total, saved = {}, None, False
    end = time.time() + a.wait
    while time.time() < end:
        data = {}
        for seq, ch in receive(a, end - time.time()).items():
            if not ch[2].startswith(MAGIC.encode()):
                data[seq] = ch
        if not data:
            continue
        total = total or next(iter(data.values()))[1]
        have.update((s, ch[2]) for s, ch in data.items() if ch[1] == total and s < total)
        print("== have %d of %d packets" % (len(have), total), flush=True)
        if len(have) == total and not saved:
            blob = b"".join(have[i] for i in range(total))
            ext = ".png" if blob[:4] == b"\x89PNG" else ".jpg" if blob[:3] == b"\xff\xd8\xff" else ".bin"
            path = fpga_dir() / ("received" + ext)
            path.write_bytes(blob)
            saved = True
            print("saved %s, sha256 %s" % (path, hashlib.sha256(blob).hexdigest()))
        msg = WORK / "reply.bin"
        msg.write_bytes(reply_text(total, have).ljust(200).encode())
        make_iq(msg, WORK / "reply", 4)          # MCS4: the short reply is more robust than MCS7
        time.sleep(a.turnaround)
        send(WORK / "reply" / "tx_iq.bin", a, 100, 1.2)      # same timing as the data: the trigger needs it
        # after the ACK, stay long enough to answer again if it was lost
        end = time.time() + (a.reply_timeout + 60 if saved else a.wait)
    return saved


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "decode":
        decode(*sys.argv[2:6])
        return
    ap = argparse.ArgumentParser()
    ap.add_argument("side", choices=("tx", "rx"))
    ap.add_argument("file", nargs="?", help="file to send (tx only)")
    ap.add_argument("--addr", required=True, help="this board's USRP")
    ap.add_argument("--freq", type=float, default=2400e6)
    ap.add_argument("--rate", type=float, default=10e6)
    ap.add_argument("--tx-gain", type=float, default=0.9)
    ap.add_argument("--rx-gain", type=float, default=0.7)
    ap.add_argument("--thresh", type=int, default=500, help="receiver trigger level")
    ap.add_argument("--mcs", type=int, default=7)
    ap.add_argument("--repeat", type=int, default=5, help="copies of each data packet per round")
    ap.add_argument("--rounds", type=int, default=10)
    ap.add_argument("--turnaround", type=float, default=3, help="s to wait before transmitting")
    ap.add_argument("--reply-timeout", type=float, default=180, help="s TX waits for ACK/NACK")
    ap.add_argument("--wait", type=float, default=900, help="s RX waits for data before giving up")
    ap.add_argument("--skip", default="", help="test: packet numbers (from 0) to leave out of round 1, e.g. 3,17,40")
    ap.add_argument("--fpga-dir", help="folder with sys_stage5.bit (default: search jupyter_notebooks)")
    a = ap.parse_args()
    if a.fpga_dir:
        os.environ["ARQ_FPGA_DIR"] = str(Path(a.fpga_dir).resolve())     # inherited by the decode step
    print("FPGA files:", fpga_dir())
    if a.side == "tx" and not a.file:
        ap.error("tx needs a file")
    WORK.mkdir(exist_ok=True)
    mount_jammy()
    sys.exit(0 if (run_tx if a.side == "tx" else run_rx)(a) else 1)


if __name__ == "__main__":
    main()
