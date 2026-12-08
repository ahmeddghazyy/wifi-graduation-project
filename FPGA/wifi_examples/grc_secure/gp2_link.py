#!/usr/bin/env python3
"""Connects your encryption / decryption program to GRC. Put it next to your program and import it.

TX laptop                                        RX laptop
  import gp2_link                                  import gp2_link
  gp2_link.start_grc("wifi_tx_secure")             gp2_link.start_grc("wifi_rx_secure")
  data = <your FPGA encryption>(image)             for job in gp2_link.receive_from_grc():
  gp2_link.send_to_grc(data)                           image = <your FPGA decryption>(job.data)
                                                       job.reply(image, "png")    # GRC saves and opens it

start_grc() is optional: if you already pressed Run in GRC it does nothing.
Everything stays inside the laptop (127.0.0.1). Data is plain bytes, received exactly as it was sent.
"""
import os
import socket
import struct
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TX_PORT, RX_PORT = 53001, 53002          # same numbers as in the GRC blocks
_HEAD = struct.Struct(">4sBI8s")


def _recv_exact(c, n):
    b = bytearray()
    while len(b) < n:
        x = c.recv(min(65536, n - len(b)))
        if not x:
            raise ConnectionError("connection closed early")
        b += x
    return bytes(b)


def _pack(data, ext, encrypted):
    return _HEAD.pack(b"GP2L", int(bool(encrypted)), len(data), ext.encode()[:8]) + bytes(data)


def _running(script):
    """Is a Python process running this script? (looks at the real arguments, not at any text that mentions it)"""
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open("/proc/%s/cmdline" % pid, "rb") as f:
                args = f.read().decode("utf-8", "replace").split("\0")
        except OSError:
            continue
        if "python" in os.path.basename(args[0]) and any(os.path.basename(x) == script for x in args[1:4]):
            return True
    return False


def start_grc(name, folder=HERE):
    """Runs the flowgraph name.grc (builds it first). Does nothing when it is already running."""
    if _running(name + ".py"):
        print(name, "is already running", flush=True)
        return None
    r = subprocess.run(["grcc", "-o", folder, os.path.join(folder, name + ".grc")], capture_output=True, text=True)
    py = os.path.join(folder, name + ".py")
    if r.returncode != 0 or not os.path.exists(py):
        raise RuntimeError("GRC could not build %s:\n%s" % (name, (r.stdout + r.stderr)[-1500:]))
    print("starting", name, flush=True)
    return subprocess.Popen(["python3", "-u", py], cwd=folder)


def send_to_grc(data, ext="bin", encrypted=True, port=TX_PORT, wait_s=60):
    """TX laptop: gives the bytes to GRC, which sends them over the air."""
    end = time.monotonic() + wait_s
    while True:
        try:
            c = socket.create_connection(("127.0.0.1", port), timeout=5)
            break
        except OSError:
            if time.monotonic() > end:
                raise RuntimeError("GRC is not listening on port %d: run wifi_tx_secure first" % port) from None
            time.sleep(0.5)
    with c:
        c.settimeout(30)
        c.sendall(_pack(data, ext, encrypted))
        if _recv_exact(c, 2) != b"OK":
            raise RuntimeError("GRC did not accept the data")
    print("%d bytes handed to GRC" % len(data), flush=True)


class Job:
    """One complete received file."""

    def __init__(self, conn, data, ext, encrypted):
        self._c, self.data, self.ext, self.encrypted, self.replied = conn, data, ext, encrypted, False

    def reply(self, image_bytes, ext="png"):
        """Gives the decrypted image file back to GRC, which saves and opens it."""
        self._c.sendall(_pack(image_bytes, ext, False))
        self.replied = True


def receive_from_grc(port=RX_PORT):
    """RX laptop: waits, and yields a Job for every file that arrives complete. Runs until Ctrl+C."""
    with socket.socket() as srv:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind(("127.0.0.1", port))
        except OSError:
            raise RuntimeError("port %d is taken: another copy of the decryption program is running" % port) from None
        srv.listen(5)
        print("waiting for data from GRC on port %d" % port, flush=True)
        while True:
            c, _ = srv.accept()
            with c:
                try:
                    c.settimeout(30)
                    magic, flags, n, ext = _HEAD.unpack(_recv_exact(c, _HEAD.size))
                    if magic != b"GP2L":
                        raise ValueError("not a message from GRC")
                    job = Job(c, _recv_exact(c, n), ext.rstrip(b"\0").decode("ascii", "replace"), bool(flags & 1))
                except (OSError, ValueError) as e:
                    print("bad connection:", e, flush=True)
                    continue
                c.settimeout(None)
                yield job
                if not job.replied:
                    job.reply(b"", "")
