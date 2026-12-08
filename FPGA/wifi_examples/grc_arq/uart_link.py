# ==============================================================================
# FILE        : uart_link.py
# RUN WHERE   : the laptop (Ubuntu/Windows/macOS), Python 3 + pyserial
#                 pip install pyserial
# PURPOSE     : Talk to the ZC702 over the micro-USB serial console (UART) when
#               the laptop has no second network link. Commands:
#
#   run   "<command>"        run a command on the board and show its output
#   pull  FILE [FILE ...]    copy files from the board to the laptop
#   push  FILE [FILE ...]    copy files from the laptop to the board
#   sendphoto                ONE command: encrypt on the board, pull the ciphertext
#                            to the GNU Radio folder, then start the transmitter
#   receive                  RECEIVER side: watch the GNU Radio output folder; for each
#                            new encrypted photo send it to the board (as
#                            latent_encrypted.bin), run the decrypt script, repeat
#
# Examples (Ubuntu, board console at /dev/ttyUSB0):
#   python3 uart_link.py run  "sudo -i python3 /home/xilinx/jupyter_notebooks/pynq_pl_encrypt_sha_test.py"
#   python3 uart_link.py pull /home/xilinx/jupyter_notebooks/latent_encrypted.bin \
#                             /home/xilinx/jupyter_notebooks/latent_keyblob.bin --out received
#   python3 uart_link.py push received/latent_encrypted.bin received/latent_keyblob.bin \
#                             --dest /home/xilinx/jupyter_notebooks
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
# RECEIVER FLOW (laptop on the receiver side, board = decrypt design):
#   python3 uart_link.py --port COM5 receive --keyblob path/to/latent_keyblob.bin
#   Start the GNU Radio receiver as usual. Each new, complete file in the watch folder
#   (default /home/ahmed/Graduation Project 2/wifi_examples/grc_secure/received) is sent
#   to /home/xilinx/jupyter_notebooks/ai/latent_encrypted.bin, then
#   pynq_pl_decrypt_dma_digital_sig.py runs on the board. A damaged reception is
#   caught by the board (ciphertext tag), nothing is decrypted from bad data.
#   Add --once to stop after one photo, --pull-result DIR to bring the decoded image back.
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
            if use_sudo:
                # base64 reads a FILE, so sudo's stdin is free for the password
                write = as_root(f"sh -c \"base64 -d /tmp/uart_in.b64 > '{dest}'\"", self.password)
                write += f"; sha256sum '{dest}'; rm -f /tmp/uart_in.b64"
            else:
                write = (f"base64 -d /tmp/uart_in.b64 > '{dest}' && sha256sum '{dest}'; "
                         "rm -f /tmp/uart_in.b64")
            out = self.command(write, timeout=60)
            sums = re.findall(r'^([0-9a-f]{64})\s', out, re.M)
            if sums and sums[-1] == want:
                print(f"  {name}: {len(data)} bytes, SHA-256 OK, {time.time() - t0:.1f} s "
                      f"-> {dest}")
                return True
            print(f"  {name}: check failed (attempt {attempt}/{retries}): "
                  f"{out.strip()[-200:]!r}")
        print(f"  {name}: FAILED after {retries} attempts (permission denied? try --sudo)")
        return False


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
    if not a.no_keyblob and not a.no_bundle:
        kb_file = os.path.join(kb_dir, os.path.basename(remote_kb))
        with open(ct_path, 'rb') as f1, open(kb_file, 'rb') as f2:
            ct_bytes, kb_bytes = f1.read(), f2.read()
        with open(ct_path, 'wb') as f:
            f.write(make_bundle(ct_bytes, kb_bytes))
        print(f"  keyblob ({len(kb_bytes)} bytes) added to the file to transmit "
              f"({os.path.getsize(ct_path)} bytes in total)")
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


BUNDLE_MAGIC = b'PQBNDL01'


def make_bundle(ct, kb):
    """one file = ciphertext + keyblob + 4-byte keyblob length + magic.
    The keyblob is sealed and signed (the seeds in it are encrypted for the receiver),
    so sending it with the photo is safe."""
    return ct + kb + len(kb).to_bytes(4, 'big') + BUNDLE_MAGIC


