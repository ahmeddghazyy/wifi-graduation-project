# WiFi (802.11n) graduation project: chats and files

Two Claude Code conversations, each with the files it produced. Both are kept up to date with `tools/sync.sh`.

| Folder | Conversation | Files |
|---|---|---|
| [`USRP/`](USRP) | [`USRP/CHAT.md`](USRP/CHAT.md): openwifi-hw on the ZC702, Vivado build and timing, Verilog TX/RX simulation, TX→RX loopback, the image through the Verilog TX and RX (MD5 match in simulation), GNU Radio file chain for the USRP N210 | [`USRP/openwifi_work/`](USRP/openwifi_work): scripts, GNU Radio flowgraphs and tools, testbenches, small results. Start with its `README.md` |
| [`FPGA/`](FPGA) | [`FPGA/CHAT.md`](FPGA/CHAT.md): WiFi image link with 2 USRP N210 in GNU Radio (5 GHz, 16-QAM tests), then the GNU Radio part that replaces the openwifi RF board | [`FPGA/wifi_examples/`](FPGA/wifi_examples): GRC flowgraphs (`grc_5ghz` = working link, `grc_arq`, `grc_secure`, `mcs4_3m`), diagnostics, reports |

The folder names are the titles the conversations have on the laptop. `openwifi_work` was used by both conversations.

## Notes
- The chats keep only the messages: no tool output, no internal logs, no images. Early parts contain guesses that were corrected later, so read to the end before relying on one.
- Masked in the chats: emails, the laptop's MAC address, university network names, the TX laptop owner's account name.
- Not in the repository: encryption key blobs and keys, licenses, the copied openwifi IP cores (`openwifi_work/ip/*/`, see `ip/COPIED_FROM.txt` for the upstream commit), large simulation outputs, the openwifi SD image.
- GRC files and scripts contain absolute paths of the original laptops (`/home/ahmed/...`). Change them before running elsewhere.
- The cipher in the `*_program_example.py` files under `grc_secure` is a stand-in for testing. It is not secure and it is not the project's encryption.

## Update
```bash
"/home/ahmed/Graduation Project 2/wifi_usrp_chat/tools/sync.sh"
```
It re-exports both chats, copies the newest project files, commits, and pushes to GitHub.
