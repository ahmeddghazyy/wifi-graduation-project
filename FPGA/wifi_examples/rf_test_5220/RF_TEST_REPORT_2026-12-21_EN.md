# RF Test Report: FPGA 802.11n Signal over Two USRP N210 (20–21 Dec 2026)

**Project:** WiFi graduation project. The openwifi PHY (Verilog) runs on a ZC702 FPGA, and GNU Radio + USRP act as the RF front end only.
**Goal:** check the RF path (USRPs, antennas, air) on its own, using the exact IQ file produced by the FPGA, and find out why the 5 GHz link failed.
**Author:** Ahmed. TX laptops: [teammate] (20 Dec), [teammate] (21 Dec).

---

## 1. Summary

| Item | Result |
|---|---|
| **Cause of the 5 GHz failure** | **USRP 32148DC** (IP 192.168.10.101) does not transmit or receive at 5 GHz, even though its LO locks. At 2.4 GHz it works. **The antenna is not the cause.** |
| **Chosen setting** | **2400 MHz**, RX gain **0.7**, TX gain **0.9**, TX scale **0.7**, 20 Msps, about **30 cm** apart |
| **Link quality at 2400 MHz** | SNR **≈ 33–35 dB**, EVM **≈ −28 to −30 dB**, MCS7 (64-QAM 5/6) |
| **Packet Error Rate (PER)** | **6.2 %** (2000 packets, RX gain 0.8) and **3.75 %** (400 packets, RX gain 0.7). Best single run: **2 %** |
| **Bit Error Rate (BER), after the decoder** | **1.85 × 10⁻²** overall. **All errors sit in the failed packets**: correct packets have 0 bit errors, and failed ones have about 40 % of their bits wrong |
| **Noise floor** | **−63.5 dBFS** (RX gain 0.8) and **−66.7 dBFS** (RX gain 0.7) at 2400 MHz |
| **Main cause of lost packets** | Interference from the **university WiFi AP on channel 1 (2412 MHz)**, not noise. The thermal noise does not rise when the TX is on |

---

## 2. Hardware and Setup

