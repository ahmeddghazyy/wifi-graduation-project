# Encrypted WiFi Link on FPGA: Technical Report

28 December 2026, updated 30 December 2026 · Ahmed Ghazy

The system sends 10 retina images and a video with sound (1.68 MB) over the air, encrypted with AES-128, in 3.58 seconds. Every file arrives identical to the original. WiFi and encryption run together in one bitstream that uses 40,855 LUTs, 76.8% of the ZC702 chip. Before they were merged, the two designs added up to 108%.

**New on 30 December:** a second version of the link chooses modulation, gain and error correction by itself, block by block. We sent the same 11 files at 1 m and at 8 m. At 1 m it used 64-QAM 5/6 throughout and took 6.35 seconds. At 8 m, with a signal about 20 dB weaker, it switched between 64-QAM 2/3 and 16-QAM 3/4 and took 14.12 seconds. All files arrived identical both times. The details are in the section "Adaptive link: the same files at 1 m and 8 m".

## What the system consists of

There are two ZC702 boards, each connected to its own USRP N210 over 1 Gbit/s Ethernet. Encryption, WiFi signal generation and WiFi reception run in the FPGA. Packet splitting, repair and radio control run on the ARM processor.

@@DIAGRAM@@

The WiFi part is based on openwifi. The laptop only sends commands and files to the boards over USB. It takes no part in the encryption or the transmission.

## WiFi configuration

These are the settings of the fixed-rate link. The adaptive link uses the same kind of signal, but adjusts the MCS, the gain and the parity while it runs, and sends an ACK after every block.

The signal is standard 802.11n (20 MHz, one stream), but it is sent at 5 million samples per second instead of 20. All durations are therefore 4 times longer, and the occupied bandwidth is about 4.4 MHz.

| Group | Setting | Value |
| --- | --- | --- |
| Radio | Frequency | 2400 MHz |
| Radio | Sample rate | 5 MS/s |
| Radio | USRP gain | Transmit 100% of the range, receive 85% |
| Radio | Sample format on Ethernet | Transmit 16-bit, receive 8-bit |
| PHY | Standard | 802.11n (HT), one stream |
| PHY | MCS | MCS5: 64-QAM, code rate 2/3 |
| PHY | PHY rate | 14.44 Mbit/s |
| PHY | OFDM | FFT 64: 52 data subcarriers and 4 pilots |
| PHY | Subcarrier spacing | 78.125 kHz |
| PHY | Symbol | 14.4 µs, including a 1.6 µs short guard interval |
| PHY | Error correction inside the packet | Convolutional code, with a Viterbi decoder at the receiver |
| Packet | File data in each packet | 1,099 bytes |
| Packet | Total length | 1,141 bytes (including 24 MAC header and 4 FCS) |
| Packet | Time on the air | 778 µs: 144 for the preamble, then 44 symbols |
| Packet | Rate | One packet every 1 ms |
| Reliability | Parity between packets | Reed-Solomon: 30% extra for each group of up to 128 packets |
| Reliability | Reserve parity | 40%, prepared but sent only if a second round is needed |
| Reliability | ACK | One reply for the whole transmission, MCS0, 8 copies |
| Reliability | Maximum rounds | 20 |
| Reliability | File check | CRC-32 for each packet, MD5 for the whole file |
| Encryption | Type | AES-128-CTR in the FPGA, before splitting into packets |

MCS7 is the faster option (18.06 Mbit/s, code rate 5/6), but it needs a stronger and steadier signal. We used MCS5 because the signal was changing during the tests.

## Time of each step

The times in this section are from the fixed-rate link. The transmission took 3.58 seconds from the send command to the final ACK. Preparation is done once beforehand and is not included.

### Transmission

@@TIMELINE@@

Packet decoding runs while the transmission is still in progress, and took 2.62 seconds in total. Repairing the 11 files took 203 ms, and decrypting them took 31 ms.

### Preparation

| Step | Where | Time |
| --- | --- | --- |
| Open both boards, load the FPGA, test the AES, open the USRPs | Both boards in parallel | 7.1 s |
| Encrypt the 11 files | FPGA | 0.08 s |
| Compute the parity | ARM | 1.25 s |
| Generate the WiFi signal (2,624 packets) | FPGA and ARM | 15.0 s |
| Set the level and hand the samples to the radio | ARM | 1.41 s |
| Test transmission | Both boards | 3.87 s |
| **Total, files prepared from scratch** | | **32 s** |
| **Total, files still in the board's RAM** | | **about 14 s** |

The steps were measured in different runs on 27 December, so they do not add up to exactly 32 seconds. A new file must also be copied from the laptop to the board, which takes about 15 seconds per 1 MB over USB.

