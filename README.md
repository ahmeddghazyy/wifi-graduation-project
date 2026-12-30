# WiFi (802.11n) graduation project: chats and files

Encrypted medical images (retina photos) over an own 802.11n link: two ZC702 boards and two USRP N210. Everything here is kept up to date with `tools/sync.sh`.

## Current state (30 Dec 2026)
There are two versions of the link; both use the same FPGA design (WiFi + AES-128) and send the same 11 files (10 retina images and a 10 s video with sound, 1.68 MB):

- **[`link_adaptive/`](link_adaptive), new:** a Block ACK after every block of at most 64 packets. From it the link chooses MCS (BPSK 1/2 to 64-QAM 5/6), gain and parity by itself, block by block; the quietest channel is chosen during preparation. Checked on the air at two distances, all files identical:

| Distance | Modulation | SNR (median) | Path loss | Sending time | PER, first round |
|---|---|---|---|---|---|
| [1 m](link_adaptive/example_results/20261230_142243) | 64-QAM 5/6 in all 26 blocks | 35.8 dB | reference | 6.35 s | 5.2 % |
| [8 m](link_adaptive/example_results/20261230_142912) | 64-QAM 2/3 (27 blocks), 16-QAM 3/4 (20 blocks) | 25.6 dB | about +20 dB | 14.12 s | 12.0 % |

- **[`fpga_link/`](fpga_link), fixed MCS and one ACK for everything:** faster with a strong signal (3.5 s for the same files at MCS5), but MCS and gain are set before sending. `prepare_auto.sh` measures the level and sets the receiver gain.

Technical report with all settings, FPGA usage and results: [English](wifi_report/WiFi_FPGA_Report_English.pdf), [Arabic](wifi_report/WiFi_FPGA_Report_Arabic.pdf).

```bash
cd link_adaptive          # the images are read from fpga_link/retina_images; the path is in tools/adaptive.py (PROJECT)
./prepare.sh              # once, wait for READY
./send.sh                 # as often as you like
./stop.sh
```

## Fixed-MCS link: measurements of 27 Dec 2026
The whole chain runs on the two boards over the air: AES-128-CTR in the FPGA, WiFi packets (MCS7) in the FPGA, USRP to USRP at 2400 MHz / 5 MS/s, repair with parity packets, ACK. Preparation and sending are two separate steps; the times below are only the sending (command to final ACK), and every received file was identical.

| One transmission | Time (median) | Sends |
|---|---|---|
| 1 image (67 kB) | 0.18 s | 20 |
| 8 images (540 kB) | 1.01 s | 10 |
| 10 retina images (654 kB) | 1.2 to 1.7 s (range) | 6 |
| 10 s video, 640x360 (861 kB) | 1.60 s | 6 |

Not included: preparation on the board (about 1 s per image, 12 s for the video) and copying between laptop and board over USB. Example results with pictures and measured SNR / PER / BER: [`fpga_link/results/20261227_135422`](fpga_link/results/20261227_135422).

```bash
cd fpga_link
./prepare.sh retina_images/*.png     # once
./send.sh                            # as often as you like
./stop.sh
```

**Needed and not in this repository:** `sys_stage5.bit/.hwh` (from [medhatz1/openwifi-hw](https://github.com/medhatz1/openwifi-hw/tree/medhat-work/ip/system_test/stage5)) in `fpga_link/board/fpga/`, `link_adaptive/board/fpga/` and `link_standalone/board/fpga/`, the combined bitstream `wifi_aes_small.bit/.hwh` and the AES project files (`aes_ctr_model.py`, `board_test.py`, the AES Verilog): ask in the group.

The ZC702 WiFi design (`sys_stage5`) and the first two-board ARQ scripts are Medhat's work, see his repository above.

## Folders

| Folder | Conversation | Files |
|---|---|---|
| [`fpga_link/`](fpga_link) | - | The link between the two boards: board programs, laptop tools, tests, 10 retina images with their sources. Start with its `README.md` (Arabic) |
| [`link_adaptive/`](link_adaptive) | - | The adaptive link: board programs, laptop tools, simulated-channel tests (`checks/`), two example results. Start with its `README.md` (Arabic) |
| [`link_standalone/`](link_standalone) | - | The adaptive link without a laptop: pictures from the TX board's SD card to the RX board's SD card, prepare / send / stop with the buttons of the TX board. **Not tried on the boards yet**, only with simulated boards and channel (`checks/`). Start with its `README.md` (Arabic) |
| [`wifi_report/`](wifi_report) | - | Technical report as PDF, its text and `build.py` |
| [`wifi_aes_combined/`](wifi_aes_combined) | - | WiFi + AES in one ZC702 bitstream (Vivado 2022.2): build scripts, small AES core, utilization and timing results |
| [`USRP/`](USRP) | [`USRP/CHAT.md`](USRP/CHAT.md): openwifi-hw on the ZC702, Vivado build and timing, Verilog TX/RX simulation, TX→RX loopback, the image through the Verilog TX and RX (MD5 match in simulation), GNU Radio file chain for the USRP N210 | [`USRP/openwifi_work/`](USRP/openwifi_work): scripts, GNU Radio flowgraphs and tools, testbenches, small results. Start with its `README.md` |
| [`FPGA/`](FPGA) | [`FPGA/CHAT.md`](FPGA/CHAT.md): WiFi image link with 2 USRP N210 in GNU Radio (5 GHz, 16-QAM tests), then the GNU Radio part that replaces the openwifi RF board | [`FPGA/wifi_examples/`](FPGA/wifi_examples): GRC flowgraphs (`grc_5ghz` = working link, `grc_arq`, `grc_secure`, `mcs4_3m`), diagnostics, reports |

The folder names are the titles the conversations have on the laptop. `openwifi_work` was used by both conversations.

## Notes
- The chats keep only the messages: no tool output, no internal logs, no images. Early parts contain guesses that were corrected later, so read to the end before relying on one.
- Masked in the chats: emails, the laptop's MAC address, university network names, names of teammates (`[teammate]`, also in the reports).
- Not in the repository: encryption key blobs and keys, licenses, the copied openwifi IP cores (`openwifi_work/ip/*/`, see `ip/COPIED_FROM.txt` for the upstream commit), large simulation outputs, the openwifi SD image.
- GRC files and scripts contain absolute paths of the original laptops (`/home/ahmed/...`). Change them before running elsewhere.
- The cipher in the `*_program_example.py` files under `grc_secure` is a stand-in for testing. It is not secure and it is not the project's encryption.

## Update
```bash
"/home/ahmed/Graduation Project 2/wifi_usrp_chat/tools/sync.sh"
```
It copies the newest project files, commits, and pushes to GitHub. `--check` only shows the changes; `--chats` also exports both chats again.
