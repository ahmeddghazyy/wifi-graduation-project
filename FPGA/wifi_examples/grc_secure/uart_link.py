# ==============================================================================
# FILE        : uart_link.py
# RUN WHERE   : the laptop (Ubuntu/Windows/macOS), Python 3 + pyserial
#                 pip install pyserial
# PURPOSE     : Talk to the ZC702 over the micro-USB serial console (UART) when
#               the laptop has no second network link. Three commands:
#
#   run   "<command>"        run a command on the board and show its output
#   pull  FILE [FILE ...]    copy files from the board to the laptop
#                            (add --gnuradio to hand the encrypted file to GNU Radio)
#   push  FILE [FILE ...]    copy files from the laptop to the board
#   send  FILE               send a file already on the laptop to GNU Radio
#   sendphoto                ONE command: encrypt on the board, pull the ciphertext
#                            to the GNU Radio folder, then start the transmitter
#
# Examples (Ubuntu, board console at /dev/ttyUSB0):
#   python3 uart_link.py run  "sudo -i python3 /home/xilinx/jupyter_notebooks/pynq_pl_encrypt_sha_test.py"
#   python3 uart_link.py pull /home/xilinx/jupyter_notebooks/latent_encrypted.bin \
#                             /home/xilinx/jupyter_notebooks/latent_keyblob.bin --out received
#   python3 uart_link.py push received/latent_encrypted.bin received/latent_keyblob.bin \
#                             --dest /home/xilinx/jupyter_notebooks
#
#   Pull and then give the encrypted file to the GNU Radio flowgraph that listens
#   on port 52002 (start the flowgraph FIRST):
#   python3 uart_link.py pull /home/xilinx/jupyter_notebooks/latent_encrypted.bin \
#                             /home/xilinx/jupyter_notebooks/latent_keyblob.bin \
#                             --out received --gnuradio 52002
#   Only the *_encrypted.bin file is sent to GNU Radio. The seeds file is the KEY
#   and is never sent (the script refuses to).
#   The raw file bytes are sent. Use --gr-proto udp if your flowgraph has a UDP
#   source instead of a TCP source.
#
# ONE-COMMAND FLOW (encrypt on the board -> pull -> transmit):
#   python3 uart_link.py sendphoto
#   Defaults (change them with the options shown by  sendphoto --help):
#     board script : /home/xilinx/jupyter_notebooks/pynq_pl_encrypt_sha_dma_digital_sig.py
#     ciphertext   : /home/xilinx/jupyter_notebooks/ai/latent_encrypted.bin
#                    -> pulled to /home/youssef_shebl/grc_5ghz/latent_encrypted.bin
#     keyblob      : /home/xilinx/jupyter_notebooks/ai/latent_keyblob.bin
#                    -> pulled to /home/youssef_shebl/grc_5ghz/keyblob/ (NOT in the radio
#                       folder; it is the protected key package for the receiver)
#     transmitter  : wifi_tx.py, started inside /home/youssef_shebl/grc_5ghz
#   It stops before transmitting if the board run failed, the ciphertext is missing,
#   has the wrong size, or fails the SHA-256 check. Old files on the board are
#   deleted first, so an old ciphertext can never be sent by mistake.
#   Seeds and .key files are never pulled or sent.
#
# HOW IT WORKS
#   The board's serial console is a normal Linux shell. This script logs in,
#   then types ordinary commands. Files travel as base64 text (4 bytes become
#   5.33 characters, so 37,632 bytes take about 4.5 s at 115200 baud) and every
#   file is checked with SHA-256 on both sides. A file that does not match is
#   retried (3 times), never silently accepted.
#
# NOTES
#   * Close any other program that uses the serial port (screen, minicom,
#     PuTTY, Jupyter serial terminals) before running this.
#   * Ubuntu: you must be in the 'dialout' group to open /dev/ttyUSB0:
#         sudo usermod -aG dialout $USER     (then log out and in again)
#   * Do not run two commands at once on the same port.
# ==============================================================================

import argparse
import base64
import hashlib
import os
import re
import sys
import time

import socket

import serial

PROMPT = 'PYNQ_READY> '
ANSI = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]')   # terminal escape codes
B64_LINE = re.compile(r'^[A-Za-z0-9+/]+={0,2}$')