### After the transmission

| Step | Time |
| --- | --- |
| Copy the received files to the laptop (USB) | about 19 s |
| Measure SNR and errors for the report | about 15 s |
| Stop | 3.3 s, or up to 22 s if the report is still being made |

## FPGA usage

The design uses 40,855 of 53,200 LUTs, which leaves 12,345 free. The chip is the xc7z020 on the ZC702 board, and both boards run the same bitstream. The numbers come from the Vivado 2022.2 report after routing.

| Resource | Used | Available | Share |
| --- | --- | --- | --- |
| LUTs | 40,855 | 53,200 | 76.8% |
| Registers (FF) | 53,089 | 106,400 | 49.9% |
| Block RAM | 120.5 | 140 | 86.1% |
| DSP | 138 | 220 | 62.7% |
| Slices | 13,048 | 13,300 | 98.1% |

The main clock is 100 MHz, and timing is met with a margin of 0.085 ns. The slices are almost full, so a large addition would be difficult even though some LUTs are free.

### What each block does and how much it uses

| Block | Function | LUTs | DSP | BRAM |
| --- | --- | --- | --- | --- |
| openofdm_rx | Receiver: synchronisation, FFT, channel correction, Viterbi | 17,733 | 109 | 15.5 |
| axi_dma_0 and axi_dma_1 | Move data between RAM and the WiFi | 5,416 | 0 | 18 |
| openofdm_tx | Transmitter: coding, 64-QAM, IFFT, preamble | 3,354 | 12 | 4 |
| xpu | MAC control and timing | 3,021 | 4 | 1.5 |
| tx_intf | Prepares the packet for the transmitter and adds the FCS | 2,050 | 9 | 40.5 |
| axi_dma for the AES | Moves the file to and from the AES | 2,047 | 0 | 3 |
| axi_mem_intercon | Connects the WiFi to RAM | 1,733 | 0 | 0 |
| aes core | Encryption and decryption | 1,538 | 4 | 4.5 |
| side_ch | Captures the transmitter's IQ samples | 1,110 | 0 | 15.5 |
| AES connections to RAM | Interconnect and data width conversion | 1,023 | 0 | 0 |
| rx_intf | Feeds samples to the receiver and outputs the packets | 953 | 0 | 16 |
| ps7_axi_periph | Processor access to the registers | 751 | 0 | 0 |
| rx_iq_dma_in and reset | Brings in the USRP samples, and reset | 164 | 0 | 2 |

The receiver alone takes 43% of the used LUTs. The table adds up to 38 LUTs more than the total, because Vivado counts a LUT shared by two blocks in both.

## How the LUTs came down from 108%

We saved 16,592 LUTs without removing any part of the WiFi. The 108% is the sum of the WiFi alone (36,978) and the encryption alone (20,469), so the two could not fit in the chip as they were.

@@LUTS@@

1. **We removed the SmartConnect around the AES.** It used 9,426 LUTs just to connect the AES to the processor and RAM. We connected the AES to the existing WiFi interconnect, plus one small interconnect.
2. **We wrote a smaller AES core.** The old one has all 10 rounds in hardware. The new one has a single round that repeats every clock cycle. The core went from 8,469 to 1,538 LUTs.

The cost is that AES speed dropped from 1600 to 145 MB/s. That is still more than 80 times faster than the WiFi, so it does not affect the transmission time. Block RAM rose from 116 to 120.5.

The small AES gives the same results as the old one: it passed the same simulation tests, and the NIST test on the real board.

## Fixed-rate link: results

The transmission of 27 December 2026, 16:40, delivered all 11 files identical to the originals in the first round, with no packet sent again.

| Measurement | Value |
| --- | --- |
| Files | 11 files, 1,678,670 bytes |
| Transmission time | 3.584 s |
| Effective speed (goodput) | 3.75 Mbit/s |
| File packets | 2,001: 1,531 data and 470 parity |
| Received correctly | 1,915 |
| Not received correctly | 46 damaged, 40 not heard |
| Packet error rate (PER) | 4.3% |
| Data packets rebuilt from parity | 62 |
| Errors in the files after repair (BER) | 0 |
| SNR (median) | 35.0 dB |
| Level | Signal -11.8 dBFS, noise -49.1 dBFS |
| Frequency offset between the two USRPs | 978 Hz |
| Bits changed by the encryption | 50.00% |
| Entropy on the air | 7.9974 out of 8 bits/byte |

The 50% and the entropy close to 8 mean that the data on the air looks random and shows nothing of the image.

