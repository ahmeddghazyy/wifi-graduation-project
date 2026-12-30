#!/usr/bin/env python3
"""report_en.md / report_ar.md + pictures -> WiFi_FPGA_Report_English.pdf / _Arabic.pdf (needs brave-browser and python3-markdown). Usage: python3 build.py [en] [ar]"""
import base64, html, io, json, os, re, signal, socket, struct, subprocess, sys, tempfile, time, urllib.request, markdown
from PIL import Image
H = os.path.dirname(os.path.abspath(__file__)) + "/"; P = os.path.dirname(H.rstrip("/")) + "/fpga_link/"
FIXED, STRONG, WEAK = P + "results/20261227_164056/", P + "results_updated/20261230_142243/", P + "results_updated/20261230_142912/"


def img(p, cap="", crop=0):
    im = Image.open(p)
    if crop: im = im.crop((0, crop, im.width, im.height))
    b = io.BytesIO(); im.save(b, "PNG")
    return f'<figure{"" if cap else " class=w"}><img src="data:image/png;base64,{base64.b64encode(b.getvalue()).decode()}">' + (f"<figcaption>{cap}</figcaption>" if cap else "") + "</figure>"


def luts():
    rows=[("t",57447,"WiFi + AES","sum of the two designs"),("s",-9747,"SmartConnect","removed"),("t",47700,"wifi_aes","first merge"),("s",-6845,"AES core","smaller"),("t",40855,"wifi_aes_small","current design")]
    y=lambda v:290-v/60000*240
    s='<svg viewBox="0 0 760 335" font-size="13" font-family="Noto Sans,DejaVu Sans,sans-serif" text-anchor="middle">'; run=0
    for i,(k,v,a,b) in enumerate(rows):
        x=48+136*i; c=x+44
        if k=="t": hi,lo,run=v,0,v
        else: hi,lo=run,run+v; run=lo
        s+=f'<rect x="{x}" y="{y(hi)}" width="88" height="{y(lo)-y(hi)}" fill="{"#deddd6" if k=="t" else "#63c365"}"/>'
        if i<4: s+=f'<line x1="{x+88}" x2="{x+136}" y1="{y(run)}" y2="{y(run)}" stroke="#aaa" stroke-dasharray="2 3"/>'
        if k=="t": s+=f'<text x="{c}" y="{y(v)+44}" font-weight="600">{v:,}</text><text x="{c}" y="{y(v)+62}" font-size="11.5">{v/532:.1f}%</text>'
        else: s+=f'<text x="{c}" y="{y(lo)+18}" font-weight="600">−{-v:,}</text>'
        s+=f'<text x="{c}" y="309" font-size="11.5">{a}</text><text x="{c}" y="325" font-size="10.5" fill="#666">{b}</text>'
    s+=f'<line x1="40" x2="728" y1="290" y2="290" stroke="#aaa"/><line x1="40" x2="728" y1="{y(53200)}" y2="{y(53200)}" stroke="#777" stroke-width="1.5" stroke-dasharray="6 4"/><text x="728" y="{y(53200)-8}" text-anchor="end" font-size="11.5" fill="#555">53,200 LUTs: the whole chip</text></svg>'
    return f'<figure>{s}<figcaption>LUTs used, from Vivado 2022.2 reports after routing. The first bar is the sum of two separate designs.</figcaption></figure>'


