"""link_turbo.py, unchanged, with a stopwatch around every step. Started instead of it by tools/time_report.py; same options.

Every step becomes one line [name, start, end, extra] (time.time() of this board) in /dev/shm/link/times.jsonl.
Lines are kept in memory and written only after the final ACK (or READY / LOADED), so writing costs the transmission nothing."""
import functools
import json
import os
import time

BORN = time.time() - (float(open("/proc/uptime").read().split()[0]) - int(open("/proc/self/stat").read().rsplit(")", 1)[1].split()[19]) / os.sysconf("SC_CLK_TCK"))
import fastops
import link
import link_turbo as T

OUT, EV = "/dev/shm/link/times.jsonl", []


def flush():
    n = len(EV)
    with open(OUT, "a") as f:
        f.write("".join(json.dumps(x) + "\n" for x in EV[:n]))
    del EV[:n]


def timed(owner, name, label=None, extra=None, after=None):
    fn = getattr(owner, name)

    @functools.wraps(fn)
    def run(*a, **k):
        t = time.time()
        r = fn(*a, **k)
        EV.append([label or name, t, time.time(), extra(a, r) if extra else None])
        if after:
            after(a, r)
        return r
    setattr(owner, name, run)


def aes_parts(a, _):
    """Inside the encryption: IV on the ARM, then key + copy + DMA + AES core. crypt() returns its own time for DMA + core."""
    if not getattr(a[0].m, "timed", False):
        a[0].m.timed = True
        timed(a[0].m, "derive_iv")
        timed(a[0].e, "crypt", extra=lambda a, r: r[1])


for o, n in ((T, "free_dma_memory"), (link, "setup_board"), (link, "find_usrp"), (T.Fpga, "__init__"), (T.Radio, "__init__"), (T, "make_calls")):
    timed(o, n, "start: %s" % {"Fpga": "fpga", "Radio": "radio"}.get(o.__name__, n))
timed(T.L.Aes, "__init__", "start: aes", after=aes_parts)
timed(T.Item, "__init__", "item", lambda a, r: a[4])
timed(link, "pack_file")
timed(T.L.Aes, "seal")
timed(T, "split")
timed(fastops, "parity")
timed(T.Fpga, "make", extra=lambda a, r: len(a[1]))
timed(T.Radio, "call", extra=lambda a, r: a[1])
timed(T.Radio, "send", "radio send", lambda a, r: r)
timed(T.Radio, "listen", extra=lambda a, r: r and r[1:])
timed(T, "send_items", extra=lambda a, r: [x.key[0] for x in a[3]], after=lambda a, r: flush())
timed(T.Fpga, "decode", extra=lambda a, r: [len(r[0]), r[1], r[2]])
timed(fastops, "widen8")
timed(T.Fpga, "go")
timed(T.Fpga, "frames")
timed(T, "parse_feed", extra=lambda a, r: r is not None)
timed(T, "finish", extra=lambda a, r: a[1][0])
timed(fastops, "recover")
timed(T.L.Aes, "open")
timed(link, "unpack_file")
timed(T, "pack_feed")
timed(T, "keep", after=lambda a, r: flush())
_log = T.log


def log(*text):
    _log(*text)
    word = str(text[0]).split()[0] if text else ""
    if word in ("READY", "LOADED", "TIMES"):
        EV.append([word, time.time(), time.time(), None])
        flush()


T.log = log

if __name__ == "__main__":
    T.WORK.mkdir(exist_ok=True)
    if os.path.exists(OUT):
        os.unlink(OUT)
    EV.append(["start: python", BORN, time.time(), None])
    T.main()
