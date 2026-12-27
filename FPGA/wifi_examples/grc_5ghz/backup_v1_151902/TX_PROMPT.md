# Task: update and run the TX side of our USRP WiFi image link

You are helping on the **TX laptop** (user `[TX laptop user]`). The RX laptop is already updated and its owner is waiting to receive. Please update one GNU Radio file here, run it, and report back. Reply to me in Egyptian Arabic, with copy-ready commands. If you cannot run commands yourself, give me one command at a time and wait for its output.

## What this is
A plain image is sent over the air, GNU Radio only. No FPGA, no encryption, no UART.
`~/grc_5ghz/wifi_tx_image.grc` -> USRP N210 at 192.168.10.101 -> air, 5180 MHz -> RX laptop.

It was slow because the Image Source block sent one 512-byte chunk every 50 ms. The update sends 1037-byte chunks every 3 ms with QPSK 1/2, 20 copies. The `pdu_length`, `interval` and `encoding` controls now drive the image sender. The frame format on the air is unchanged. It passed offline tests (MD5 match with 10% and 40% of the frames dropped). It has NOT been tested over the air yet; that is what we do now.

## Rules
- Change only `~/grc_5ghz/wifi_tx_image.grc`, and only with the script below. Do not touch `~/grc_secure`, `uart_link.py`, anything for the FPGA, or any key files.
- Never run GRC or the flowgraph with `sudo` (with sudo, HOME becomes /root and `wifi_phy_hier` is not found).
- Do not change these: freq 5180 MHz, samp_rate 10 MHz, lo_offset 0, tx_gain 0.9, amplitude 0.6, packet_pad2 100/1000.
- Do not reinstall or patch gr-ieee802-11 or UHD. Ask me before any sudo, deletion or system change.
- If something differs from what is written here, stop and show it to me. Do not guess.

## Step 1: check (read only)
```
ls -la ~/grc_5ghz && md5sum ~/grc_5ghz/input.png && pgrep -af "wifi_tx|gnuradio-companion" ; ping -c 2 192.168.10.101
```
- `input.png` must be `56c46dbae27c8f040a9cbebb2abe1787` (67476 bytes). The RX compares with this MD5. If it differs, stop and tell me.
- If a TX flowgraph or GRC is already running, ask me to close it.
- If `wifi_tx_image.grc` is missing or ping fails, stop and tell me.

## Step 2: update the file
Save this exactly as `~/grc_5ghz/tx_speedup.py`:

