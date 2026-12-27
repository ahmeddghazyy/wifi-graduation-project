"""RF CHECK on a laptop: decodes the FPGA's 802.11n packets from an int16 I,Q file, no GNU Radio WiFi blocks.

The board's tx_iq.bin holds 802.11n HT-mixed frames (20 MHz, short GI, MCS from HT-SIG), which gr-ieee802-11 cannot
decode (it only knows 802.11a/g/p). This script is a small numpy receiver for exactly those frames, so the RF part
(USRP + antenna + air) can be tested on the laptops without the FPGA:

    python3 rf_check.py decode tx_iq.bin                       the board's own file: every packet must pass FCS
    python3 rf_check.py decode /dev/shm/rx_raw.bin             a recording from ow_rx_headless.py record
    python3 rf_check.py simulate tx_iq.bin sim.bin --snr 20    tx_iq.bin through a fake channel (test without USRPs)

For each packet it prints SNR (from the L-LTF), CFO, the MCS and length from HT-SIG, EVM of the data symbols and
whether the FCS (CRC-32) is correct. Same packet finder as ow_rx_headless.py "cut".
"""
import argparse
import zlib

import numpy as np

from ow_rx_headless import QUIET, moving_power

FS = 20e6
# L-LTF on subcarriers -26..26, HT-LTF on -28..28 (802.11-2016 eq. 19-23 and 19-38)
LLTF = np.array([1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1, 1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1, 0,
                 1, -1, -1, 1, 1, -1, 1, -1, 1, -1, -1, -1, -1, -1, 1, 1, -1, -1, 1, -1, 1, -1, 1, 1, 1, 1], float)
HTLTF = np.r_[1, 1, LLTF, -1, -1]
PILOT_K = np.array([-21, -7, 7, 21])
LEG_DATA = np.array([k for k in range(-26, 27) if k != 0 and k not in PILOT_K])     # 48
HT_DATA = np.array([k for k in range(-28, 29) if k != 0 and k not in PILOT_K])      # 52
# MCS (1 spatial stream): bits per subcarrier, code rate
MCS = {0: (1, 1, 2), 1: (2, 1, 2), 2: (2, 3, 4), 3: (4, 1, 2), 4: (4, 3, 4), 5: (6, 2, 3), 6: (6, 3, 4), 7: (6, 5, 6)}
PUNCT = {(1, 2): [1, 1], (2, 3): [1, 1, 1, 0], (3, 4): [1, 1, 1, 0, 0, 1], (5, 6): [1, 1, 1, 0, 0, 1, 1, 0, 0, 1]}
# Gray levels per axis, bit 0 first (802.11-2016 tables 17-9..17-12)
LEVELS = {1: {(0,): -1, (1,): 1},
          2: {(0, 0): -3, (0, 1): -1, (1, 1): 1, (1, 0): 3},
          3: {(0, 0, 0): -7, (0, 0, 1): -5, (0, 1, 1): -3, (0, 1, 0): -1,
              (1, 1, 0): 1, (1, 1, 1): 3, (1, 0, 1): 5, (1, 0, 0): 7}}
NORM = {1: 1.0, 2: np.sqrt(2), 4: np.sqrt(10), 6: np.sqrt(42)}


def scrambler_seq(first7, n):
    """Scrambler output (x^7 + x^4 + 1) from its first 7 bits: s[i] = s[i-7] ^ s[i-4]."""
    s = np.zeros(n, np.uint8)
    s[:7] = first7
    for i in range(7, n):
        s[i] = s[i - 7] ^ s[i - 4]
    return s


POLARITY = 1 - 2 * scrambler_seq([0, 0, 0, 0, 1, 1, 1], 127).astype(int)   # pilot polarity p0..p126


def parity(x):
    x = np.asarray(x)
    p = np.zeros_like(x)
    for i in range(7):
        p ^= (x >> i) & 1
    return p


_NS = np.arange(64)
_PREV = [((_NS & 31) << 1) | b for b in (0, 1)]                       # the two predecessors of each state
_SIGN = []                                                            # +1 = coded bit 0, for (A, B) on each branch
for _p in _PREV:
    reg = ((_NS >> 5) << 6) | _p
    _SIGN.append((1 - 2 * parity(reg & 0o133), 1 - 2 * parity(reg & 0o171)))