def split_bundle(data):
    """return (ct, kb); kb is None when `data` is a plain ciphertext (no bundle)."""
    if len(data) > 12 and data.endswith(BUNDLE_MAGIC):
        n = int.from_bytes(data[-12:-8], 'big')
        if 0 < n <= len(data) - 12:
            return data[:len(data) - 12 - n], data[len(data) - 12 - n:len(data) - 12]
    return data, None


def _is_key_material(name):
    low = name.lower()
    return 'seed' in low or low.endswith('.key')


def _stable_file(path, settle, poll, want_size):
    """True when the file has stopped growing for `settle` seconds. If `want_size`
    is set, also waits (up to 3x settle more) for that size."""
    last, since = None, time.time()
    t_end = time.time() + 600
    while time.time() < t_end:
        try:
            st = os.stat(path)
        except OSError:
            return False
        sig = (st.st_size, st.st_mtime_ns)
        if sig != last:
            last, since = sig, time.time()
        elif time.time() - since >= settle:
            return True
        time.sleep(poll)
    return False


def receive_loop(a, make_board, max_events=None):
    """Watch a.watch. For every new ciphertext: push it to the board (renamed),
    optionally push the keyblob, run the decrypt script, report, and wait again."""
    import fnmatch
    import shutil
    import tempfile
    seen = {}
    def snapshot():
        out = {}
        for n in os.listdir(a.watch):
            full = os.path.join(a.watch, n)
            if (os.path.isfile(full) and fnmatch.fnmatchcase(n.lower(), a.pattern.lower())
                    and not n.startswith('.') and not n.endswith(('.tmp', '.part', '~'))):
                st = os.stat(full)
                out[n] = (st.st_size, st.st_mtime_ns)
        return out
    if not os.path.isdir(a.watch):
        print(f"STOPPED: watch folder not found: {a.watch}")
        return 1
    if not a.include_existing:
        seen = snapshot()
    print(f"Watching {a.watch}  (pattern {a.pattern}); waiting for an encrypted photo ... "
          "Ctrl-C to stop.")
    events = 0
    while True:
        for n, sig in sorted(snapshot().items()):
            if seen.get(n) == sig:
                continue
            full = os.path.join(a.watch, n)
            if _is_key_material(n):
                print(f"  ignoring {n}: key material is never sent")
                seen[n] = sig
                continue
            print(f"\n[new file] {n} ({sig[0]} bytes) -- waiting until it is complete")
            if not _stable_file(full, a.settle, a.poll, a.size):
                continue                      # changed again or vanished; try next loop
            size = os.path.getsize(full)
            seen[n] = (size, os.stat(full).st_mtime_ns)
            if a.size:
                with open(full, 'rb') as f:
                    ct_part, kb_part = split_bundle(f.read())
                if len(ct_part) != a.size:
                    print(f"  SKIPPED: {n} is {size} bytes, expected {a.size} "
                          "(or the ciphertext plus keyblob). "
                          "(A damaged or partial reception? Use --size 0 to accept any size.)")
                    continue
            events += 1
            handle_photo(full, a, make_board)
            if a.once or (max_events and events >= max_events):
                return 0
        time.sleep(a.poll)


def handle_photo(local_ct, a, make_board):
    import shutil
    import tempfile
    print("[1/3] connecting to the board")
    b = make_board()
    try:
        tmp = tempfile.mkdtemp(prefix='uart_rx_')
        staged = os.path.join(tmp, a.remote_name)       # the name the board script expects
        with open(local_ct, 'rb') as f:
            ct_data, kb_data = split_bundle(f.read())
        with open(staged, 'wb') as f:
            f.write(ct_data)
        print(f"[2/3] sending {os.path.basename(local_ct)} to the board as "
              f"{a.remote_dir.rstrip('/')}/{a.remote_name}")
        if not b.push_one(staged, a.remote_dir, True):
            print("STOPPED: could not send the ciphertext to the board.")
            return False
        if kb_data is not None:
            kb = os.path.join(tmp, a.remote_keyblob_name)
            with open(kb, 'wb') as f:
                f.write(kb_data)
            print(f"  keyblob found inside the received file ({len(kb_data)} bytes)")
            if not b.push_one(kb, a.remote_dir, True):
                print("STOPPED: could not send the keyblob to the board.")
                return False
        elif a.keyblob:
            if _is_key_material(os.path.basename(a.keyblob)):
                print("STOPPED: refusing to send seed/.key files.")
                return False
            kb = os.path.join(tmp, a.remote_keyblob_name)
            shutil.copyfile(a.keyblob, kb)
            if not b.push_one(kb, a.remote_dir, True):
                print("STOPPED: could not send the keyblob to the board.")
                return False
        else:
            print("  (no keyblob in the file and no --keyblob given: the board must already "
                  "have the matching keyblob)")
        print(f"[3/3] running on the board: {a.board_script}")
        rc, text = b.run_capture(as_root(f"python3 '{a.board_script}'", b.password,
                                         login_shell=True), a.timeout)
        ok = rc == 0 and 'RESULT: PASS' in text
        print("\n==> DECRYPTION " + ("OK" if ok else "FAILED (see the board output above)"))
        if ok and a.pull_result:
            b.pull_one(a.remote_result, a.pull_result)
        return ok
    finally:
        try:
            b.ser.close()
        except Exception:
            pass