```python
#!/usr/bin/env python3
"""Speeds up ~/grc_5ghz/wifi_tx_image.grc in place. Makes a backup first. Safe to run again."""
import os
import shutil
import sys
import time

import yaml

GRC = os.path.expanduser(sys.argv[1] if len(sys.argv) > 1 else "~/grc_5ghz/wifi_tx_image.grc")

IMAGE_TX = '''"""Sends a file: [chunk index u16 BE][total u16 BE][data], one chunk per frame, as fast as the radio allows."""
import os
import threading
import time

import pmt
from gnuradio import gr

NDBPS = (24, 36, 48, 72, 96, 144, 192, 216)      # data bits per OFDM symbol, encodings 0..7
OVERHEAD = 4 + 24 + 4                            # our chunk header + MAC header + CRC
MIN_PAD = 18       # with fewer pad bits the RX Viterbi decoder loses good frames (measured, all 8 encodings)


def pad_bits(n, ndbps):
    return -(22 + 8 * (n + OVERHEAD)) % ndbps


def safe(n):
    return all(pad_bits(n, d) >= MIN_PAD for d in NDBPS)


def pick_chunk(wanted, size):
    """largest chunk <= wanted whose full frames and last frame both have enough pad bits"""
    top = max(64, min(int(wanted), 1496))         # 1500-byte MAC limit - 4
    for c in range(top, 63, -1):
        if (c >= size or safe(c)) and (size % c == 0 or safe(size % c)):
            return c
    return next((c for c in range(top, 63, -1) if safe(c)), top)


class blk(gr.basic_block):
    """Image source: cuts the file into chunks and sends it `repeat` times (0 = forever)"""

    def __init__(self, path="~/grc_5ghz/input.png", chunk=1040, interval_ms=3, repeat=20, start_delay=1.0,
                 encoding=2, samp_rate=10e6):
        gr.basic_block.__init__(self, name="Image Source", in_sig=None, out_sig=None)
        self.path, self.chunk, self.interval_ms = path, chunk, interval_ms
        self.repeat, self.start_delay = repeat, start_delay
        self.encoding, self.samp_rate = encoding, samp_rate
        self.message_port_register_out(pmt.intern("out"))
        self._halt = threading.Event()

    def start(self):
        self._halt.clear()
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def stop(self):
        self._halt.set()
        return True

    def gap(self, n):
        """seconds between frames: the interval, but never shorter than the frame itself"""
        d = NDBPS[int(self.encoding)]
        symbols = -(-(22 + 8 * (n + OVERHEAD)) // d)
        air = (400 + 80 * symbols + 1100) / float(self.samp_rate)      # preamble + data + packet_pad2
        return max(self.interval_ms / 1000.0, 1.1 * air + 0.0002)

    def _run(self):
        with open(os.path.expanduser(self.path), "rb") as f:
            data = f.read()
        self._halt.wait(self.start_delay)
        n = sent = 0
        t0 = nxt = time.monotonic()
        wanted = None
        while not self._halt.is_set() and (self.repeat == 0 or n < self.repeat):
            if wanted != self.chunk:             # first copy, or the slider moved
                wanted = self.chunk
                c = pick_chunk(wanted, len(data))
                total = (len(data) + c - 1) // c
                print("IMAGE TX: %d bytes, %d chunks of %d, %d copies, %.1f ms per frame, %.2f s per copy" % (
                    len(data), total, c, self.repeat, 1000 * self.gap(c), total * self.gap(c)), flush=True)
            for i in range(total):
                if self._halt.is_set():
                    return
                p = i.to_bytes(2, "big") + total.to_bytes(2, "big") + data[i * c:(i + 1) * c]
                self.message_port_pub(pmt.intern("out"), pmt.cons(pmt.PMT_NIL, pmt.init_u8vector(len(p), list(p))))
                sent += 1
                nxt = max(nxt, time.monotonic() - 0.05) + self.gap(c)
                self._halt.wait(max(0.0, nxt - time.monotonic()))
            n += 1
            if n == 1 or n % 5 == 0:
                print("IMAGE TX: copy %d finished, %d frames sent, %.2f s" % (n, sent, time.monotonic() - t0), flush=True)
        print("IMAGE TX: done in %.2f s" % (time.monotonic() - t0), flush=True)
'''

with open(GRC) as f:
    d = yaml.safe_load(f)
blocks = {b["name"]: b for b in d["blocks"]}
for n in ("image_source", "encoding", "pdu_length", "interval", "samp_rate"):
    if n not in blocks:
        sys.exit("STOPPED, nothing changed: block '%s' is not in %s" % (n, GRC))
backup = GRC + time.strftime(".backup_%Y%m%d_%H%M%S")
shutil.copy2(GRC, backup)

params = dict(path="~/grc_5ghz/input.png", chunk=1040, interval_ms=3, repeat=20, start_delay=1.0,
              encoding=2, samp_rate=10e6)
live = dict(chunk="pdu_length", interval_ms="interval", encoding="encoding", samp_rate="samp_rate")
doc = "Image source: cuts the file into chunks and sends it `repeat` times (0 = forever)"
p = blocks["image_source"]["parameters"]
p["_source_code"] = IMAGE_TX
p["_io_cache"] = repr(("Image Source", "blk", [(k, repr(v)) for k, v in params.items()], [],
                       [("out", "message", 1)], doc, sorted(live)))
p.update({k: repr(v) for k, v in params.items()})
p.update(live)
blocks["encoding"]["parameters"]["value"] = "2"
blocks["pdu_length"]["parameters"].update(value="1040", start="64", stop="1496", label="pdu_length (bytes per frame)")
blocks["interval"]["parameters"].update(value="3", start="1", label="interval (ms between frames)")
blocks["image_source"]["states"]["state"] = "enabled"
if "blocks_message_strobe_0_0" in blocks:
    blocks["blocks_message_strobe_0_0"]["states"]["state"] = "disabled"
with open(GRC, "w") as f:
    yaml.safe_dump(d, f, default_flow_style=None, sort_keys=False, width=10 ** 6)
print("OK:", GRC, "| backup:", backup)
for n in ("freq", "samp_rate", "lo_offset", "tx_gain", "encoding", "pdu_length", "interval"):
    if n in blocks:
        print("  %-10s = %s" % (n, blocks[n]["parameters"].get("value")))
```

