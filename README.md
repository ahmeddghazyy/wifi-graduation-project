# WiFi image link with 2 USRP N210 (GNU Radio): chat log

[CHAT.md](CHAT.md) is the conversation between Ahmed and Claude Code (23-24 Nov 2026), mostly in Egyptian Arabic.
It keeps only the messages. Tool output, internal logs and the images sent in the chat are not included.

Where the conversation ends up:
- Working link: everything runs from GNU Radio Companion, 5.18 GHz, 10 MHz, BPSK 1/2, about 1 m. The test image arrived identical (MD5 match).
- In progress: FPGA encryption before the transmitter and decryption after the receiver, driven by Python programs.

Early parts of the chat contain guesses that were corrected later (for example about the TX antenna). Read to the end before relying on one.

## What is in this repository

| Path | What |
|---|---|
| `CHAT.md` | the whole conversation |
| `wifi_examples/grc_5ghz/` | **working link**: `wifi_rx.grc`, `wifi_tx.grc`, `wifi_tx_image.grc` |
| `wifi_examples/grc_secure/` | encryption phase: GRC files, `gp2_link.py` (connects Python programs to GRC), examples, received encrypted data |
| `wifi_examples/mcs4_3m/`, `linkrx/`, `diag/` | earlier 16-QAM experiments and measuring scripts |
| `wifi_examples/image_rx/`, `*.pdf`, `*.docx` | first image transfer (3 Nov) and the reports |

The cipher in the two `*_program_example.py` files is a stand-in for testing. It is not secure and it is not the project's encryption.
The GRC files contain absolute paths of the original laptops (`/home/ahmed/...`, `~/grc_secure`); change them before running.
