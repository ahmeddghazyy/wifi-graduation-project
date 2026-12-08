# WiFi TX/RX without GUI - for the ZC702 (ARM Cortex-A9) or any Linux

| File | What it is |
|---|---|
| `wifi_tx_headless.py` | Transmitter (same blocks as wifi_tx.grc, no Qt). Sends a file in 512-byte chunks with a 4-byte header |
| `image_rx.py` | Receiver (same blocks as wifi_rx.grc, no Qt). Rebuilds the file and measures accuracy |
| `wifi_phy_hier.py` | The WiFi PHY hier block used by the TX (generated from wifi_phy_hier.grc) |
| `build_on_arm.sh` | Installs GNU Radio + UHD and compiles gr-foo and gr-ieee802-11 on the board |
| `src/` | Source code of gr-foo and gr-ieee802-11, branch maint-3.8 (for PYNQ 2.6 / GNU Radio 3.8) and maint-3.10 (for GNU Radio 3.10) |
| `input.png` | Test image |

Works with Python 3.6 or newer (PYNQ 2.6 has 3.8) and GNU Radio 3.8 or 3.10.

## 1. Copy to the board (from the laptop)
    scp ~/wifi_examples/zc702.tar.gz root@<board-ip>:~ 
    ssh root@<board-ip> "tar xzf zc702.tar.gz && cd zc702 && bash build_on_arm.sh"

## 2. Run
Transmit (USRP N210 at 192.168.10.101):

    python3 wifi_tx_headless.py --addr 192.168.10.101 --file input.png --repeat 5 --interval 50

Receive (USRP N210 at 192.168.10.100). On the ARM use one equalizer only:

    python3 image_rx.py --addr 192.168.10.100 --gain 0.8 --ref input.png --equalizers LS

Test without radios (TX writes samples to a file, RX decodes the file):

    python3 wifi_tx_headless.py --file input.png --repeat 1 --interval 5 --out tx.cfile
    python3 image_rx.py --input-file tx.cfile --ref input.png --equalizers LS

## Useful options
TX: `--encoding BPSK_1_2|QPSK_1_2|QAM16_1_2|...`, `--gain 0..1`, `--chunk`, `--interval ms`, `--repeat N (0 = forever)`, `--freq`, `--rate`, `--scale`
RX: `--freq`, `--rate`, `--gain`, `--ant`, `--equalizers LS,LMS,COMB,STA`, `--secs`, `--stop-when-complete`, `--rebuild frames.npz`