Then run:
```
python3 ~/grc_5ghz/tx_speedup.py && md5sum ~/grc_5ghz/wifi_tx_image.grc
```
Expected: a line starting with `OK:`, then these values: freq 5180000000, samp_rate 10e6, lo_offset 0, tx_gain 0.9, encoding 2, pdu_length 1040, interval 3. If freq, samp_rate, lo_offset or tx_gain is different, tell me before transmitting.
The md5 is `1b8e8ad52dc60972ef80ed0fe0ba982c` if the old file was the original one. Another md5 only means the old file had been saved or edited in GRC here; that is fine if the values above are correct.

## Step 3: build check (no transmission)
```
mkdir -p /tmp/tx_check && grcc -o /tmp/tx_check ~/grc_5ghz/wifi_tx_image.grc && grep -n "image_source.blk" /tmp/tx_check/wifi_tx_image.py
```
The line must contain `chunk=pdu_length, interval_ms=interval, repeat=20, start_delay=1.0, encoding=encoding`. If it complains about `wifi_phy_hier`, open `~/grc_5ghz/wifi_phy_hier.grc` in GRC, press Generate (F5), then Blocks > Reload, and try again.

## Step 4: transmit (only after the RX owner says the RX is running)
```
gnuradio-companion ~/grc_5ghz/wifi_tx_image.grc
```
Press Run (F6). Expected in the GRC console:
```
IMAGE TX: 67476 bytes, 66 chunks of 1037, 20 copies, 3.0 ms per frame, 0.20 s per copy
IMAGE TX: copy 1 finished, 66 frames sent, 0.20 s
IMAGE TX: done in 3.96 s
```
About 4 to 5 seconds in total. `132 chunks` means the old file is open. "done" means the frames were queued, so wait 2 more seconds before closing the window.
To send again: stop the flowgraph and press Run again. The RX does not need a restart.

## Step 5: tests, in this order
Change one thing at a time, and go on only when the RX owner confirms `COMPLETE, MD5 MATCH`.
1. Defaults, 3 runs.
2. interval = 1 (the sender keeps its own safe minimum, about 1.9 ms for QPSK 1/2).
3. encoding QPSK 3/4 (the RX needs no change). Only if the RX reports SNR of 15 dB or more.

Set the value in the GRC variable before Run. If a test gets worse, go back to the previous values. Do not use 16QAM or 64QAM: the measured SNR (15-16 dB) is too low for them.

## Report after every run
1. All `IMAGE TX` lines.
2. How many `U` (underflow), `S` or `L` characters appeared, and any error text in full.
3. The encoding, pdu_length and interval used, and the time of the run.

If there are many `U`, do not change settings. Report it: the RX side will decide.

## To go back
Copy the `~/grc_5ghz/wifi_tx_image.grc.backup_*` file over `~/grc_5ghz/wifi_tx_image.grc`.