def conv_encode(bits):
    """802.11 rate-1/2 encoder (133, 171 octal) -> A0 B0 A1 B1 ... (used by the self test)."""
    state, out = 0, []
    for u in bits:
        reg = (int(u) << 6) | state
        out += [parity(reg & 0o133), parity(reg & 0o171)]
        state = reg >> 1
    return np.array(out, np.uint8)


def viterbi(llr):
    """Soft Viterbi, llr = A0 B0 A1 B1 ... (>0 means bit 0) -> decoded bits. Starts in state 0."""
    la, lb = llr[0::2], llr[1::2]
    n = len(la)
    pm = np.full(64, -1e30)
    pm[0] = 0.0
    dec = np.zeros((n, 64), bool)
    (a0, b0), (a1, b1) = _SIGN
    p0, p1 = _PREV
    for i in range(n):
        c0 = pm[p0] + a0 * la[i] + b0 * lb[i]
        c1 = pm[p1] + a1 * la[i] + b1 * lb[i]
        d = c1 > c0
        dec[i] = d
        pm = np.where(d, c1, c0)
        pm -= pm.max()
    bits = np.zeros(n, np.uint8)
    s = int(np.argmax(pm))
    for i in range(n - 1, -1, -1):
        bits[i] = s >> 5
        s = int(_PREV[1][s] if dec[i, s] else _PREV[0][s])
    return bits