class Board:
    def __init__(self, port, baud, user, password):
        self.ser = serial.Serial(port, baud, timeout=0.2)
        self.user, self.password = user, password

    # ── low level ───────────────────────────────────────────────────────────
    def _read_until(self, ends, timeout, echo=False):
        """Read until the text ends with one of `ends`; return all text."""
        buf, t_end = '', time.time() + timeout
        while time.time() < t_end:
            chunk = self.ser.read(4096)
            if chunk:
                text = chunk.decode('utf-8', 'replace')
                buf += text
                if echo:
                    sys.stdout.write(text.replace('\r\n', '\n'))
                    sys.stdout.flush()
                clean = ANSI.sub('', buf)
                if any(clean.endswith(e) for e in ends):
                    return clean
        raise TimeoutError(f"no response from the board in {timeout:.0f} s; last text: "
                           f"{buf[-200:]!r}")

    def ensure_shell(self):
        """Log in if needed, then switch to a fixed prompt and no echo."""
        self.ser.reset_input_buffer()
        deadline, tries = time.time() + 60, 0
        while time.time() < deadline:
            self.ser.write(b'\r\n')
            time.sleep(0.6)
            txt = self.ser.read(8192).decode('utf-8', 'replace')
            tail = txt.rstrip()[-80:]
            if tail.endswith('login:'):
                tries += 1
                if tries > 3:
                    raise RuntimeError("login keeps failing: check --user / --password")
                self.ser.write((self.user + '\r\n').encode())
                self._read_until(('Password:', 'password:'), 10)
                self.ser.write((self.password + '\r\n').encode())
                time.sleep(1.5)
                continue
            if PROMPT.strip() in txt or txt.rstrip().endswith(('$', '#')):
                break
        else:
            raise TimeoutError("could not reach a shell prompt on the board "
                               "(is it booted? is another program using the port?)")
        # PS1 is built from two quoted pieces so the typed command itself does
        # not contain the prompt text.
        self.ser.write(b"stty -echo; bind 'set enable-bracketed-paste off' 2>/dev/null; "
                       b"PS1='PYNQ_READY''> '\r\n")
        self._read_until((PROMPT,), 10)
        time.sleep(1.0)
        self.resync()          # drop prompts that queued up while logging in
        return self

    def resync(self):
        """Get back to a clean prompt (stops a stuck `cat`, drops stale output)."""
        self.ser.write(b'\x03\n')
        time.sleep(0.5)
        self.ser.reset_input_buffer()
        self.ser.write(b'\n')
        self._read_until((PROMPT,), 15)

    def command(self, cmd, timeout=60, echo=False):
        """Run one shell command; return its output text (without the prompt)."""
        self.ser.write(cmd.encode() + b'\r\n')
        out = self._read_until((PROMPT,), timeout, echo=echo)
        return out[:-len(PROMPT)].replace('\r\n', '\n').replace('\r', '\n')

    def command_marker(self, cmd, marker, timeout=60, echo=False):
        """Run `cmd` and read until its OWN end marker (regex `marker`) has arrived.
        A stray prompt left over from an earlier command can therefore never be
        mistaken for the end of this one. Returns the text received."""
        self.resync()
        self.ser.write(cmd.encode() + b'\r\n')
        t_end, text = time.time() + timeout, ''
        while True:
            left = t_end - time.time()
            if left <= 0:
                raise TimeoutError(f"no end marker from the board in {timeout:.0f} s; "
                                   f"last text: {text[-200:]!r}")
            text += self._read_until((PROMPT,), left, echo=echo).replace('\r\n', '\n')
            if re.search(marker, text):
                # the prompt after the marker may still be on its way
                return text

    # ── commands ────────────────────────────────────────────────────────────
    def run(self, cmd, timeout):
        out = self.command(f"{cmd}; printf '@@%s@@%s\\n' RC $?", timeout, echo=True)
        m = re.findall(r'@@RC@@(\d+)', out)
        rc = int(m[-1]) if m else -1
        print(f"\n[board command finished, exit code {rc}]")
        return rc

    def run_capture(self, cmd, timeout):
        """Like run(), but also returns the board's output text: (rc, text)."""
        out = self.command_marker(f"{cmd}; printf '@@%s@@%s\\n' RC $?",
                                  r'@@RC@@\d+', timeout, echo=True)
        m = re.findall(r'@@RC@@(\d+)', out)
        rc = int(m[-1]) if m else -1
        print(f"\n[board command finished, exit code {rc}]")
        return rc, out

    def pull_one(self, remote, out_dir, retries=3):
        name = os.path.basename(remote)
        for attempt in range(1, retries + 1):
            t0 = time.time()
            out = self.command(
                f"f='{remote}'; printf '@@%s@@\\n' BEGIN; base64 \"$f\"; "
                f"printf '@@%s@@\\n' END; sha256sum \"$f\"",
                timeout=600)
            lines = out.split('\n')
            try:
                i0 = max(i for i, l in enumerate(lines) if l.strip() == '@@BEGIN@@')
                i1 = max(i for i, l in enumerate(lines) if l.strip() == '@@END@@')
            except ValueError:
                print(f"  {name}: no data came back (attempt {attempt}/{retries})")
                continue
            body = [l.strip() for l in lines[i0 + 1:i1] if B64_LINE.match(l.strip())]
            sums = [l.split()[0] for l in lines[i1 + 1:]
                    if re.match(r'^[0-9a-f]{64}\s', l.strip())]
            if not sums:
                print(f"  {name}: board could not read the file (missing? wrong path?)")
                return False
            try:
                data = base64.b64decode(''.join(body), validate=True)
            except Exception as e:
                print(f"  {name}: bad base64 (attempt {attempt}/{retries}): {e}")
                continue
            if hashlib.sha256(data).hexdigest() != sums[-1]:
                print(f"  {name}: SHA-256 mismatch (attempt {attempt}/{retries}), retrying")
                continue
            os.makedirs(out_dir, exist_ok=True)
            with open(os.path.join(out_dir, name), 'wb') as f:
                f.write(data)
            print(f"  {name}: {len(data)} bytes, SHA-256 OK, {time.time() - t0:.1f} s "
                  f"-> {os.path.join(out_dir, name)}")
            return True
        print(f"  {name}: FAILED after {retries} attempts")
        return False

    def push_one(self, local, dest_dir, use_sudo, retries=3):
        name = os.path.basename(local)
        data = open(local, 'rb').read()
        want = hashlib.sha256(data).hexdigest()
        b64 = base64.b64encode(data).decode()
        lines = [b64[i:i + 76] for i in range(0, len(b64), 76)]
        dest = f"{dest_dir.rstrip('/')}/{name}"
        s = 'sudo ' if use_sudo else ''
        for attempt in range(1, retries + 1):
            t0 = time.time()
            self.resync()
            # `cat` reads straight from the terminal, line by line; Ctrl-D ends it.
            # Small chunks with a short pause: the terminal input buffer holds
            # only 4 KB, so the board must be allowed to drain it.
            self.ser.write(b"cat > /tmp/uart_in.b64\n")
            time.sleep(0.3)
            for k in range(0, len(lines), 16):
                self.ser.write(('\n'.join(lines[k:k + 16]) + '\n').encode())
                self.ser.flush()
                time.sleep(0.05)
            self.ser.write(b'\x04')
            try:
                self._read_until((PROMPT,), 60)
            except TimeoutError:
                print(f"  {name}: board did not finish reading (attempt {attempt}/{retries})")
                continue
            out = self.command(
                f"base64 -d /tmp/uart_in.b64 | {s}tee '{dest}' > /dev/null && "
                f"{s}sha256sum '{dest}'; rm -f /tmp/uart_in.b64", timeout=60)
            sums = re.findall(r'^([0-9a-f]{64})\s', out, re.M)
            if sums and sums[-1] == want:
                print(f"  {name}: {len(data)} bytes, SHA-256 OK, {time.time() - t0:.1f} s "
                      f"-> {dest}")
                return True
            print(f"  {name}: check failed (attempt {attempt}/{retries}): "
                  f"{out.strip()[-200:]!r}")
        print(f"  {name}: FAILED after {retries} attempts (permission denied? try --sudo)")
        return False


