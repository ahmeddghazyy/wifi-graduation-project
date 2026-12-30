"""Read RX DMA words the way the openwifi Linux driver does (driver/sdr.c, openwifi_rx_interrupt), and say what it would do.

    python decode_rx_dma.py sim/rx_dma.txt

Input: one '<16 hex digits> <tlast>' line per 64-bit word (tb_stage5_txsidech.v writes sim/rx_dma.txt).
Driver layout (sdr.c): +0 tsft low u32, +4 tsft high u32, +8 rssi_half_db u16, +10 agc/pkt-exist u16, +12 len u16,
+14 rate_idx u16, +16 MPDU (len bytes). fcs_ok = bit 7 of the byte at 16+len-1 (rx_intf puts {fcs_ok, pkt_sn} there).
"""
import struct
import sys
from pathlib import Path

RX_BD_BUF_SIZE = 2048     # shortcut: sdr.c's buffer size is not checked here, only used for the len_overflow test; check sdr.h


def decode(buf):
    tsft_lo, tsft_hi, rssi, flags, ln, rate = struct.unpack_from("<IIHHHH", buf, 0)
    len_overflow = ln > RX_BD_BUF_SIZE - 16
    fcs_byte = 0 if len_overflow or 16 + ln > len(buf) else buf[16 + ln - 1]
    rate_idx = rate & 0x1F
    content_ok = ln >= 14 and not len_overflow and 8 <= rate_idx <= 23
    return {
        "tsft": tsft_lo | tsft_hi << 32, "rssi_half_db": rssi, "agc_pkt_exist": flags, "len": ln,
        "rate_idx": rate_idx, "ht": bool(rate & 0x10), "short_gi": bool(rate & 0x20),
        "fcs_byte": fcs_byte, "fcs_ok": bool(fcs_byte & 0x80), "pkt_sn": fcs_byte & 0x7F, "content_ok": content_ok,
        "mpdu": buf[16:16 + ln],
    }


def split_frames(buf):
    """Board rx_dma.bin (all frames back to back) -> list of frame buffers. Each frame = 16-byte header + len, padded to 8."""
    out, off = [], 0
    while off + 16 <= len(buf):
        ln = struct.unpack_from("<H", buf, off + 12)[0]
        if ln == 0:
            break
        end = off + 16 + -(-ln // 8) * 8
        out.append(buf[off:end])
        off = end
    return out


def main():
    p = Path(sys.argv[1])
    if p.suffix == ".bin":                     # binary file from the board (pynq_rx.py), not text
        frames = split_frames(p.read_bytes())
        ds = [decode(f) for f in frames]
        print(f"{len(frames)} frames, lengths {sorted({d['len'] for d in ds})}, fcs_ok {sum(d['fcs_ok'] for d in ds)}/{len(ds)}, "
              f"content_ok {sum(d['content_ok'] for d in ds)}/{len(ds)}")
        return
    words = [int(l.split()[0], 16) for l in p.read_text().split("\n") if l.strip()]
    buf = b"".join(struct.pack("<Q", w) for w in words)
    d = decode(buf)
    print(f"{len(words)} DMA words ({len(buf)} bytes)")
    for k in ("tsft", "rssi_half_db", "agc_pkt_exist", "len", "rate_idx", "ht", "short_gi", "content_ok", "pkt_sn"):
        print(f"  {k:14s} {d[k]}")
    print(f"  fcs byte       0x{d['fcs_byte']:02x} -> fcs_ok = {int(d['fcs_ok'])}")
    if not d["content_ok"]:
        print("driver: content_ok is false -> frame not passed to mac80211")
    elif d["fcs_ok"]:
        print("driver: passes the frame to mac80211 (ieee80211_rx_irqsafe), FCS good")
    else:
        print("driver: passes the frame to mac80211 with RX_FLAG_FAILED_FCS_CRC (mac80211 drops it unless a monitor interface wants failed frames)")


if __name__ == "__main__":
    main()