def add_receive_parser(sub):
    p = sub.add_parser('receive', help="watch a folder; send each new photo to the board and decrypt it")
    p.add_argument('--watch', default='/home/ahmed/Graduation Project 2/wifi_examples/grc_arq/received/',
                   help="folder where the GNU Radio receiver writes the encrypted photo")
    p.add_argument('--pattern', default='*.bin', help="file name pattern to react to (default: only .bin files)")
    p.add_argument('--remote-dir', default='/home/xilinx/jupyter_notebooks/ai')
    p.add_argument('--remote-name', default='latent_encrypted.bin',
                   help="name the file gets on the board")
    p.add_argument('--keyblob', default=None, help="keyblob file to send with each photo (optional)")
    p.add_argument('--remote-keyblob-name', default='latent_keyblob.bin')
    p.add_argument('--board-script',
                   default='/home/xilinx/jupyter_notebooks/pynq_pl_decrypt_dma_digital_sig.py')
    p.add_argument('--size', type=int, default=CT_SIZE,
                   help="expected ciphertext size in bytes (default 37632; 0 = any)")
    p.add_argument('--settle', type=float, default=3.0,
                   help="seconds the file must stay unchanged before it counts as received")
    p.add_argument('--poll', type=float, default=1.0)
    p.add_argument('--once', action='store_true', help="handle one photo, then exit")
    p.add_argument('--include-existing', action='store_true',
                   help="also handle files already in the folder when the script starts")
    p.add_argument('--pull-result', default=None, metavar='DIR',
                   help="after a successful decrypt, copy the reconstructed image to DIR")
    p.add_argument('--remote-result', default='/home/xilinx/jupyter_notebooks/ai/reconstructed.png')
    p.add_argument('--timeout', type=int, default=900, help="board script time limit (s)")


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
    p.add_argument('--no-bundle', action='store_true',
                   help="do not add the keyblob to the transmitted file (send the ciphertext alone)")
    p.add_argument('--tx-script', default='wifi_tx.py')
    p.add_argument('--tx-name', default=None,
                   help="rename the pulled ciphertext to this name before transmitting")
    p.add_argument('--python', default='python3', help="python used to start the transmitter")
    p.add_argument('--timeout', type=int, default=900, help="board script time limit (s)")
    add_receive_parser(sub)
    a = ap.parse_args()

    if a.cmd == 'receive':
        try:
            sys.exit(receive_loop(a, lambda: Board(a.port, a.baud, a.user, a.password).ensure_shell()))
        except KeyboardInterrupt:
            print("\nstopped.")
            return

    b = Board(a.port, a.baud, a.user, a.password).ensure_shell()
    if a.cmd == 'run':
        sys.exit(0 if b.run(a.command, a.timeout) == 0 else 1)
    elif a.cmd == 'sendphoto':
        sys.exit(send_photo(b, a))
    elif a.cmd == 'pull':
        ok = [b.pull_one(f, a.out) for f in a.files]
    else:
        ok = [b.push_one(f, a.dest, a.sudo) for f in a.files]
    print("ALL FILES OK" if all(ok) else "SOME FILES FAILED")
    sys.exit(0 if all(ok) else 1)


if __name__ == '__main__':
    main()
