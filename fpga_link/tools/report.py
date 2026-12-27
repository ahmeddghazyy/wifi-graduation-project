"""Everything a finished send leaves behind, in results/<time>/ :
  comparison.png              every file: before (original), encrypted as on the air, after (received)
  report.png, .txt, measured.json   the measured data: SNR per packet, packets per image, rates, bit errors, encryption
  before/ encrypted/ after/   the single pictures
The numbers come from the boards: times from link_turbo.py, SNR / BER / packets from measure.py on the RX board."""
import json, math, os, shutil
INK, SOFT, GRID, BLUE, ORANGE = "#191919", "#666666", "#e4e4e4", "#257de0", "#f47230"
MCS = ("BPSK 1/2", "QPSK 1/2", "QPSK 3/4", "16-QAM 1/2", "16-QAM 3/4", "64-QAM 2/3", "64-QAM 3/4", "64-QAM 5/6")
NDBPS, BPSC = (26, 52, 78, 104, 156, 208, 234, 260), (1, 2, 2, 4, 4, 6, 6, 6)
VIDEO = (".mp4", ".mkv", ".avi", ".mov", ".webm")


def name(f): return os.path.splitext(os.path.basename(f["image"]))[0]


def cipher_picture(data):
    """The encrypted bytes themselves as pixels."""
    from PIL import Image
    n = int((len(data) // 3) ** 0.5)
    return Image.frombytes("RGB", (n, n), data[:n * n * 3]).resize((n * 4, n * 4), Image.NEAREST)


def singles(folder, r, cipher):
    for d in ("before", "encrypted", "after"):
        os.makedirs(os.path.join(folder, d), exist_ok=True)
    for f in r["files"]:
        base = os.path.basename(f["image"])
        shutil.copy(f["image"], os.path.join(folder, "before", base)); shutil.copy(f["path"], os.path.join(folder, "after", base))
        if cipher.get(f["slot"]):
            cipher_picture(cipher[f["slot"]]).save(os.path.join(folder, "encrypted", name(f) + ".png"))


def qam_ber(snr_db, bpsc):
    """Uncoded bit error rate of Gray-mapped BPSK/QPSK/QAM in white noise."""
    q = lambda x: 0.5 * math.erfc(x / math.sqrt(2)); g = 10 ** (snr_db / 10)
    if bpsc == 1:
        return q(math.sqrt(2 * g))
    m = 2 ** bpsc
    return min(.5, 4 / bpsc * (1 - 1 / math.sqrt(m)) * q(math.sqrt(3 * g / (m - 1))))


def bit_errors(f):
    a, b = open(f["image"], "rb").read(), open(f["path"], "rb").read()
    return 8 * len(a) if len(a) != len(b) else sum(bin(x ^ y).count("1") for x, y in zip(a, b)) if a != b else 0


def numbers(r, m, prep):
    """All values of the report. m: the answer of measure.py or None; prep: preparation times of the files."""
    t, fs = r["tx"], r["files"]; bits = 8 * sum(f["bytes"] for f in fs)
    v = dict(files=len(fs), bits=bits, seconds=t["total"], goodput=bits / t["total"], busy=t["air"] / t["total"], rounds=t["rounds"], sent=t["packets"], errors=sum(map(bit_errors, fs)),
             again=t["packets"] - t["trace"][0]["packets"] if t.get("trace") else 0, repaired=sum(f["repaired"] for f in fs), dec=sum(f["decrypt"] or 0 for f in fs),
             enc=sum(p["encrypt"] or 0 for p in prep), prep=sum(p["total"] for p in prep), same=r["same"])
    if m:
        v.update(m=m, phy=NDBPS[m["mcs"]] * m["rate"] / 72)
        s = sorted(p[1] for p in m["points"] if p[3] >= 0)
        if s: v["snr"] = (s[0], s[len(s) // 2], s[-1])
        if "first_got" in m: v["per"] = 1 - m["first_got"] / m["first_sent"]
    return v


def text(v, title, first):
    e = lambda x: "n/a" if x is None else "0" if x == 0 else "< 1e-12" if x < 1e-12 else "%.2e" % x
    m = v.get("m"); L = ["TRANSFER   %s" % ("COMPLETE, ALL BYTES IDENTICAL" if v["same"] else "NOT IDENTICAL"),
         "  files               %d, %d bytes = %d bits" % (v["files"], v["bits"] // 8, v["bits"]),
         "  time                %.3f s (send command to final ACK; preparation not included)" % v["seconds"],
         "  preparation before  %.2f s on the TX board (encryption, parity, WiFi packets, IQ)" % v["prep"], "RATES"]
    if m:
        L.append("  PHY rate            %.2f Mbit/s  (802.11n MCS%d, %s, short GI, at %g MS/s)" % (v["phy"] / 1e6, m["mcs"], MCS[m["mcs"]], m["rate"] / 1e6))
    L.append("  goodput             %.2f Mbit/s  (file bits / time)" % (v["goodput"] / 1e6))
    L.append("  efficiency          %sair busy %.0f %% of the time" % ("%.1f %% of the PHY rate, " % (100 * v["goodput"] / v["phy"]) if m else "", 100 * v["busy"]))
    L += ["BIT ERRORS", "  BER of the result   %s  (measured: files compared bit by bit)" % e(v["errors"] / v["bits"])]
    if m and "first_got" in m:
        L += ["  BER without repair  %s  (measured: first transmission, no parity, no ARQ)" % e(m["ber_first"]),
              "  BER in the packets  %s  (measured after the Viterbi decoder, incl. damaged packets)" % e(m["ber_received"])]
        if "snr" in v:
            L.append("  channel BER         %s  (before the Viterbi decoder, estimated from the median SNR)" % e(qam_ber(v["snr"][1], BPSC[m["mcs"]])))
    L.append("PACKETS")
    if m and "first_got" in m:
        L.append("  first round         %d packets: %d good, %d damaged, %d not heard -> PER %.1f %%" % (m["first_sent"], m["first_got"], m["first_damaged"], m["first_missing"], 100 * v["per"]))
    L += ["  repaired            %d data packets rebuilt from the parity packets" % v["repaired"], "  ARQ                 %d round(s), %d packets sent again" % (v["rounds"], v["again"])]
    if m and "snr" in v:
        L += ["CHANNEL", "  SNR                 min %.1f / median %.1f / max %.1f dB (training symbols of every packet)" % v["snr"]]
        if m["cfo"] is not None:
            L += ["  frequency offset    %.0f Hz" % m["cfo"], "  received level      %.1f dBFS, noise %.1f dBFS" % (m["level"], m["noise"])]
        L.append("  carrier             %.0f MHz, %g MS/s" % (m["freq"] / 1e6, m["rate"] / 1e6))
    fs = [f for f in (m or {}).get("files", []) if "changed" in f]
    if v["enc"]:
        L += ["ENCRYPTION   AES-128-CTR in the FPGA", "  time                %.1f ms to encrypt (TX), %.1f ms to decrypt (RX), all files" % (v["enc"] * 1e3, v["dec"] * 1e3)]
        if fs:
            n = len(fs)
            L += ["  bits changed        %.2f %% of the file bits (ideal 50 %%)" % (100 * sum(f["changed"] for f in fs) / n),
                  "  entropy             %.4f bits/byte on the air (ideal 8), files %.4f" % (sum(f["entropy_cipher"] for f in fs) / n, sum(f["entropy_file"] for f in fs) / n)]
    L.append("BIT STREAM (first 128 bits of %s)" % title)
    b = "".join(format(x, "08b") for x in first[:16])
    return L + ["  " + b[:64], "  " + b[64:]]


def report(folder, r, m, prep, stamp, note=""):
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.ticker import MaxNLocator
    from PIL import Image
    v, fs = numbers(r, m, prep), r["files"]; L = text(v, os.path.basename(fs[0]["image"]), open(fs[0]["path"], "rb").read(16))
    with open(os.path.join(folder, "report.txt"), "w") as f:
        f.write("\n".join(([note] if note else []) + [stamp] + L) + "\n")
    if m:
        with open(os.path.join(folder, "measured.json"), "w") as f:
            json.dump(m, f)
    fig = Figure(figsize=(16, 8.8), dpi=100, facecolor="white"); FigureCanvasAgg(fig)
    fig.text(.5, .972, "%s   |   %s   |   %d file%s in %.3f s   |   goodput %.2f Mbit/s   |   BER of the result %s" % (stamp, "ALL IDENTICAL" if v["same"] else "NOT IDENTICAL",
             len(fs), "s" * (len(fs) > 1), v["seconds"], v["goodput"] / 1e6, "0" if not v["errors"] else "%.2e" % (v["errors"] / v["bits"])), ha="center", fontsize=14, fontweight="bold", color=INK)
    if note: fig.text(.5, .948, note, ha="center", fontsize=12, color="#b00000", fontweight="bold")
    def axes(box, title):
        ax = fig.add_axes(box); ax.set_title(title, fontsize=12, color=INK, loc="left", pad=26); ax.set_axisbelow(True); ax.tick_params(colors=SOFT, labelsize=10)
        for s in ("top", "right"): ax.spines[s].set_visible(False)
        for s in ("left", "bottom"): ax.spines[s].set_color(GRID)
        return ax
    pics = [f for f in fs if os.path.splitext(f["path"])[1].lower() not in VIDEO]
    ax = axes((.035, .53, .25, .335), "received image%s" % ("s" * (len(fs) > 1))); ax.axis("off")
    try:
        c = max(1, math.ceil(math.sqrt(len(pics)))); W = 240; rows = math.ceil(len(pics) / c); S = Image.new("RGB", (c * W, rows * W), "white")
        for i, f in enumerate(pics):
            im = Image.open(f["path"]).convert("RGB"); im.thumbnail((W - 8, W - 8)); S.paste(im, (i % c * W, i // c * W))
        ax.imshow(S)
    except (OSError, ValueError): ax.text(.5, .5, "not a picture", ha="center", color=SOFT)
    ax = axes((.335, .53, .30, .335), "SNR of every packet")
    if m and m["points"]:
        for state, color, mark, label in ((1, BLUE, "o", "received"), (0, ORANGE, "X", "lost, rebuilt or sent again")):
            p = [q for q in m["points"] if q[2] == state and q[3] >= 0]
            if p: ax.scatter([q[0] for q in p], [q[1] for q in p], s=34 if state else 52, c=color, marker=mark, linewidths=.6, edgecolors="white", label="%s (%d)" % (label, len(p)), zorder=3 - state)
        ax.set_xlabel("time since first packet (ms)", color=SOFT); ax.set_ylabel("SNR (dB)", color=SOFT); ax.grid(color=GRID, lw=.8)
        ax.legend(loc="lower left", bbox_to_anchor=(-.01, .99), ncol=2, fontsize=9.5, frameon=False, labelcolor=INK, handletextpad=.2)
    else: ax.text(.5, .5, "not measured", ha="center", color=SOFT, transform=ax.transAxes)
    ax = axes((.69, .53, .29, .335), "data packets per file, first transmission")
    if m and m.get("first_got") is not None:
        q = m["files"]; x = range(1, len(q) + 1); a = [f["got_data"] for f in q]; b = [f["data"] - f["got_data"] for f in q]
        w = min(.7, .12 * len(q) + .1); ax.bar(x, a, w, color=BLUE, label="received", edgecolor="white", linewidth=1.5); ax.bar(x, b, w, bottom=a, color=ORANGE, label="lost, rebuilt or sent again", edgecolor="white", linewidth=1.5)
        for i, f in zip(x, q):
            ax.text(i, f["data"], str(f["data"] - f["got_data"]) + (" lost" if len(q) < 4 else ""), ha="center", va="bottom", fontsize=10, color=INK)
        ax.set_xlim(.4, len(q) + .6); ax.set_xticks(list(x)) if len(q) <= 20 else ax.xaxis.set_major_locator(MaxNLocator(integer=True)); ax.set_ylim(0, max(f["data"] for f in q) * 1.12)
        ax.set_xlabel("file number (number above the bar = packets lost)", color=SOFT); ax.grid(axis="y", color=GRID, lw=.8)
        ax.legend(loc="lower left", bbox_to_anchor=(-.01, .99), ncol=2, fontsize=9.5, frameon=False, labelcolor=INK)
    else: ax.text(.5, .5, "not measured", ha="center", color=SOFT, transform=ax.transAxes)
    k = next(i for i, x in enumerate(L) if x == "PACKETS")            # two columns of text
    fig.text(.035, .435, "\n".join(L[:k]), family="DejaVu Sans Mono", fontsize=9.4, va="top", color=INK, linespacing=1.45)
    fig.text(.53, .435, "\n".join(L[k:]), family="DejaVu Sans Mono", fontsize=9.4, va="top", color=INK, linespacing=1.45)
    path = os.path.join(folder, "report.png"); fig.savefig(path); return path
