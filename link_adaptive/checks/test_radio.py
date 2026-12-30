#!/usr/bin/env python3
"""adaptive_radio.c compiled against a USRP that does not exist (fake_uhd.c): start, gain, channel, noise, and a train whose level
follows the gains. No network, no USRP, no board. 10 s."""
import os, subprocess, sys, tempfile, time
from pathlib import Path
sys.dont_write_bytecode = True
H = Path(__file__).resolve().parent; sys.path[:0] = [str(H), str(H / "../board/tests"), str(H / "../board/fpga")]
import numpy as np, link_adaptive as A, measure as M
F = np.zeros(64, complex); F[np.array([-24, -20, -16, -12, -8, -4, 4, 8, 12, 16, 20, 24]) % 64] = (13 / 6) ** .5 * (1 + 1j) * np.array([1, -1, 1, -1, -1, 1, -1, -1, 1, 1, 1, 1]); STF = (np.fft.ifft(F) * 64 / 52 ** .5)[:16]      # 802.11 short training symbol
with tempfile.TemporaryDirectory(dir="/dev/shm") as d:
    exe = d + "/radio"; subprocess.run(["gcc", "-O2", "-std=gnu99", "-w", "-o", exe, str(H / "../board/tests/adaptive_radio.c"), str(H / "fake_uhd.c"), "-lpthread", "-lm"], check=True)
    assert "libuhd" not in subprocess.run(["ldd", exe], stdout=subprocess.PIPE, universal_newlines=True).stdout, "must not use the real UHD library"
    A.WORK = Path(d); r = A.Radio.__new__(A.Radio)
    r.p = subprocess.Popen([exe, "--addr", "none", "--rx-gain", "0.6", "--work", d, "--period-ms", "1", "--quiet-ms", "2.5"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, universal_newlines=True, env=dict(os.environ, FAKE_DELAY="0.4"))
    r.info = r.answer(); r.ring, r.ref, r.rate, r.interval, r.hz = None, M.reference().astype(np.complex64), 5e6, 1.0, 2.4e9; g = r.agc()
    print("ready:", r.info); assert (g.gain, g.low, g.high, g.tx, g.tx_high) == (18.9, 0, 31.5, 31.5, 31.5)
    t = time.time(); n = r.scan(100, [2400e6, 2425e6, 2475e6]); t = time.time() - t; print("scan: %.2f s" % t, n); assert t < .6 and [x["mhz"] for x in n] == [2400, 2425, 2475] and all(x["quiet"] < 300 and x["busy"] == 0 for x in n)
    assert r.freq(2437e6) == 2437e6 and abs(r.gain("rx", 12.5) - 12.5) < .01 and abs(r.gain("tx", 20) - 20) < .01
    rng = np.random.default_rng(1); f = A.WORK / "set0"; f.mkdir()
    with open(str(f / "tx_iq.bin"), "wb") as iq, open(str(f / "packets.csv"), "w") as c:      # 64 packets: random samples, real training symbols
        c.write("index,psdu_bytes,iq_samples\n")
        for i in range(64):
            b = (rng.normal(size=3888) + 1j * rng.normal(size=3888)) / 2 ** .5; b[160:192], b[192:256], b[256:320] = r.ref[32:], r.ref, r.ref; b[:160] = np.tile(STF, 10); b *= 7400
            w = np.zeros((3888 + 400, 2), np.int16); w[:3888, 0], w[:3888, 1] = np.clip(b.real, -32767, 32767), np.clip(b.imag, -32767, 32767); iq.write(w.tobytes()); c.write("%d,%d,3888\n" % (i, 1400))
    assert r.call("load", f)[1] == "64"; old = None
    for rx, tx, want in ((18.9, 31.5, 0), (12.9, 31.5, -6), (18.9, 25.5, -6), (24.9, 31.5, 6)):
        r.gain("rx", rx); r.gain("tx", tx); t = time.time(); sent = r.send(1.0, 1, [(f, None)]); got, end = [], time.time() + 1.5
        while time.time() < end:
            s = r.listen(end - time.time(), 8)
            if s is None: break
            got.append(s + (r.sense(s),))
            if s[4]: break
        lv = A.dbfs(np.average([s[3] for s in got], weights=[s[2] - s[1] for s in got])); snr = np.median([x for s in got for x in s[6][0]]); old = lv if old is None else old
        print("gains rx %.1f tx %.1f: %d packets sent, %d pieces, %.1f ms, level %.1f dBFS (%+.1f), SNR %.1f dB from %d bursts" % (rx, tx, sent[0], len(got), (got[-1][2] - got[0][1]) / 5e3, lv, lv - old, snr, sum(len(s[6][0]) for s in got)))
        assert sent[0] == 64 and got[-1][4] and len(got) >= 6 and abs(lv - old - want) < .7 and snr > 28 and sum(len(s[6][0]) for s in got) >= len(got)
    r.gain("rx", 18.9); r.gain("tx", 31.5); tape = A.Tape(r)
    for off, slow in ((0, 0), (.3, 0), (1.2, 0), (4.5, 0), (0, .03), (0, .3)):       # receiver switched off for a while (longer than its ring: 3.3 s); slow decoder
        if off: r.receiving(False); time.sleep(off); r.receiving(True)
        at = tape.at; r.send(1.0, 1, [(f, None)]); got = []; end = time.time() + 1.5
        while time.time() < end:
            s = r.listen(end - time.time(), 8)
            if s is None: break
            r.open_ring(); assert tape.add(got[-1][2] if got else s[1], s[2]); got.append(s); time.sleep(slow)
            if s[4]: break
        n = [s[2] - s[1] for s in got]; x = tape.mem[2 * at:2 * tape.at]; begin = M.find_start(x[0::2].astype(np.float32) + 1j * x[1::2].astype(np.float32), [3888] * 64, 5000)[0]; hear = [A.fastops.ltf(x, begin + M.PAD + i * 5000, 5e6, r.ref)[0] for i in range(64)]
        lag = time.time() - (got[-1][5] + (got[-1][2] - got[0][1]) / 5e6)
        print("receiver off %.1f s, decoder %.0f ms per piece: %d pieces of %.0f to %.0f ms, %.1f ms in all, SNR of the 64 packets %.0f to %.0f dB, %.0f ms after the end" % (off, slow * 1e3, len(got), min(n) / 5e3, max(n) / 5e3, (tape.at - at) / 5e3, min(hear), max(hear), lag * 1e3))
        assert got[-1][4] and max(n) <= 215000 and 63 < (tape.at - at) / 5e3 < 67 and min(hear) > 25 and (len(got) < 5 if slow else len(got) >= 6)
    t = time.time(); r.send(1.0, 6, [(f, [0])]); a = time.time() - t; r.gain("tx", 10); b = time.time() - t
    print("gain changed %.1f ms after the command of a 6 ms answer (send came back after %.1f ms)" % (b * 1e3, a * 1e3)); assert b > .0255, "changed while our own packets were on the air"
    r.close()
print("RESULT: PASS")