def adapt(cap):
    """Modulation and SNR of every block of both transmissions, from trace.json, on one time axis."""
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    import matplotlib; matplotlib.rcParams["font.family"] = ["Noto Sans", "DejaVu Sans"]
    names = ("BPSK 1/2", "QPSK 1/2", "QPSK 3/4", "16-QAM 1/2", "16-QAM 3/4", "64-QAM 2/3", "64-QAM 3/4", "64-QAM 5/6"); INK, SOFT, GRID = "#191919", "#666666", "#e4e4e4"
    fig = Figure(figsize=(9.6, 5.6), dpi=200, facecolor="white"); FigureCanvasAgg(fig)
    a = fig.add_axes((.155, .56, .82, .36)); b = fig.add_axes((.155, .10, .82, .33))
    for d, color, mark, label in ((STRONG, "#257de0", "o", "1 m (14:22)"), (WEAK, "#f47230", "s", "8 m (14:29)")):
        t = json.load(open(d + "trace.json")); tr = t["trace"]; x = [q["t"] for q in tr]; k = [q["mcs"] for q in tr]
        a.plot(x + [t["total"]], k + k[-1:], color=color, lw=2, drawstyle="steps-post"); a.plot(x, k, mark, color=color, ms=5.5, mec="white", mew=.7)
        b.plot(x, [q["snr"] for q in tr], color=color, lw=2, marker=mark, ms=5.5, mec="white", mew=.7)
        a.plot([], [], color=color, lw=2, marker=mark, ms=5.5, label=label); a.axvline(t["total"], color=color, lw=1, ls=(0, (3, 3)))
        a.annotate("finished at %.2f s" % t["total"], (t["total"], 3.35), xytext=(-5, 0), textcoords="offset points", ha="right", va="center", fontsize=9.5, color=INK)
    a.set_ylim(2.8, 7.4); a.set_yticks(range(3, 8)); a.set_yticklabels(["MCS%d  %s" % (i, names[i]) for i in range(3, 8)])
    b.set_ylim(18, 42); b.set_ylabel("SNR (dB)", color=SOFT); b.set_xlabel("seconds since the send command; one point = one block and its Block ACK", color=SOFT)
    a.set_title("Modulation of every block", loc="left", fontsize=11.5, color=INK); b.set_title("SNR reported in the Block ACK", loc="left", fontsize=11.5, color=INK)
    a.legend(loc="lower right", bbox_to_anchor=(1.01, .99), ncol=2, frameon=False, fontsize=10, labelcolor=INK)
    for x in (a, b):
        x.set_xlim(-.2, 14.6); x.grid(color=GRID, lw=.8); x.set_axisbelow(True); x.tick_params(colors=SOFT, labelsize=9.5, length=0)
        for s in ("top", "right"): x.spines[s].set_visible(False)
        for s in ("left", "bottom"): x.spines[s].set_color(GRID)
    for l in a.get_yticklabels(): l.set_color(INK)
    fig.savefig(H + "img/adaptive_comparison.png")
    return img(H + "img/adaptive_comparison.png", cap)


CSS = """@page{size:A4;margin:16mm 16mm 18mm}
body{font-family:'Noto Sans','DejaVu Sans',sans-serif;font-size:10.2pt;line-height:1.55;color:#1b1b1b;margin:0}
h1{font-size:19pt;margin:0 0 2mm;line-height:1.5}h1+p{color:#666;margin-top:0}
h2{font-size:14pt;margin:8mm 0 2mm;border-bottom:1px solid #ccc;padding-bottom:1mm}h3{font-size:11.5pt;margin:5mm 0 2mm}
h2,h3{break-after:avoid}p{margin:0 0 3mm;orphans:2;widows:2}
table{border-collapse:collapse;width:100%;margin:2mm 0 4mm;font-size:9.2pt;line-height:1.55}
th{background:#eef2f7}td,th{border:1px solid #cfd4da;padding:1mm 2.2mm;text-align:left;vertical-align:top}
thead{display:table-header-group}tr,figure{break-inside:avoid}figure{margin:3mm 0 4mm;text-align:center}
img,svg{width:84%}figure.w img{width:100%}figcaption{font-size:8.6pt;color:#555}li{margin-bottom:1.5mm}"""


def english():
    md = open(H + "report_en.md").read()
    for k, v in {"DIAGRAM": img(H + "img/diagram.png", "The path of a file from the transmit board to the receive board, on the fixed-rate link. It is encrypted before it goes on the air.", 72),
                 "TIMELINE": img(H + "img/timeline.png", "Fixed-rate link, 27 December 2026, 16:40, in ms from the send command. The 10 images were ready after 1.4 seconds; the video took the rest.", 72),
                 "LUTS": luts(), "COMPARISON": img(FIXED + "comparison.png"), "REPORT": img(FIXED + "report.png"), "ADAPT": adapt("At 8 m, the modulation goes down when the SNR falls and up again when it recovers. 30 December 2026."),
                 "STRONG": img(STRONG + "report.png", "1 m, 14:22: 64-QAM 5/6 in every block."), "WEAK": img(WEAK + "report.png", "8 m, 14:29: three changes between 64-QAM 2/3 and 16-QAM 3/4.")}.items():
        assert md.count(f"@@{k}@@") == 1, k; md = md.replace(f"@@{k}@@", v)
    return f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Encrypted WiFi Link on FPGA: Technical Report</title><style>{CSS}</style></head><body>{markdown.markdown(md, extensions=["tables", "sane_lists"])}</body></html>'


def ltr(page):
    """Every English term or number in <bdi>, so that it keeps its order inside the Arabic lines."""
    tok = r"[A-Za-z0-9µ_+\-−.,:/%=~]+"
    run = re.compile(rf"(?<![A-Za-z0-9])(?:[A-Za-z0-9µ+\-−]{tok}|[A-Za-z0-9]|\({tok}(?: {tok})*\))(?: (?:{tok}|\({tok}(?: {tok})*\)))*")
    def one(m):
        s = m.group(0); core = s.rstrip(".,:")
        return html.escape(s) if not re.search(r"[A-Za-z0-9]", core) else f'<bdi dir="ltr">{html.escape(core)}</bdi>{s[len(core):]}'
    return "".join(p if p.startswith("<") else run.sub(one, html.unescape(p)) for p in re.split(r"(<[^>]*>)", page))


