# Task: install and run the TX side of our new ACK/NACK (ARQ) image link

You are helping on the **TX laptop** (user `[TX laptop user]`). The RX laptop is ready and its owner is waiting. Please install one new GNU Radio flowgraph here, run it, and report back. Reply to me in Egyptian Arabic, with copy-ready commands. If you cannot run commands yourself, give me one command at a time and wait for its output.

## What this is
A new system, in a new folder `~/grc_arq`. The working image link in `~/grc_5ghz` stays as it is: do not touch it.

The image is now sent **once**. The receiver answers, and only lost packets are sent again. We use the **Block ACK** method of the thesis we follow (X. Chen, "Coding in 802.11 WLANs", section 2.4.2): all 48 packets, then one feedback frame with one ACK/NACK bit per packet, then only the NACKed packets, until every packet is ACKed. It never gives a packet up; it stops only if the link is dead for 30 s, and then it says INCOMPLETE.
The GUI has two modes: **Block ACK** (default, sends the image by itself 1 s after Run) and **Link check** (a HELLO every 200 ms, to check both directions when something does not work).

Each laptop now transmits **and** receives on one USRP, with one antenna on TX/RX (half duplex). This laptop's USRP (192.168.10.101) has transmitted before but has not received; the RX laptop's USRP has never transmitted. If the image arrives at the RX but this side never gets the feedback, that return direction is the problem: then use Link check.

Tested offline only, with both flowgraphs and the full WiFi PHY and a simulated air: 0.37-0.49 s with 0-1% loss, 0.48-0.62 s with 10% loss, always MD5 match. Not tested over the air yet.

## Rules
- Use only `~/grc_arq`. Do not touch `~/grc_5ghz`, `~/grc_secure`, `uart_link.py`, anything for the FPGA, or any key files.
- Never run GRC with `sudo` (with sudo, HOME becomes /root and `wifi_phy_hier` is not found).
- Do not change these in the flowgraph: freq 5180 MHz, samp_rate 10 MHz, lo_offset 11e6, tx_gain 0.9, rx_gain 0.8, amplitude 0.6, Packet Pad2 100/1000.
- Ask me before any sudo, deletion or system change. If something differs from what is written here, stop and show it to me. Do not guess.

## Step 1: check (read only)
I will send you the file `grc_arq_tx.zip`; it should be in `~/Downloads`. If the browser saved it as `grc_arq_tx (1).zip`, tell me.
```
ls -la ~/Downloads/grc_arq_tx*.zip ; ls -d ~/grc_arq 2>/dev/null ; pgrep -af "wifi_tx|arq_|gnuradio-companion" ; ping -c 2 192.168.10.101
```
- If `~/grc_arq` already exists, stop and ask me.
- If GRC or a flowgraph is running, ask me to close it.
- If the ping fails, stop and tell me.

## Step 2: install
```
unzip -n ~/Downloads/grc_arq_tx.zip -d ~ && md5sum ~/grc_arq/arq_tx.grc ~/grc_arq/input.png
```
Expected:
```
dd801082edf8491ac7c9e0fd260a165c  /home/[TX laptop user]/grc_arq/arq_tx.grc
56c46dbae27c8f040a9cbebb2abe1787  /home/[TX laptop user]/grc_arq/input.png
```
If an md5 is different, stop and tell me (wrong or old zip).

## Step 3: build check (no transmission)
```
mkdir -p /tmp/arq_check && grcc -o /tmp/arq_check ~/grc_arq/arq_tx.grc && grep -nE "arq_mode = arq_mode = |addr=192|self.arq = |burst_timer = " /tmp/arq_check/arq_tx.py
```
It must show `arq_mode = arq_mode = 0`, `addr=192.168.10.101` twice (USRP Source and USRP Sink), and the `arq` and `burst_timer` blocks. If it complains about `wifi_phy_hier`, open `~/grc_arq/wifi_phy_hier.grc` in GRC, press Generate (F5), then Blocks > Reload, and try again.

## Step 4: run (only after the RX owner says the RX flowgraph is running)
```
gnuradio-companion ~/grc_arq/arq_tx.grc
```
Press Run (F6). After 1 second it sends the image by itself (Block ACK). Expected:
```
ARQ TX: BLOCK ACK, 67476 bytes, 48 packets of 1433 bytes, encoding 2
ARQ TX: COMPLETE, all packets ACKed in 0.4 s | 48 packets, 48 frames sent (0 sent again), 1 rounds, 0 polls, 0 timeouts | round trip median 90 ms
```
Lines like `ARQ TX: round 1: NACK for 2 packets [..]` are normal: those packets are sent again.
To send again, press **Send image** in the GRC window (no need to restart). Do 3 runs. Every run is also saved in `~/grc_arq/results_tx.csv`.

## Step 5: only if it does not complete
If you see many `polls`/`timeouts`, or `INCOMPLETE`, choose **ARQ mode = Link check** and let it run 10 seconds. It prints every second one of:
```
LINK: 5 of the last 5 HELLOs answered | SNR at RX 20.0 dB | SNR at TX 21.0 dB | round trip 90 ms
LINK: no answer to the last 5 HELLOs (25 sent)
```
"SNR at RX" is how the RX laptop hears us, "SNR at TX" is how we hear the RX laptop. Report those lines and do not change settings: the RX owner checks his side.

## Report after every run
1. All `ARQ TX` lines (and the `LINK` lines, if you used Link check).
2. How many `U` (underflow), `L` (late) or `O` (overflow) characters appeared, and any error text in full.
3. At the end: `cat ~/grc_arq/results_tx.csv`

## To go back
Close the GRC window. `~/grc_5ghz` was not changed and works as before.
