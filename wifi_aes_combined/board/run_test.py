#!/usr/bin/env python3
"""Laptop: copy the combined design to one ZC702 over UART (own folder, nothing of the WiFi link is replaced) and test it.
    python3 board/run_test.py wifi_aes_small [/dev/ttyUSB0]      (or wifi_aes: the design in out/<name>/)
The .bit is 4 MB: about a minute at 921600 baud the first time (skipped when already there)."""
import glob, hashlib, sys, time
GP = "/home/ahmed/Graduation Project 2/"
sys.path.insert(0, GP + "fpga_link/tools")
from boards import Board
import run_fast, run_link
NAME = sys.argv[1] if len(sys.argv) > 1 else "wifi_aes_small"
DEST = "/home/xilinx/test_" + NAME          # outside jupyter_notebooks: link.py searches that tree for sys_stage5.bit
FILES = {"sys_stage5.bit": "wifi_aes_combined/out/%s/%s.bit" % (NAME, NAME), "sys_stage5.hwh": "wifi_aes_combined/out/%s/%s.hwh" % (NAME, NAME),
         "test_combined.py": "wifi_aes_combined/board/test_combined.py", "board_test.py": "AES_Military_Demo_New/board_test/board_test.py",
         "aes_ctr_model.py": "AES_Military_Demo_New/image_test/aes_ctr_model.py", "link.py": "fpga_link/board/tests/link.py",
         "input.png": "input.png"}
FILES.update({f: "fpga_link/board/fpga/" + f for f in ("pynq_common.py", "pynq_tx.py", "pynq_rx.py", "decode_rx_dma.py")})
b = Board(sys.argv[2] if len(sys.argv) > 2 else sorted(glob.glob("/dev/ttyUSB*"))[0])
b.role = "board " + b.port[-4:]
run_link.sync(b)                             # brings link_console.py; the files of the proven link stay as they are
f = run_fast.Fast(b); print("connected at %d baud" % f.baud, flush=True)
have = f.sh("mkdir -p %s; cd %s; md5sum * 2>/dev/null" % (DEST, DEST))[1]
for name, src in FILES.items():
    data = open(GP + src, "rb").read()
    if hashlib.md5(data).hexdigest() + "  " + name not in have:
        print("copying", name, flush=True); f.put_big(DEST + "/" + name, data)
LOG = "/dev/shm/test_combined.log"
f.sh("rm -f %s; cd %s && (nohup sh -c 'python3 -u test_combined.py; echo EXIT $?' > %s 2>&1 < /dev/null &)" % (LOG, DEST, LOG))
at, rest, end, rc = 0, "", time.time() + 300, None
while rc is None and time.time() < end:
    new = f.retry("wait", path=LOG, at=at, secs=1.0)[1]
    at += len(new); *lines, rest = (rest + new.decode("utf8", "replace")).split("\n")
    for x in lines:
        if x.startswith("EXIT "):
            rc = int(x[5:])
        else:
            print(x, flush=True)
f.call("quit")
sys.exit(1 if rc is None else rc)
