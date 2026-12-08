#!/usr/bin/env python3
"""RX laptop: GRC receives -> this program -> ZC702 (FPGA decryption + AI decoder) -> image back to GRC.

  python3 rx_fpga_receive.py                                 whole system (do NOT use sudo)
  python3 rx_fpga_receive.py --file received/X_encrypted.bin  only decrypt a file that already arrived, no radio

uart_link.py and gp2_link.py are used as they are. The keyblob comes from keyblob/latent_keyblob.bin, or
over the air if the TX sends it (before the ciphertext). The board accepts every package only once, so every
run needs a NEW encryption on the TX. Nothing secret leaves the board and the seeds are not shown.
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile
import time

import gp2_link
import uart_link

HERE = os.path.dirname(os.path.abspath(__file__))
KEYBLOB = os.path.join(HERE, "keyblob", "latent_keyblob.bin")
NB = "/home/xilinx/jupyter_notebooks"
AI = NB + "/ai"
SCRIPT = NB + "/pynq_pl_decrypt_dma_digital_sig.py"
NEEDED = [NB + "/design_1_decrypt.bit", NB + "/secure_link.py", NB + "/receiver_kem.key",
          NB + "/sender_sig.pub", AI + "/run_decoder", AI + "/decoder_f32in.tflite"]
KEYBLOB_WAIT_S = 240        # GRC waits 300 s for the answer


class Refused(Exception):
    """The board checked the package and did not accept it."""


def say(text):
    print("RX FPGA: " + text, flush=True)


def open_board(a):
    return uart_link.Board(a.port, a.baud, a.user, a.password).ensure_shell()


def shell(b, cmd, timeout=60):
    """Runs cmd on the board, returns (exit code, output)."""
    out = b.command_marker(cmd + "; printf '@@%s@@%s\\n' RC $?", r"@@RC@@\d+", timeout=timeout)
    rc = int(re.findall(r"@@RC@@(\d+)", out)[-1])
    return rc, out.split("@@RC@@")[0].replace(uart_link.PROMPT, "")


def root(b, a, cmd, timeout=60):
    return shell(b, uart_link.as_root("sh -c '%s'" % cmd, a.password), timeout)


def check_board(a):
    b = open_board(a)
    try:
        for f in NEEDED + [a.board_script]:
            if shell(b, "test -f '%s'" % f)[0]:
                sys.exit("STOPPED: missing on the board: " + f)
    finally:
        b.ser.close()
    say("board ready on " + a.port)


def board_decrypt(a, ct, kb):
    """ciphertext + keyblob -> bytes of the reconstructed PNG"""
    t0 = time.time()
    b = open_board(a)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            for name, data in (("latent_encrypted.bin", ct), ("latent_keyblob.bin", kb)):
                p = os.path.join(tmp, name)
                with open(p, "wb") as f:
                    f.write(data)
                if not b.push_one(p, "/tmp", False):
                    raise RuntimeError("could not copy %s to the board" % name)
            # Old results are removed so they can never be taken for new ones. The old reference image is moved
            # away: it belongs to one test image, the SHA-256 inside the signed keyblob is the real check.
            rc, out = root(b, a, "cp /tmp/latent_encrypted.bin /tmp/latent_keyblob.bin {0}/ && "
                                 "rm -f {0}/reconstructed.png {0}/latent_decrypted.bin {0}/latent_decrypted.png && "
                                 "if [ -f {0}/latent_resized_input.png ]; then mv {0}/latent_resized_input.png "
                                 "{0}/latent_resized_input.png.reference; fi".format(AI))
            if rc:
                raise RuntimeError("could not prepare the files on the board: " + out.strip()[-200:])
            say("FPGA is decrypting (about 15 s) ...")
            rc, out = shell(b, uart_link.as_root("env PYTHONPATH=%s python3 '%s'" % (NB, a.board_script),
                                                 a.password, login_shell=True), timeout=200)
            for line in out.splitlines():
                if line.strip() and "seeds:" not in line:
                    print("   | " + line.rstrip())
            if "STOPPED:" in out:
                raise Refused(re.search(r"STOPPED: *(.*)", out).group(1))
            if rc or "RESULT: PASS" not in out:
                raise RuntimeError("the board did not print RESULT: PASS (exit code %d)" % rc)
            if "decoder done" not in out:
                raise RuntimeError("decrypted, but the AI decoder failed (see above)")
            b.resync()          # otherwise a late prompt makes the first pull attempt fail
            if not b.pull_one(AI + "/reconstructed.png", tmp):
                raise RuntimeError("decrypted, but the image could not be pulled; it is on the board: " + AI + "/reconstructed.png")
            img = open(os.path.join(tmp, "reconstructed.png"), "rb").read()
    finally:
        b.ser.close()
    if img[:8] != b"\x89PNG\r\n\x1a\n":
        raise RuntimeError("the board returned something that is not a PNG")
    say("image ready: %d bytes, %.0f s in total" % (len(img), time.time() - t0))
    return img


def read_keyblob():
    try:
        with open(KEYBLOB, "rb") as f:
            return f.read()
    except OSError:
        return None


def decrypt(a, ct, wait_s=0):
    """Tries the keyblob; if it is missing or of another run, waits for a new keyblob file."""
    end, tried, told = time.monotonic() + wait_s, None, False
    while True:
        kb = read_keyblob()
        if kb and kb[:4] == b"PQSK" and kb != tried:
            tried, told = kb, False
            try:
                return board_decrypt(a, ct, kb)
            except Refused as e:
                say("NOT DECRYPTED, the board says: %s" % e)
                if "REPLAY" in str(e):
                    raise
        if time.monotonic() > end:
            raise Refused("no matching keyblob in %s" % KEYBLOB)
        if not told:
            told = True
            say("waiting up to %d s for the keyblob of THIS run in %s" % (end - time.monotonic(), KEYBLOB))
        time.sleep(1)


def save_keyblob(kb):
    os.makedirs(os.path.dirname(KEYBLOB), exist_ok=True)
    with open(KEYBLOB + ".tmp", "wb") as f:
        f.write(kb)
    os.replace(KEYBLOB + ".tmp", KEYBLOB)
    say("keyblob received (%d bytes), waiting for the ciphertext" % len(kb))


def main():
    ap = argparse.ArgumentParser(description="receive, decrypt on the FPGA, show the image")
    ap.add_argument("--file", help="decrypt this received file only (no radio)")
    ap.add_argument("--port", default="/dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--user", default="xilinx")
    ap.add_argument("--password", default="xilinx")
    ap.add_argument("--board-script", default=SCRIPT)
    ap.add_argument("--no-grc", action="store_true", help="do not start GRC (tests)")
    a = ap.parse_args()
    if os.geteuid() == 0:
        sys.exit("STOPPED: do not use sudo (GRC would not find wifi_phy_hier).")
    if not os.access(a.port, os.R_OK | os.W_OK):
        sys.exit("STOPPED: no access to %s (board not connected, or run: sudo setfacl -m u:$USER:rw %s)" % (a.port, a.port))

    if a.file:
        img = decrypt(a, open(a.file, "rb").read())
        out = os.path.abspath(a.file).replace("_encrypted.bin", "") + "_image.png"
        with open(out, "wb") as f:
            f.write(img)
        say("saved " + out)
        subprocess.Popen(["xdg-open", out], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return

    check_board(a)
    if not a.no_grc:
        gp2_link.start_grc("wifi_rx_secure")
    for job in gp2_link.receive_from_grc():
        try:
            if job.data[:4] == b"PQSK":
                save_keyblob(job.data)
            elif len(job.data) != uart_link.CT_SIZE:
                say("ignored: %d bytes, the ciphertext has %d" % (len(job.data), uart_link.CT_SIZE))
            else:
                say("ciphertext received, %d bytes" % len(job.data))
                job.reply(decrypt(a, job.data, KEYBLOB_WAIT_S), "png")
        except Exception as e:  # noqa: BLE001 - report it and keep receiving
            say("FAILED: %s: %s (the received file is saved)" % (type(e).__name__, e))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (Refused, RuntimeError, OSError, TimeoutError) as e:
        sys.exit("STOPPED: %s" % e)
