#!/usr/bin/env python3
"""Read-only look at the ZC702 over UART: which scripts and files are on it. Writes nothing on the board
and never reads the contents of seeds / key files (names and sizes only).

  python3 board_check.py            (option: --port /dev/ttyUSB0)
"""
import argparse

import uart_link

NB = "/home/xilinx/jupyter_notebooks"
STEPS = [
    ("board", "hostname; whoami; uname -r; date"),
    ("notebooks", f"ls -la --time-style=long-iso {NB} | cut -c1-150"),
    ("ai", f"ls -la --time-style=long-iso {NB}/ai | cut -c1-150"),
    ("files named decrypt / decode / recv", f"find {NB} \\( -iname '*decr*' -o -iname '*decod*' -o -iname '*recv*' "
                                         "-o -iname '*receiv*' \\) -not -path '*/.ipynb_checkpoints/*' 2>/dev/null | head -40"),
    ("scripts that mention decrypt", f"grep -rliE --include='*.py' 'decrypt|decaps' {NB} 2>/dev/null | head -30"),
    ("scripts that mention the keyblob", f"grep -rli --include='*.py' 'keyblob' {NB} 2>/dev/null | head -30"),
    ("bitstreams", f"find {NB} -name '*.bit' 2>/dev/null | head -20"),
    ("md5 of the ciphertext / keyblob", f"find {NB} \\( -name '*_encrypted.bin' -o -name '*_keyblob.bin' \\) "
                                        "-exec md5sum {} + 2>/dev/null"),
]

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="read-only list of what is on the board")
    ap.add_argument("--port", default="/dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--user", default="xilinx")
    ap.add_argument("--password", default="xilinx")
    a = ap.parse_args()
    b = uart_link.Board(a.port, a.baud, a.user, a.password).ensure_shell()
    for title, cmd in STEPS:
        out = b.command_marker(cmd + "; printf '@@%s@@\\n' STEP", "@@STEP@@", timeout=60)
        print("=== " + title + "\n" + out.replace("@@STEP@@", "").replace(uart_link.PROMPT, "").strip() + "\n", flush=True)