def send_to_gnuradio(path, host, port, proto, chunk=1024, wait=30):
    """Send the raw bytes of `path` to GNU Radio listening on host:port.
    TCP: connect (retrying up to `wait` s, the flowgraph must be running), send
    everything, close. UDP: send in `chunk`-byte datagrams."""
    name = os.path.basename(path).lower()
    if 'seed' in name or 'keyblob' in name or name.endswith('.key'):
        raise ValueError(f"refusing to send {name}: key material must not go to the "
                         "radio chain (only the *_encrypted.bin file goes there)")
    data = open(path, 'rb').read()
    if proto == 'tcp':
        t_end = time.time() + wait
        while True:
            try:
                s = socket.create_connection((host, port), timeout=5)
                break
            except OSError as e:
                if time.time() > t_end:
                    raise ConnectionError(
                        f"nothing is listening on {host}:{port} ({e}). Start the "
                        "GNU Radio flowgraph first.")
                time.sleep(1)
        with s:
            s.sendall(data)
            s.shutdown(socket.SHUT_WR)
            time.sleep(0.5)
    else:
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        with u:
            for i in range(0, len(data), chunk):
                u.sendto(data[i:i + chunk], (host, port))
                time.sleep(0.002)
    print(f"  sent {len(data)} bytes of {os.path.basename(path)} to GNU Radio "
          f"({proto.upper()} {host}:{port})")


