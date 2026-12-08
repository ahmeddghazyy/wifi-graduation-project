#!/usr/bin/env python3
"""Capture raw samples from a USRP and report what is on the air.

Prints the noise floor, the strongest signal, and every burst that rises
clearly above the noise (start time, length, power, SNR, frequency offset).
WiFi frames from wifi_tx show up as ~0.26 ms bursts every `interval` ms.

Example:
  python3 rf_probe.py --ant TX/RX --freq 5.89e9 --gain 0.3 --secs 2
"""
import argparse
import sys

import numpy as np
import uhd

p = argparse.ArgumentParser()
p.add_argument("--addr", default="192.168.10.100")
p.add_argument("--freq", type=float, default=5.89e9)
p.add_argument("--rate", type=float, default=10e6)
p.add_argument("--gain", type=float, default=0.3, help="normalized 0..1")
p.add_argument("--ant", default="TX/RX")
p.add_argument("--secs", type=float, default=2.0)
p.add_argument("--thresh", type=float, default=10.0, help="dB above floor that counts as a burst")
p.add_argument("--max-bursts", type=int, default=25, help="how many bursts to list")
p.add_argument("--save", default="", help="optional .npy file for the raw samples")
a = p.parse_args()

usrp = uhd.usrp.MultiUSRP(f"addr={a.addr}")
usrp.set_rx_rate(a.rate, 0)
usrp.set_rx_freq(uhd.types.TuneRequest(a.freq), 0)
usrp.set_rx_antenna(a.ant, 0)
usrp.set_normalized_rx_gain(a.gain, 0)
rate = usrp.get_rx_rate(0)
print(f"dev {a.addr}  ant={usrp.get_rx_antenna(0)}  freq={usrp.get_rx_freq(0)/1e6:.3f} MHz  "
      f"rate={rate/1e6:.2f} MS/s  gain={usrp.get_rx_gain(0):.1f} dB (norm {a.gain})")

st_args = uhd.usrp.StreamArgs("fc32", "sc16")
st_args.channels = [0]
streamer = usrp.get_rx_stream(st_args)
n_total = int(a.secs * rate)
out = np.empty(n_total, dtype=np.complex64)
chunk = streamer.get_max_num_samps() * 50
buf = np.zeros((1, chunk), dtype=np.complex64)
md = uhd.types.RXMetadata()

# throw away the first 0.1 s while the front end settles
settle = int(0.1 * rate)
cmd = uhd.types.StreamCMD(uhd.types.StreamMode.num_done)
cmd.num_samps = n_total + settle
cmd.stream_now = True
streamer.issue_stream_cmd(cmd)

got, skipped, errors = 0, 0, []
while got < n_total:
    n = streamer.recv(buf, md, 3.0)
    if md.error_code != uhd.types.RXMetadataErrorCode.none:
        errors.append(str(md.error_code))
        if md.error_code == uhd.types.RXMetadataErrorCode.timeout:
            break
        continue
    data = buf[0, :n]
    if skipped < settle:
        take = min(n, settle - skipped)
        skipped += take
        data = data[take:]
    m = min(len(data), n_total - got)
    out[got:got + m] = data[:m]
    got += m
x = out[:got]
if errors:
    print("stream errors:", sorted(set(errors)), f"({len(errors)}x)")
if got == 0:
    sys.exit("no samples received")
if a.save:
    np.save(a.save, x)

# power in 16 us blocks
blk = int(rate * 16e-6)
nb = len(x) // blk
pw = np.mean(np.abs(x[:nb * blk].reshape(nb, blk)) ** 2, axis=1) + 1e-20
db = 10 * np.log10(pw)
floor = np.median(db)
peak_amp = np.max(np.abs(x))
print(f"captured {got/rate:.2f} s | noise floor {floor:.1f} dBFS | strongest 16us block {db.max():.1f} dBFS "
      f"| peak |x| {peak_amp:.3f}" + ("  <-- CLIPPING" if peak_amp > 0.95 else ""))

hot = db > floor + a.thresh
bursts = []
i = 0
while i < nb:
    if hot[i]:
        j = i
        while j + 1 < nb and (hot[j + 1] or (j + 2 < nb and hot[j + 2])):
            j += 1
        bursts.append((i, j))
        i = j + 1
    else:
        i += 1

print(f"bursts > floor+{a.thresh:.0f} dB: {len(bursts)}")
starts = []
for k, (i, j) in enumerate(bursts):
    s0, s1 = i * blk, (j + 1) * blk
    seg = x[s0:s1]
    p_db = 10 * np.log10(np.mean(np.abs(seg) ** 2) + 1e-20)
    # coarse CFO from the 16-sample periodicity of the 802.11 short training field
    stf = x[s0:s0 + 160]
    ac = np.sum(stf[16:] * np.conj(stf[:-16]))
    cfo = np.angle(ac) * rate / (2 * np.pi * 16)
    periodic = np.abs(ac) / (np.sum(np.abs(stf[16:]) ** 2) + 1e-20)
    starts.append(s0 / rate)
    if k < a.max_bursts:
        print(f"  t={s0/rate*1e3:8.2f} ms  len={(s1-s0)/rate*1e3:6.3f} ms  power={p_db:6.1f} dBFS  "
              f"SNR~{p_db-floor:5.1f} dB  stf-periodicity={periodic:4.2f}  cfo~{cfo/1e3:+7.1f} kHz")
if len(starts) > 1:
    d = np.diff(starts) * 1e3
    print(f"spacing between bursts (ms): median {np.median(d):.1f}, min {d.min():.1f}, max {d.max():.1f}")