| | RX (Ahmed's laptop) | TX ([teammate]'s laptop on 21 Dec; [teammate]'s on 20 Dec) |
|---|---|---|
| USRP | N210 r4 + UBX-40 v2, serial **32148CF** | N210 r4 + UBX-40 v2, serial **32148DC** (dboard serial 321A039) |
| IP | 192.168.10.100 | 192.168.10.101 |
| Host interface | `eno1` = 192.168.10.1/24 | wired/USB Ethernet = 192.168.10.1/24 |
| Antenna port | TX/RX | TX/RX (RX2 used as a self-monitor in the GUI) |

- **UBX-40 limits:** 10–6000 MHz; RX gain 0–38 dB; TX gain 0–31.5 dB. Normalized gain × 38 = RX dB (0.7 → 26.6 dB, 0.8 → 30.4 dB).
- **Sample rate:** 20 Msps. That makes the N210 decimation/interpolation 5, so UHD prints a "CIC rolloff" warning, which is expected.
- **Software:** Ubuntu 24.04, GNU Radio 3.10.9.2, UHD 4.6.0.
- **Distance:** 1 m on 20 Dec, about 30 cm on 21 Dec.

### Test signal (from the FPGA)

| | |
|---|---|
| File | `tx_iq.bin` + `packets.csv`, MD5 `92f3bb2fd7263f9bc84c93cd25161185` |
| Format | int16 I/Q, with 400 zero samples after each packet |
| Standard | 802.11n HT-mixed, 20 MHz, **MCS7 (64-QAM, rate 5/6)**, short GI |
| Packets | 49 (48 × 1423 bytes = 3888 samples, 1 × 544 bytes = 1943 samples), MAC 00:11:22:33:44:55, seq 0–48 |
| Data rate | 5.51 Mb/s at one packet every 2 ms (headless script). The continuous GUI test sends about 4300 packets/s |

### Receiver used for the numbers

`rf_check.py`: a numpy 802.11n receiver. It does STF CFO → LTF timing → L-SIG/HT-SIG (CRC-8) → HT-LTF channel → pilots → soft demap → deinterleave → depuncture → soft Viterbi → descramble → FCS.
- **SNR** is measured on the L-LTF.
- **EVM** is measured on the data symbols.
- **dBFS** is relative to the ADC full scale. The USRPs are not calibrated, so dBFS values cannot be converted to dBm.

---

## 3. Offline Checks (no USRP)

| Test | Result |
|---|---|
| Decode `tx_iq.bin` directly | **49/49 FCS OK**, so the FPGA file is correct |
| Simulated channel, SNR ≥ 23 dB | 49/49 |
| Simulated channel, SNR 20 dB | 10/49 |
| Simulated channel, SNR 17 dB | 0/49 |
| TX script on GNU Radio 3.10 (fake sink) | 196 tags correct, and the timeline decodes fully |

On real hardware, MCS7 needs about **28–29 dB** of SNR, because the real EVM is about 5 dB worse than the SNR.

---

## 4. Results of 20 Dec 2026 (1 m, TX = 32148DC, [teammate]'s laptop)

| | 2462 MHz | 5000 MHz |
|---|---|---|
| TX gain / scale | 0.9 / 0.7 | 1.0 / 1.0 |
| RX gain | 0.8 (30.4 dB) | 0.9 (34.2 dB) |
| Noise floor | −64.1 dBFS | −65.7 dBFS |
| Signal | −30.2 dBFS | −40.0 dBFS |
| SNR | **29.3 dB** | **22.9 dB** |
| EVM | −23.9 dB | −17.7 dB |
| CFO | −3.2 kHz | −1.9 kHz |
| Packets detected | 88 % (other WiFi) | 100 % |
| HT-SIG OK | 493/500 | 500/500 |
| **FCS OK** | **481/500 (96 %)** | **0/500** |
| Delivered | ≈ 4.7 Mb/s of 5.51 | 0 |

**2.4 GHz channel scan on 20 Dec (air busy):** 2412: 17 %, 2437: 46 %, 2462: 12 %, 2472: 14 %, 2484: 5 %.

**Noise floor vs RX gain at 5000 MHz (TX off):**

| RX gain | 0.5 | 0.7 | 0.8 | 0.9 | 1.0 |
|---|---|---|---|---|---|
| Noise floor (dBFS) | −75.8 | −72.4 | −69.3 | −65.8 | −62.3 |

Above a gain of 0.7, the noise rises dB for dB with the gain, so the SNR stays the same.

**Conclusion that day:** after removing the gain differences, the signal at 5000 MHz was 19.6 dB weaker than at 2462. Path loss explains only 6.2 dB of that, so about **13 dB of extra loss at 5 GHz** remained unexplained. Section 5 shows that this TX USRP (32148DC) is faulty at 5 GHz, so it was most likely the cause.

---

## 5. Results of 21 Dec 2026: Finding the 5 GHz Fault

### 5.1 5000 MHz at 30 cm (TX = 32148DC, TX gain 1.0, scale 1.0; RX = 32148CF, gain 0.9)

| Time | Test | Result |
|---|---|---|
| 13:49 | 70 s recording | **Nothing received.** Noise floor −66.6 dBFS, max \|x\| ≈ 80 of 32767 |
| 13:59 | 70 s recording again | **Nothing.** Mean −64.20 dBFS, flat to 0.01 dB over 70 s |
| ~14:05 | RX check at 2462 (3 s) | 253 WiFi bursts, so the RX USRP works |
| — | TX log (headless script) | "5000.0 MHz, gain 31.5 dB, peak 0.740, done", with no L/U |
| 14:12–14:19 | 22 × 10 s recordings in a loop | **Nothing** in any of them |
| ~14:26 | TX GUI with an RX2 self-monitor on 32148DC | **RX2 of the same USRP saw nothing of its own TX**. Host side OK: 1 underflow in 103 s |

### 5.2 Swap test (Ethernet cables swapped, same flowgraph, only the address changed)

| TX USRP | Its own RX2 monitor | Other USRP as RX at 5000 MHz |
|---|---|---|
| 32148DC | **nothing** | nothing (on 32148CF) |
| **32148CF** | **packets visible** (\|x\| ≈ 0.004 at gain 0.3) | nothing (on **32148DC**, gain 0.9) |

### 5.3 LO and RX check on 32148DC (Python UHD, receive only)

| Frequency | RX LO lock | TX LO lock | Received |
|---|---|---|---|
| 2462 MHz | yes | yes | WiFi visible (mean −59.6 dBFS, floor −65.3) |
| 5000 MHz | yes | yes | noise only (−68.3 dBFS) |
| 5220 MHz | yes | yes | noise only (−68.1 dBFS) |

Daughterboard UBX-40 v2 (0x007c/0x007b), serial 321A039, range 0–6020 MHz.

### 5.4 Same USRP at 2400 MHz (15:02)

32148DC TX (gain 0.9, scale 0.7) to 32148CF RX (gain 0.8): **strong packets**, about 40 dB above the noise, and 32148DC's own RX2 sees its pulses.

**Conclusion:** 32148DC works at 2.4 GHz but **neither transmits nor receives at 5 GHz**, while its LO locks. Its own RX2 port does not see its own 5 GHz TX, so **the antenna is not the cause**. Most likely the 5 GHz RF path of this UBX is faulty. The exact part is not confirmed. 32148CF works at 5 GHz.

---

## 6. Results of 21 Dec 2026: 2.4 GHz Link (TX = 32148DC, RX = 32148CF, ~30 cm)

### 6.1 Main measurement, 2400 MHz (15:09, 40 s recording, RX gain 0.8)

| Quantity | Value |
|---|---|
| Noise floor, TX off | **−63.5 dBFS** |
| Signal | **−21.8 dBFS** |
| Peak | −5.1 dBFS (18277 of 32767), no clipping in our packets |
| SNR (L-LTF) | **33.5 dB** (10 %: 31.7, 90 %: 36.4) |
| EVM | **−27.5 dB** |
| CFO | −2.0 kHz |
| Packets detected | ≈ 4300 /s (continuous GUI stream) |
| HT-SIG OK | 497/500 |
| FCS OK | 470/500 (94 %) |
| Sequence numbers | all 49 received |

### 6.2 Error rates (2000 packets from the same recording)

| | Value |
|---|---|
| Packets tried | 2000 |
| HT-SIG OK | 1996 |
| FCS OK | 1872 |
| **PER** | **6.21 %** (of packets with a valid HT-SIG), 6.40 % (of all detected) |
| **BER after the Viterbi decoder** | **1.85 × 10⁻²** (414,071 wrong bits of 22,434,736) |
| Bit errors in a failed packet | median 4637, min 11, max 5621 of 11,384 bits |
| Bit errors in a correct packet | 0 |

The BER is dominated by whole packets failing. When the decoder fails, about 40 % of that packet's bits are wrong, and the other packets are perfect. **PER is the meaningful figure for this link.**

### 6.3 Where the "noise" comes from (same recording)

| Per FFT bin, in band, DC removed | dBFS |
|---|---|
| TX off (thermal noise) | −86.1 |
| Gaps between packets, TX on | −86.6 (**unchanged**) |
| Inside the packets (signal) | −45.9 (40 dB above the noise) |

- With the TX on, the 5th-percentile floor rises to −41.6 dBFS, but **96 % of that is a tone at DC**: TX LO leakage. OFDM leaves the DC subcarrier empty, so this leakage does not hurt the packets.
- **Good vs failed packets (400 decoded):**
  - FCS OK (387): SNR 33.2 dB, EVM −27.1 dB.
  - FCS bad (13): **SNR 24.3 dB, EVM −20.4 dB**.
- A sudden drop of about 9 dB only in some packets means **interference**, not steady noise.

### 6.4 RX gain sweep at 2400 MHz (15:27–15:30, 200 packets each)

| RX gain | dB | Signal dBFS | Peak dBFS | SNR | EVM | FCS OK |
|---|---|---|---|---|---|---|
| 0.80 | 30.4 | −22.1 | −10.8 | 33.1 | −27.7 | 192/200 (96 %) |
| 0.70 | 26.6 | −25.0 | −13.8 | 33.6 | −28.6 | 188/200 (94 %) |
| 0.60 | 22.8 | −29.6 | −18.4 | 33.0 | −28.2 | 181/200 (90 %) |
| 0.50 | 19.0 | −33.0 | −21.8 | 32.6 | −27.2 | 194/200 (97 %) |
| 0.40 | 15.2 | −37.3 | −25.6 | 32.0 | −26.1 | 185/200 (92 %) |

The SNR stays at about 33 dB at every gain, and the FCS changes with no trend. **The link is not limited by the RX.** It is limited by the hardware EVM (≈ −28 dB) and by interference.

### 6.5 Interference with the TX off (RX gain 0.7)

| Frequency | Noise floor | Air busy | Strong (≈ our level) | Weak | Notes |
|---|---|---|---|---|---|
| 2400 (15:39) | −66.7 dBFS | 10.5 % | **8.4 %** WiFi at −26 dBFS, 2402–2410 MHz | BLE 1.6 % at 2402 MHz (−39 dBFS) | edge of channel 1 |
| 2417 (15:42) | −67.4 | 10.3 % | **9.4 %** channel-1 AP at −27 dBFS | BLE 0.8 % | channel 1 inside the band |
| 2423 (15:43) | −67.3 | 25.6 % | 3.1 % channel-1 edge at −35 dBFS | **21 %** WiFi at −53 dBFS | |

**WiFi scan from the RX laptop:**
- University APs ([university network]) on **channel 1 (2412 MHz) at 94 % signal**, which means the AP is very close.
- Channel 6 (2437) at 65 %.
- 5 GHz channels 48 and 52.

### 6.6 2.4 GHz channel scan (15:50, TX off except 2423, RX gain 0.7, 6 s each)

| Frequency | Noise dBFS | Busy | Strong > −35 dBFS | Mid −50..−35 | Weak < −50 |
|---|---|---|---|---|---|
| 2400 | −65.6 | 4.8 % | 1.0 % | 3.5 % | 0.2 % |
| 2412 | — | (our 2423 TX was still on: not valid) | | | |
| 2437 | — | (our 2423 TX was still on: not valid) | | | |
| 2462 | −68.3 | 8.0 % | 4.3 % | 3.4 % | 0.2 % |
| 2472 | −68.4 | 8.1 % | 0.4 % | 3.0 % | 4.7 % |
| 2484 (ch. 14, not allowed in Egypt) | −68.6 | 2.0 % | 0.8 % | 0.2 % | 1.0 % |

Air occupancy changes with time: 2400 was 10.5 % at 15:39 and 4.8 % at 15:50.

### 6.7 Frequency comparison with the TX on (200 packets each)

| Frequency, time | RX gain | Signal dBFS | SNR | EVM | FCS OK | PER |
|---|---|---|---|---|---|---|
| 2423 (15:46) | 0.8 | −18.0 | 36.6 | −29.3 | 153/200 | 23.5 % |
| 2423 (15:47) | 0.7 | −21.8 | 37.0 | −30.0 | 167/199 | 16.1 % |
| 2472 (15:55) | 0.8 | −20.3 | 35.4 | −28.1 | 181/200 | 9.5 % |
| 2472 (15:56) | 0.7 | −24.8 | 34.8 | −26.9 | 171/200 | 14.5 % |
| **2400 (15:58)** | 0.8 | −21.1 | 34.8 | **−30.1** | 189/200 | 5.5 % |
| **2400 (15:58)** | **0.7** | −25.5 | 34.5 | **−30.0** | **197/200** | **1.5 %** |

2472 and 2400 were measured back to back, with the frequency switched live in the same TX GUI.

**Why 2423 is worse even with a higher SNR:**
- There, weak WiFi (about 30 dB below our signal) is on the air 21 % of the time, and MCS7 cannot tolerate it.
- At 2400 the interference is stronger but present less often.

**PER at 2400 MHz with RX gain 0.7 (all runs):** 385/400 OK → **3.75 %**.

**Throughput during the continuous GUI test at 2400:**
- About 4300 packets/s × 1423 bytes × 8 ≈ 49 Mb/s of PSDU sent.
- With PER 2–6 %, about 46–48 Mb/s is delivered.
- MCS7 with short GI is 72.2 Mb/s on air.

---

## 7. Final Settings (agreed 21 Dec 2026)

| | Value |
|---|---|
| Frequency | **2400 MHz** (2400e6) |
| Sample rate | 20 Msps (do not change) |
| TX (32148DC, .101) | gain **0.9**, scale **0.7**, port TX/RX, `rf_tx_gui_2400.grc` or `./run_tx.sh` |
| RX (32148CF, .100) | gain **0.7** (26.6 dB), port TX/RX, `rx_live_view.grc` or `./rx_test.sh` |
| Distance | about 30 cm |
| FPGA RX (openofdm_rx) | `Fc_in_MHz` (xpu `slv_reg4`) must be **2400** for the full board test |

---

## 8. Open Items

1. **USRP 32148DC:** repair or replace if 5 GHz (5220) is needed. Until then, the link stays on 2.4 GHz.
2. **Lost packets (2–6 %)** come from the channel-1 AP:
   - add **ARQ** (already built in `grc_arq`, Block ACK), or
   - move the setup away from the AP, or
   - reduce the distance to about 15 cm.
3. **Lower MCS from the FPGA** (e.g. MCS4, 16-QAM 3/4, needs about 19 dB). It would tolerate the weak interference easily, but needs a new `tx_iq.bin` from Medhat.
4. **TX gain sweep** (0.9 → 0.7 → 0.5 with scale 1.0) to check whether the TX PA limits the EVM. Not done yet.
5. Tell Medhat to set `Fc_in_MHz = 2400`.

---

## 9. Files

All in `/home/ahmed/Graduation Project 2/wifi_examples/rf_test_5220/` (RX laptop):

| File | Content |
|---|---|
| `results/2462MHz_summary_20261220.txt`, `results/5000MHz_summary_20261220.txt` | 20 Dec results |
| `results/5000MHz_30cm_20261221_1359_noTXseen.txt` | empty 5000 MHz recording |
| `results/usrp_32148DC_5GHz_fault_20261221.txt` | the 5 GHz fault diagnosis |
| `results/2400MHz_30cm_20261221_1509_summary.txt` | main 2400 MHz measurement |
| `results/2400_vs_2423_interference_20261221.txt` | interference, 2423 and 2472 vs 2400 |
| `recordings/rx_2400MHz_gain0.8_30cm_20261221_1509_TX32148DC.bin` | raw 40 s recording (3.2 GB, int16 I/Q, 20 Msps) |
| `rf_measurements_20261221.csv` | all main numbers in one table |
| `rx_live_view.grc` | live spectrum, waterfall and magnitude (2400 MHz / gain 0.7) |
| `rf_check.py`, `rx_test.sh`, `ow_rx_headless.py`, `ow_tx_headless.py`, `run_tx.sh` | receiver and scripts |

TX laptop ([teammate]): `~/Downloads/rf_tx_teammate/` (`rf_tx_gui_2400.grc`, `rf_tx_gui_2472.grc`, `rf_tx_gui_2423.grc`, `rf_tx_gui_swap.grc`, `run_tx.sh`).