CT_SIZE = 112 * 112 * 3          # 37,632 bytes: the latent map


def as_root(cmd, password, login_shell=False):
    """Shell text that runs `cmd` as root on the board without waiting at a sudo
    password prompt: root already -> run directly; otherwise sudo reads the board
    password (--password, default 'xilinx') from a pipe."""
    import shlex
    sudo = "sudo -S -p '' " + ("-i " if login_shell else "")
    return (f"if [ \"$(id -u)\" -eq 0 ]; then {cmd}; "
            f"else printf '%s\\n' {shlex.quote(password)} | {sudo}{cmd}; fi")


def send_photo(b, a):
    """encrypt on the board -> pull ciphertext (+ keyblob) -> run the transmitter."""
    import subprocess
    remote_ct, remote_kb = a.remote_ct, a.remote_keyblob
    for r in (remote_ct, remote_kb):
        low = os.path.basename(r).lower()
        if 'seed' in low or low.endswith('.key'):
            raise ValueError(f"refusing to pull {low}: seeds and .key files never leave the board")

    print("\n[1/4] deleting old ciphertext/keyblob on the board")
    out = b.command_marker(as_root(f"rm -f '{remote_ct}' '{remote_kb}'", a.password)
                           + f"; ls '{remote_ct}' '{remote_kb}' 2>/dev/null; printf '@@%s@@\\n' CLEAN",
                           '@@CLEAN@@', timeout=30)
    if 'latent_' in out.split('@@CLEAN@@')[0] or 'sorry' in out.lower():
        print("STOPPED: could not delete the old files on the board (wrong --password?): "
              + out.strip()[-200:])
        return 1

    print(f"\n[2/4] running on the board: {a.board_script}")
    rc, text = b.run_capture(as_root(f"python3 '{a.board_script}'", a.password, login_shell=True),
                             a.timeout)
    if rc != 0:
        print("STOPPED: the board script failed (exit code %d). Nothing was pulled or sent." % rc)
        return 1
    if 'RESULT: PASS' not in text:
        print("STOPPED: the board script did not print 'RESULT: PASS'. Nothing was pulled or sent.")
        return 1

    print("\n[3/4] pulling the files")
    os.makedirs(a.out, exist_ok=True)
    ok = b.pull_one(remote_ct, a.out)
    ct_path = os.path.join(a.out, os.path.basename(remote_ct))
    if ok and os.path.getsize(ct_path) != CT_SIZE:
        print(f"STOPPED: {ct_path} is {os.path.getsize(ct_path)} bytes, expected {CT_SIZE}.")
        return 1
    if not ok:
        print("STOPPED: the ciphertext could not be pulled.")
        return 1
    if not a.no_keyblob:
        kb_dir = a.keyblob_out or os.path.join(a.out, 'keyblob')
        if not b.pull_one(remote_kb, kb_dir):
            print("STOPPED: the keyblob could not be pulled (the receiver could not "
                  "decrypt without it). Use --no-keyblob to skip it.")
            return 1
    if a.tx_name:
        new = os.path.join(a.out, a.tx_name)
        os.replace(ct_path, new)
        print(f"  renamed to {new} for the transmitter")

    tx = a.tx_script if os.path.isabs(a.tx_script) else os.path.join(a.out, a.tx_script)
    print(f"\n[4/4] starting the transmitter: {a.python} {tx}   (in {a.out})")
    if not os.path.isfile(tx):
        print(f"STOPPED: transmitter not found: {tx}  (use --tx-script)")
        return 1
    return subprocess.call([a.python, tx], cwd=a.out)