def interleave_map(ncbps, nbpsc, ncol, nrow):
    """j[k]: position on the air of coded bit k (802.11-2016 eq. 17-17/17-18 and 19-75/19-76)."""
    k = np.arange(ncbps)
    s = max(nbpsc // 2, 1)
    i = nrow * (k % ncol) + k // ncol
    return s * (i // s) + (i + ncbps - (ncol * i // ncbps)) % s


def demap(y, nbpsc, w):
    """Equalized symbols -> max-log LLRs (>0 means 0), bit order b0..b(n-1) per subcarrier, I bits then Q bits."""
    y = np.asarray(y) * NORM[nbpsc]
    axes = [y.real] if nbpsc == 1 else [y.real, y.imag]
    per = max(nbpsc // 2, 1)
    tab = LEVELS[per]
    out = np.zeros((len(y), nbpsc))
    for a, v in enumerate(axes):
        d = {bits: (v - lvl) ** 2 for bits, lvl in tab.items()}
        for b in range(per):
            d0 = np.min([dd for bits, dd in d.items() if bits[b] == 0], axis=0)
            d1 = np.min([dd for bits, dd in d.items() if bits[b] == 1], axis=0)
            out[:, a * per + b] = (d1 - d0) * w
    return out.ravel()


def nearest(y, nbpsc):
    """Closest constellation point (for EVM)."""
    y = np.asarray(y) * NORM[nbpsc]
    lv = np.array(sorted(LEVELS[max(nbpsc // 2, 1)].values()), float)
    q = lambda v: lv[np.argmin(np.abs(v[:, None] - lv[None, :]), axis=1)]
    pts = q(y.real) if nbpsc == 1 else q(y.real) + 1j * q(y.imag)
    return pts / NORM[nbpsc]


def fft64(x, start):
    """64-point FFT of x[start:start+64] -> dict-like array indexed by subcarrier k (use [k % 64])."""
    return np.fft.fft(x[start:start + 64])


LTF_TIME = np.fft.ifft(np.fft.ifftshift(np.r_[np.zeros(6), LLTF, np.zeros(5)]))   # one L-LTF symbol, 64 samples


def decode_sig_bits(syms, H, ks, rotate):
    """BPSK SIG symbols (L-SIG: rotate=False, HT-SIG: QBPSK rotate=True) -> decoded bits."""
    jmap = interleave_map(48, 1, 16, 3)
    llr = []
    for Y in syms:
        e = Y[ks % 64] / H[ks % 64]
        v = (e.imag if rotate else e.real)
        rx = -v * np.abs(H[ks % 64]) ** 2
        llr.append(rx[jmap])                    # coded bit k sits on air position j[k]
    return viterbi(np.concatenate(llr))


def receive(x, start):
    """One packet: x complex, start = first STF sample (rough). -> dict of results."""
    r = {"start": int(start)}
    # coarse CFO from the STF (16-sample period), then fine timing on the L-LTF
    a = max(start + 16, 0)
    seg = x[a:a + 128]
    cfo = -np.angle(np.sum(seg[16:] * np.conj(seg[:-16]))) / (2 * np.pi * 16) * FS
    n = np.arange(len(x))
    lo, hi = max(start - 100, 0), min(start + 400, len(x) - 400)
    if hi <= lo:
        return None
    w = x[lo:hi + 200] * np.exp(2j * np.pi * cfo / FS * n[lo:hi + 200])
    c = np.abs(np.correlate(w, LTF_TIME, "valid"))
    c2 = c[:-64] + c[64:]
    t1 = lo + int(np.argmax(c2))                    # first L-LTF symbol start
    p0 = t1 - 192                                   # packet start (STF 160 + LTF GI 32)
    seg = x[t1:t1 + 128] * np.exp(2j * np.pi * cfo / FS * n[t1:t1 + 128])
    cfo += -np.angle(np.sum(seg[64:] * np.conj(seg[:64]))) / (2 * np.pi * 64) * FS
    if p0 < 0 or p0 + 720 > len(x):
        return None
    y = x[p0:] * np.exp(2j * np.pi * cfo / FS * np.arange(len(x) - p0))
    back = 2                                        # FFT window 2 samples into the GI (same for every symbol)
    Y1, Y2 = fft64(y, 192 - back), fft64(y, 256 - back)
    lk = np.arange(-26, 27)
    L = np.zeros(64)
    L[lk % 64] = LLTF
    Hl = np.zeros(64, complex)
    m = L != 0
    Hl[m] = (Y1[m] + Y2[m]) / 2 / L[m]
    noise = np.mean(np.abs(Y1[m] - Y2[m]) ** 2) / 2 + 1e-12
    sig = np.mean(np.abs(Hl[m]) ** 2)
    r.update(cfo_hz=cfo, snr_db=10 * np.log10(max(sig / noise, 1e-3)), start=int(p0))
    lsig = decode_sig_bits([fft64(y, 336 - back)], Hl, LEG_DATA, False)[:24]
    rate = "".join(map(str, lsig[:4]))
    r["lsig_len"] = int(sum(int(b) << i for i, b in enumerate(lsig[5:17])))
    r["lsig_ok"] = (lsig[:17].sum() % 2 == lsig[17]) and rate == "1101"
    hs = decode_sig_bits([fft64(y, 416 - back), fft64(y, 496 - back)], Hl, LEG_DATA, True)
    crc = ht_sig_crc(hs[:34])
    r["htsig_ok"] = bool(np.all(crc == hs[34:42]))
    mcs = int(sum(int(b) << i for i, b in enumerate(hs[:7])))
    length = int(sum(int(b) << i for i, b in enumerate(hs[8:24])))
    sgi = int(hs[31])
    r.update(mcs=mcs, length=length, sgi=sgi, cbw40=int(hs[7]))
    if not r["htsig_ok"] or mcs not in MCS or r["cbw40"] or length == 0:
        r["fcs_ok"] = False
        return r
    # HT-LTF channel (56 subcarriers), averaged with the L-LTF where both exist
    Yh = fft64(y, 656 - back)
    hk = np.arange(-28, 29)
    Lh = np.zeros(64)
    Lh[hk % 64] = HTLTF
    mh = Lh != 0
    H = np.zeros(64, complex)
    H[mh] = Yh[mh] / Lh[mh]
    H[m] = (2 * Hl[m] + H[m]) / 3
    nbpsc, rn, rd = MCS[mcs]
    ncbps, ndbps = 52 * nbpsc, 52 * nbpsc * rn // rd
    nsym = -(-(16 + 8 * length + 6) // ndbps)
    slen, gi = (72, 8) if sgi else (80, 16)
    if p0 + 720 + nsym * slen > len(x):
        r["fcs_ok"] = False
        return r
    jmap = interleave_map(ncbps, nbpsc, 13, 4 * nbpsc)
    psi = np.array([1, 1, 1, -1])
    llrs, err, ref = [], 0.0, 0.0
    dk = HT_DATA % 64
    for s in range(nsym):
        Y = fft64(y, 720 + s * slen + gi - back)
        pil = psi[(s + np.arange(4)) % 4] * POLARITY[(s + 3) % 127]
        ph = np.angle(np.sum(Y[PILOT_K % 64] * np.conj(H[PILOT_K % 64] * pil)))
        e = Y[dk] * np.exp(-1j * ph) / H[dk]
        q = nearest(e, nbpsc)
        err += np.sum(np.abs(e - q) ** 2)
        ref += np.sum(np.abs(q) ** 2)
        rx = demap(e, nbpsc, np.abs(H[dk]) ** 2 / noise)
        llrs.append(rx[jmap])
    r["evm_db"] = 10 * np.log10(err / ref + 1e-12)
    llr = np.concatenate(llrs)
    mask = np.resize(PUNCT[(rn, rd)], 2 * nsym * ndbps).astype(bool)
    full = np.zeros(len(mask))
    full[mask] = llr[:mask.sum()]
    bits = viterbi(full)
    sc = scrambler_seq(bits[:7], len(bits))
    data = bits ^ sc
    psdu = np.packbits(data[16:16 + 8 * length], bitorder="little").tobytes()
    r["fcs_ok"] = len(psdu) > 4 and zlib.crc32(psdu[:-4]) == int.from_bytes(psdu[-4:], "little")
    r["psdu"] = psdu
    return r


def ht_sig_crc(bits):
    """8-bit CRC of HT-SIG (802.11-2016 19.3.9.4.4): x^8 + x^2 + x + 1, register preset to ones, output inverted."""
    c = [1] * 8
    for b in bits:
        fb = int(b) ^ c[7]
        c = [fb, c[0] ^ fb, c[1] ^ fb] + c[2:7]
    return np.array([1 - v for v in c[::-1]], np.uint8)


def find_packets(iq, thresh_db=10.0, min_len=400, pct=5):
    """Same as ow_rx_headless.find_packets, but the noise floor is the 5th percentile, not the 20th: the board's
    tx_iq.bin is 91 % packets, so its 20th percentile is signal and nothing would be found."""
    floor = max(float(np.median([np.percentile(m, pct) for _, m in moving_power(iq)])), 1.0)
    thr = floor * 10 ** (thresh_db / 10.0)
    runs = []
    for s, m in moving_power(iq):
        e = np.flatnonzero(np.diff(np.concatenate([[0], (m > thr).astype(np.int8), [0]])))
        for a, b in zip(e[::2], e[1::2]):
            if runs and s + a - runs[-1][1] < QUIET:
                runs[-1][1] = s + b
            else:
                runs.append([s + a, s + b])
    return floor, [(a, b) for a, b in runs if b - a >= min_len]


def load(path):
    iq = np.fromfile(path, np.int16).reshape(-1, 2)
    return iq, (iq[:, 0] + 1j * iq[:, 1]).astype(np.complex64) / 32768


def mac(b):
    return ":".join("%02x" % v for v in b)


def cmd_decode(a):
    iq, x = load(a.iq)
    floor, packets = find_packets(iq, a.thresh_db, a.min_len)
    print("%s: %d samples (%.2f s at 20 Msps), %d bursts above noise+%.0f dB" % (
        a.iq, len(x), len(x) / FS, len(packets), a.thresh_db))
    print(" #   start      SNR   CFO kHz  MCS  len   EVM dB  FCS  src MAC            seq")
    rows = []
    if a.lens:
        want = [int(v) for v in a.lens.split(",")]
        n0 = len(packets)
        packets = [(s, e) for s, e in packets if any(abs((e - s) - w) <= 200 for w in want)]
        print("%d of %d bursts have the length of our packets (%s samples, +-200)" % (len(packets), n0, a.lens))
    if a.max and len(packets) > a.max:
        print("decoding only the first %d bursts (--max)" % a.max)
        packets = packets[:a.max]
    for i, (s, e) in enumerate(packets):
        r = receive(x, s)
        if r is None:
            continue
        rows.append(r)
        ok = r.get("fcs_ok")
        p = r.get("psdu", b"")
        src = mac(p[10:16]) if ok else ""
        seq = ((p[22] | p[23] << 8) >> 4) if ok else ""
        print("%3d %8d %6.1f %8.1f   %s %5s  %6s  %-4s %s %s" % (
            i, r["start"], r["snr_db"], r["cfo_hz"] / 1e3,
            r["mcs"] if r["htsig_ok"] else "? ", r["length"] if r["htsig_ok"] else "",
            "%.1f" % r["evm_db"] if "evm_db" in r else "", "OK" if ok else "bad", src, seq))
    good = [r for r in rows if r.get("fcs_ok")]
    ht = [r for r in rows if r.get("htsig_ok")]
    print("\n%d bursts, %d with a valid HT-SIG, %d passed FCS" % (len(rows), len(ht), len(good)))
    if ht:
        snr = np.median([r["snr_db"] for r in ht])
        evm = [r["evm_db"] for r in ht if "evm_db" in r]
        print("median SNR %.1f dB, median EVM %s" % (snr, "%.1f dB" % np.median(evm) if evm else "-"))
        mcs = sorted(set(r["mcs"] for r in ht))
        print("MCS seen: %s.  802.11n needs EVM below: MCS7 -27 dB, MCS5 -22, MCS4 -19, MCS3 -16, MCS1 -10 dB" % mcs)


def cmd_simulate(a):
    """tx_iq.bin -> what a USRP might record: delay, CFO, phase, 2-tap multipath, noise at a.snr dB, int16."""
    rng = np.random.default_rng(a.seed)
    _, x = load(a.iq)
    on = np.abs(x) > 0
    p_sig = np.mean(np.abs(x[on]) ** 2)
    y = np.concatenate([np.zeros(a.delay, complex), x, np.zeros(1000, complex)])
    y = y + 0.3 * np.exp(1j * 1.0) * np.r_[0, 0, 0, y[:-3]]                  # echo 150 ns later, -10 dB
    y *= np.exp(2j * np.pi * a.cfo / FS * np.arange(len(y)) + 1j * rng.uniform(0, 2 * np.pi)) * a.gain
    sigma = np.sqrt(p_sig * a.gain ** 2 * 1.09 / 10 ** (a.snr / 10) / 2)
    y += sigma * (rng.standard_normal(len(y)) + 1j * rng.standard_normal(len(y)))
    out = np.empty((len(y), 2), np.int16)
    out[:, 0] = np.clip(np.round(y.real * 32768), -32768, 32767)
    out[:, 1] = np.clip(np.round(y.imag * 32768), -32768, 32767)
    out.tofile(a.out)
    print("wrote %s: SNR %.1f dB, CFO %.0f Hz, delay %d samples" % (a.out, a.snr, a.cfo, a.delay))


def main():
    ap = argparse.ArgumentParser(description="decode the FPGA's 802.11n packets from int16 I,Q files (RF test)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("decode", help="int16 I,Q file (tx_iq.bin, rx_iq.bin or a raw recording) -> per-packet report")
    d.add_argument("iq")
    d.add_argument("--thresh-db", type=float, default=10.0, help="burst = power this far above the noise floor")
    d.add_argument("--min-len", type=int, default=400, help="shorter bursts are ignored (samples)")
    d.add_argument("--lens", default="", help="decode only bursts this long, e.g. 3888,1943 (skips other WiFi traffic)")
    d.add_argument("--max", type=int, default=300, help="decode at most this many bursts (0 = all; ~0.1 s each)")
    s = sub.add_parser("simulate", help="tx_iq.bin through a fake channel -> int16 file like a recording")
    s.add_argument("iq")
    s.add_argument("out")
    s.add_argument("--snr", type=float, default=25.0)
    s.add_argument("--cfo", type=float, default=30e3, help="Hz (two N210s: up to about +-30 kHz at 5.2 GHz)")
    s.add_argument("--delay", type=int, default=5000)
    s.add_argument("--gain", type=float, default=0.3, help="amplitude scale of the received signal")
    s.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    {"decode": cmd_decode, "simulate": cmd_simulate}[a.cmd](a)


if __name__ == "__main__":
    main()