The files before transmission, as encrypted on the air, and after reception (number 11 is the video, shown as 6 frames):

@@COMPARISON@@

The report picture that the system makes by itself after a transmission, with the SNR of every packet:

@@REPORT@@

## Adaptive link: the same files at 1 m and 8 m

On the fixed-rate link, MCS and gain are set before the transmission and stay the same. The adaptive link measures the signal during the transmission and adjusts to it. The FPGA design is the same; only the programs on the ARM processor and the laptop are new.

| What it adjusts | How it decides | When |
| --- | --- | --- |
| MCS, from BPSK 1/2 to 64-QAM 5/6 | SNR, and how many packets really arrived | Every block |
| Receive and transmit gain | Received level, with a target of -13 dBFS | Every block, if needed |
| Parity between packets | Packets lost in the previous blocks | Every block, up to 24 packets |
| Frequency | The quietest of 7 channels from 2400 to 2475 MHz | During preparation |

After every block of at most 64 packets, the receiver answers with a Block ACK. It says which packets arrived and reports the SNR and the received level, and the transmitter uses these for the next block.

### The two transmissions

On 30 December we sent the same 11 files twice, first with the USRPs 1 m apart and then 8 m apart. The 2400 MHz channel and the programs were the same. The measured path loss was about 20 dB higher at 8 m. In free space, 8 times the distance gives 18 dB, so the measurement fits the distance.

| Measurement | 1 m (14:22) | 8 m (14:29) |
| --- | --- | --- |
| SNR (median) | 35.8 dB | 25.6 dB |
| Received level | -10.7 dBFS | -21.7 dBFS |
| Receive gain | 28 dB | 38 dB (maximum) |
| Transmit gain | 31.5 dB (maximum) | 31.5 dB (maximum) |
| Modulation used | MCS7, 64-QAM 5/6: all 26 blocks | MCS5, 64-QAM 2/3: 27 blocks; MCS4, 16-QAM 3/4: 20 blocks |
| Modulation changes | 0 | 3 |
| PHY rate (average) | 18.06 Mbit/s | 12.70 Mbit/s |
| Transmission time | **6.35 s** | **14.12 s** |
| Effective speed (goodput) | 2.12 Mbit/s | 0.95 Mbit/s |
| Packet error rate, first round | 5.2% | 12.0% |
| Data packets rebuilt from parity | 63 | 176 |
| Packets sent again | 13 | 31 |
| Files identical to the originals | 11 of 11 | 11 of 11 |

@@ADAPT@@

### What the comparison shows

- **The gain reacts first, then the modulation.** At 8 m the receive gain went to its maximum, and the level was still 9 dB below the target. The SNR was 26 dB, so the link started at MCS5 instead of MCS7.
- **The modulation follows the SNR.** It went down to 16-QAM 1.1 s after the send command when the SNR fell to 24 dB, back up at 7.6 s when it reached 27 dB, and down again at 12.2 s when it returned to 24 dB.
- **The errors were repaired.** At 8 m, more than twice the share of packets was lost. Parity rebuilt most of them, the rest were sent again, and no file has a wrong bit.
- **The time grew more than the PHY rate fell.** Slower packets carry less data, so 47 blocks were needed instead of 26. In addition, 4.6 of the 14.12 seconds went into generating new packets during the transmission, because the files had been prepared for MCS5 only.

At 1 m, the adaptive link is slower than the fixed-rate link: 6.35 seconds against 3.58 for the same files. The main reason is the pause for an ACK after every block. A block of 64 packets is on the air for 64 ms, but takes about 220 ms including the reply. In return, the link keeps working when the signal changes.

The report pictures of both transmissions, made by the system itself. The middle row shows the modulation of every block and the change of the signal path. Its times count from the first packet, about 0.2 seconds after the send command:

@@STRONG@@

@@WEAK@@

## Known limits

- **Not a complete WiFi network:** the signal is 802.11n, but there is no access point connection and our ACK is not the standard one. An ordinary phone or laptop cannot connect to the system.
- **The key is fixed and written in the code:** suitable for a demonstration, not for real medical use.
- **AES-CTR only hides the data:** the MD5 check detects transfer errors. It does not protect against someone changing the file on purpose.
- **The maximum file size is 2 MB.**
- **Range of the adaptive link:** at 8 m, both gains were already at their maximum. Farther away, only a slower modulation can help. The SNR limits for choosing the MCS are starting values and have not been calibrated on these boards.
- **Interference makes it slower:** on the fixed-rate link, an earlier transmission of the same files needed a second round and took 5.93 seconds. After that we reduced the groups to 128 packets and added more reserve parity, to make a second round shorter.