def add_gr_options(p, default_port):
    p.add_argument('--gnuradio', type=int, nargs='?', const=52002, default=default_port,
                   metavar='PORT', help="GNU Radio port (default 52002)")
    p.add_argument('--gr-host', default='127.0.0.1')
    p.add_argument('--gr-proto', choices=['tcp', 'udp'], default='tcp')


def main():
    ap = argparse.ArgumentParser(description="ZC702 serial-console file/command link")
    ap.add_argument('--port', default='/dev/ttyUSB0', help="serial port (Windows: COM5)")
    ap.add_argument('--baud', type=int, default=115200)
    ap.add_argument('--user', default='xilinx')
    ap.add_argument('--password', default='xilinx')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('run');  p.add_argument('command')
    p.add_argument('--timeout', type=int, default=900)
    p = sub.add_parser('pull'); p.add_argument('files', nargs='+')
    p.add_argument('--out', default='received')
    add_gr_options(p, None)
    p.add_argument('--gr-file', default=None,
                   help="which pulled file to send (default: the *_encrypted.bin one)")
    p = sub.add_parser('push'); p.add_argument('files', nargs='+')
    p.add_argument('--dest', default='/home/xilinx/jupyter_notebooks')
    p.add_argument('--sudo', action='store_true',
                   help="write the files with sudo (if they are owned by root)")
    p = sub.add_parser('sendphoto', help="encrypt on the board, pull, then run the transmitter")
    p.add_argument('--board-script',
                   default='/home/xilinx/jupyter_notebooks/pynq_pl_encrypt_sha_dma_digital_sig.py')
    p.add_argument('--remote-ct', default='/home/xilinx/jupyter_notebooks/ai/latent_encrypted.bin')
    p.add_argument('--remote-keyblob', default='/home/xilinx/jupyter_notebooks/ai/latent_keyblob.bin')
    p.add_argument('--out', default='/home/youssef_shebl/grc_5ghz',
                   help="folder for the ciphertext; the transmitter runs here")
    p.add_argument('--keyblob-out', default=None, help="folder for the keyblob (default: OUT/keyblob)")
    p.add_argument('--no-keyblob', action='store_true', help="do not pull the keyblob")
    p.add_argument('--tx-script', default='wifi_tx.py')
    p.add_argument('--tx-name', default=None,
                   help="rename the pulled ciphertext to this name before transmitting")
    p.add_argument('--python', default='python3', help="python used to start the transmitter")
    p.add_argument('--timeout', type=int, default=900, help="board script time limit (s)")
    p = sub.add_parser('send'); p.add_argument('file')
    add_gr_options(p, 52002)
    a = ap.parse_args()

    if a.cmd == 'send':
        send_to_gnuradio(a.file, a.gr_host, a.gnuradio, a.gr_proto)
        return

    b = Board(a.port, a.baud, a.user, a.password).ensure_shell()
    if a.cmd == 'run':
        sys.exit(0 if b.run(a.command, a.timeout) == 0 else 1)
    elif a.cmd == 'sendphoto':
        sys.exit(send_photo(b, a))
    elif a.cmd == 'pull':
        ok = [b.pull_one(f, a.out) for f in a.files]
        if a.gnuradio:
            target = a.gr_file or next((os.path.basename(f) for f in a.files
                                        if f.endswith('_encrypted.bin')), None)
            if not target:
                print("  GNU Radio: no *_encrypted.bin among the files; use --gr-file")
                ok.append(False)
            elif not os.path.isfile(os.path.join(a.out, target)) or not all(ok):
                print("  GNU Radio: not sent, because the pull did not succeed")
                ok.append(False)
            else:
                send_to_gnuradio(os.path.join(a.out, target), a.gr_host,
                                 a.gnuradio, a.gr_proto)
    else:
        ok = [b.push_one(f, a.dest, a.sudo) for f in a.files]
    print("ALL FILES OK" if all(ok) else "SOME FILES FAILED")
    sys.exit(0 if all(ok) else 1)


if __name__ == '__main__':
    main()
