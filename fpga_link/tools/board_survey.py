"""Read-only survey of a PYNQ board over UART (uses grc_secure/uart_link.py unchanged). Writes nothing on the board."""
import sys
sys.path.insert(0, "/home/ahmed/Graduation Project 2/wifi_examples/grc_secure")
import uart_link
port = sys.argv[1]
NB, T = "/home/xilinx/jupyter_notebooks", "/opt/jammy/root/tests"
STEPS = [
 ("board", "hostname; whoami; uname -m; date; python3 --version; ip -br addr | grep -v '^lo'; df -h / | tail -1; free -m | sed -n 2p"),
 ("tests folder", f"ls -la --time-style=long-iso {T} 2>&1 | cut -c1-140"),
 ("notebooks", f"ls -la --time-style=long-iso {NB} 2>&1 | cut -c1-140"),
 ("where the project files are", f"find / -xdev \\( -name 'arq*.py' -o -name 'rx_trigger.py' -o -name 'radio.py' -o -name 'sys_stage5.bit' -o -name 'pynq_common.py' -o -name 'ow_*_headless*' \\) -not -path '*/.ipynb_checkpoints/*' -printf '%TY-%Tm-%Td %TH:%TM %8s %p\\n' 2>/dev/null | sort | head -60"),
 ("md5", f"md5sum {T}/*.py {NB}/*.py 2>/dev/null | head -60"),
 ("ai / crypto", f"ls -la --time-style=long-iso {NB}/ai 2>&1 | cut -c1-140 | head -60"),
 ("jammy", "ls /opt/jammy 2>&1 | head -30; mount | grep jammy | head; ls /opt/jammy/usr/bin/python3* 2>&1 | head -3"),
 ("running", "ps -eo pid,etime,cmd | grep -E 'python|gnuradio|uhd' | grep -v grep | head -10"),
]
b = uart_link.Board(port, 115200, "xilinx", "xilinx").ensure_shell()
for title, cmd in STEPS:
    out = b.command_marker(cmd + "; printf '@@%s@@\\n' STEP", "@@STEP@@", timeout=90)
    print("=== " + title + "\n" + out.replace("@@STEP@@", "").replace(uart_link.PROMPT, "").strip() + "\n", flush=True)
