#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Checks a board (or laptop) before the run: versions, CPU, RAM, network, USRP, and optionally whether it can
receive 20 Msps without losing samples. Prints what to fix.

  python3 ow_check.py --addr 192.168.10.100                 # RX board (USRP .100)
  python3 ow_check.py --addr 192.168.10.101                 # TX board (USRP .101)
  python3 ow_check.py --addr 192.168.10.100 --rate-test 3   # also receive 3 s at 20 Msps and count lost samples
"""
from __future__ import division, print_function

import argparse
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ow_common import SAMP_RATE, say  # noqa: E402

problems = []


def bad(msg):
    problems.append(msg)
    say("  !! " + msg)


def read(path, default=""):
    try:
        with open(path) as f:
            return f.read()
    except (IOError, OSError):
        return default


def run(cmd):
    """output of a command, also when it fails; "ERROR ..." only when it cannot be started"""
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return p.communicate()[0].decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return "ERROR %s" % e


def rate_test(addr, seconds, otw, extra):
    from gnuradio import blocks, gr
    import ow_radio
    tb = gr.top_block()
    src = ow_radio.usrp_source_sc16(addr, 2412e6, 0.5, 0.0, "TX/RX", otw, extra)
    head = blocks.head(gr.sizeof_short * 2, int(seconds * SAMP_RATE))
    tags = blocks.tag_debug(gr.sizeof_short * 2, "rx", "rx_time")
    tags.set_display(False)
    tb.connect(src, head, tags)
    t0 = time.time()
    tb.run()
    dt = time.time() - t0
    overflows = max(0, tags.num_tags() - 1)        # a new rx_time tag follows every overflow
    say("  %s on the cable: %.1f s of radio took %.2f s, %d overflow(s)" % (otw, seconds, dt, overflows))
    return overflows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--addr", default="192.168.10.100")
    ap.add_argument("--rate-test", type=float, default=0.0, metavar="SECONDS")
    ap.add_argument("--dev-args", default="recv_buff_size=50000000")
    a = ap.parse_args()

    say("== software")
    say("  python %s (%s)" % (sys.version.split()[0], sys.executable))
    try:
        import numpy as np
        say("  numpy %s" % np.__version__)
    except ImportError:
        bad("numpy missing")
    try:
        from gnuradio import gr  # noqa: F401
        import ow_radio
        v = ow_radio.versions()
        say("  GNU Radio %s, UHD %s" % (v["gnuradio"], v["uhd"]))
        from gnuradio import blocks, channels, uhd  # noqa: F401
    except Exception as e:  # noqa: BLE001
        bad("GNU Radio / gr-uhd cannot be imported with this python (%s). Try the other python (python2 / python3)." % e)
        uhd = None

    say("== board")
    cpu = re.findall(r"(?:model name|Processor|Hardware)\s*:\s*(.+)", read("/proc/cpuinfo"))
    say("  CPU: %s, %d cores" % (cpu[0] if cpu else "?", read("/proc/cpuinfo").count("processor")))
    mem = re.search(r"MemTotal:\s+(\d+)", read("/proc/meminfo"))
    say("  RAM: %.0f MB" % (int(mem.group(1)) / 1024.0 if mem else 0))
    if os.path.isdir("/dev/shm"):
        st = os.statvfs("/dev/shm")
        shm = st.f_bavail * st.f_frsize / 1e6
        say("  /dev/shm free: %.0f MB (= %.1f s of 20 Msps capture)" % (shm, shm / 80.0))
        if shm < 120:
            bad("/dev/shm has less than 120 MB free: use ow_rx_board.py --seconds 1 or --capture on another disk")
    for k, need in (("rmem_max", 33554432), ("wmem_max", 1048576)):       # UHD manual, USRP2/N2xx
        v = int(read("/proc/sys/net/core/" + k, "0") or 0)
        say("  net.core.%s = %d" % (k, v))
        if v < need:
            bad("net.core.%s is small: as root run  sysctl -w net.core.rmem_max=50000000 net.core.wmem_max=2500000" % k)

    say("== network to the USRP %s" % a.addr)
    addrs = run(["ip", "-o", "-4", "addr"])
    say("  " + "\n  ".join(l.split("\\")[0].strip() for l in addrs.strip().splitlines()))
    net = ".".join(a.addr.split(".")[:3]) + "."
    if net not in addrs:
        bad("no interface has an address in %s0/24: give the Ethernet port connected to the USRP e.g. %s1/24" % (net, net))
    ping = run(["ping", "-c", "2", "-W", "1", a.addr])
    if " 0% packet loss" in ping or ", 0% packet loss" in ping:
        say("  ping %s: OK" % a.addr)
    else:
        bad("ping %s fails: cable, USRP power, or IP address" % a.addr)
    if uhd is not None:
        txt = run(["uhd_find_devices", "--args", "addr=" + a.addr])       # the command works on every UHD version
        if txt.startswith("ERROR") and "No such file" in txt:
            try:
                found = uhd.find_devices(uhd.device_addr_t("addr=" + a.addr))
                txt = "\n".join(d.to_pp_string() for d in found) or "No UHD Devices Found"
            except Exception as e:  # noqa: BLE001
                txt = "ERROR %s" % e
        serial = re.findall(r"serial:\s*(\S+)", txt)
        if serial:
            say("  UHD finds the USRP at %s, serial %s" % (a.addr, ", ".join(serial)))
        else:
            bad("UHD does not find the USRP at %s: %s (if it mentions an FPGA compatibility number, load the FPGA image "
                "of this UHD version with uhd_image_loader)" % (a.addr, txt.strip().splitlines()[-1] if txt.strip() else "?"))

    if a.rate_test and not problems:
        say("== receiving %.1f s at 20 Msps" % a.rate_test)
        o16 = rate_test(a.addr, a.rate_test, "sc16", a.dev_args)
        if o16:
            o8 = rate_test(a.addr, a.rate_test, "sc8", a.dev_args)
            if o8 == 0:
                bad("sc16 loses samples, sc8 does not: run ow_rx_board.py with --otw sc8")
            else:
                bad("the board loses samples even with sc8 (%d overflows): captures will have holes; the TX repeats help" % o8)
    say("== result: %s" % ("ALL OK" if not problems else "%d problem(s), see !! above" % len(problems)))
    sys.exit(0 if not problems else 1)


if __name__ == "__main__":
    main()