def arabic():
    md = open(H + "report_ar.md").read()
    for k, v in {"DIAGRAM": img(H + "img/diagram.png", "مسار الملف من بورد الإرسال لبورد الاستقبال، على اللينك الثابت", 72), "TIMELINE": img(H + "img/timeline.png", "اللينك الثابت، 27 ديسمبر 2026 الساعة 16:40. الصفر هو لحظة أمر الإرسال", 72),
                 "LUTS": img(H + "img/luts_ar.png", "تقارير Vivado 2022.2 بعد الـrouting، والعمود الأول جمع تصميمين منفصلين", 72), "COMPARISON": img(FIXED + "comparison.png"), "REPORT": img(FIXED + "report.png"),
                 "ADAPT": adapt("على 8 متر، الـmodulation بتنزل لما الـSNR ينزل، وبترجع لما يتحسن. 30 ديسمبر 2026"),
                 "STRONG": img(STRONG + "report.png", "1 متر، الساعة 14:22: 64-QAM 5/6 في كل الـblocks"), "WEAK": img(WEAK + "report.png", "8 متر، الساعة 14:29: تلات تغييرات بين 64-QAM 2/3 و16-QAM 3/4")}.items():
        assert md.count(f"@@{k}@@") == 1, k; md = md.replace(f"@@{k}@@", v)
    css = CSS.replace("text-align:left", "text-align:right").replace("'Noto Sans'", "'Noto Sans Arabic'").replace("line-height:1.55;color", "line-height:1.75;color")
    return f'<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><title>تقرير لينك الـWiFi المشفّر على الـFPGA</title><style>{css}</style></head><body>{ltr(markdown.markdown(md, extensions=["tables", "sane_lists"]))}</body></html>'


def pdf(page, out, port=9378):
    """Print with the browser's own protocol: the plain --print-to-pdf hangs on this laptop."""
    d = tempfile.mkdtemp(prefix="report_"); open(d + "/r.html", "w").write(page)
    p = subprocess.Popen(["brave-browser", "--headless=new", "--no-first-run", "--disable-gpu", "--password-store=basic", "--user-data-dir=" + d + "/profile", "--remote-debugging-port=%d" % port, "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    def ask(u, m="GET"): return json.load(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:%d%s" % (port, u), method=m), timeout=5))
    try:
        for _ in range(40):
            try: ask("/json/version"); break
            except Exception: time.sleep(.4)
        t = ask("/json/new?file://" + d + "/r.html", "PUT"); time.sleep(2.5); s = socket.create_connection(("127.0.0.1", port), 30); s.settimeout(40)
        s.sendall(("GET %s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (t["webSocketDebuggerUrl"].split(str(port), 1)[1], port, base64.b64encode(os.urandom(16)).decode())).encode())
        f = s.makefile("rb"); l = f.readline(); assert b"101" in l, l
        while f.readline() != b"\r\n": pass
        foot = '<div style="font-size:8px;width:100%;text-align:center;color:#777"><span class="pageNumber"></span> / <span class="totalPages"></span></div>'
        m = json.dumps({"id": 1, "method": "Page.printToPDF", "params": {"printBackground": True, "preferCSSPageSize": True, "displayHeaderFooter": True, "headerTemplate": "<span></span>", "footerTemplate": foot}}).encode()
        k = os.urandom(4); s.sendall(b"\x81" + struct.pack(">BH", 0xFE, len(m)) + k + bytes(c ^ k[i % 4] for i, c in enumerate(m))); buf = b""
        while True:
            a, b = f.read(2); n = b & 127
            n = struct.unpack(">H", f.read(2))[0] if n == 126 else struct.unpack(">Q", f.read(8))[0] if n == 127 else n
            buf += f.read(n)
            if a & 128:
                r = json.loads(buf); buf = b""
                if r.get("id") == 1: break
        open(out, "wb").write(base64.b64decode(r["result"]["data"])); s.close()
    finally: os.killpg(p.pid, signal.SIGTERM)


if __name__ == "__main__":
    for lang, make, name in (("en", english, "WiFi_FPGA_Report_English.pdf"), ("ar", arabic, "WiFi_FPGA_Report_Arabic.pdf")):
        if lang in (sys.argv[1:] or ["en", "ar"]): pdf(make(), H + name); print(H + name)
