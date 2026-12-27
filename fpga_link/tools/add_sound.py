#!/usr/bin/env python3
"""Adds a sound track to an mp4 without touching its picture (the H.264 data is copied, not encoded again).
  add_sound.py <in.mp4> <out.mp4> [kbit/s, default 128]      sound: heartbeat, a monitor beep every second, a quiet chord (stereo, MP3)"""
import os, subprocess, sys, tempfile, wave
import cv2, numpy as np
FS = 44100


def sound(sec):
    n = int(sec * FS); t = np.arange(n) / FS; out = np.zeros(n)
    def add(at, x):
        i = int(at * FS); k = min(len(x), n - i)
        if k > 0: out[i:i + k] += x[:k]
    def thump(f, long, loud):
        s = np.arange(int(.25 * FS)) / FS
        return loud * np.sin(2 * np.pi * (f * s + 15 * .03 * (1 - np.exp(-s / .03)))) * np.exp(-s / long) * np.minimum(s / .004, 1)
    b = np.arange(int(.09 * FS)) / FS
    beep = .22 * np.sin(2 * np.pi * 880 * b) * np.minimum(1, np.minimum(b, b[::-1]) / .008)
    for k in range(int(np.ceil(sec))):
        add(k + .05, thump(62, .07, .8)); add(k + .37, thump(75, .05, .55)); add(k + .05, beep)
    fade = np.minimum(1, np.minimum(t, sec - t) / .8)
    pad = [sum(np.sin(2 * np.pi * f * d * t) for f in (220, 277.18, 329.63)) * .035 * (1 + .4 * np.sin(2 * np.pi * .2 * t)) * fade for d in (1, 1.003)]
    return np.clip(np.stack([out + p for p in pad], 1), -.98, .98)


def main():
    src, dst = map(os.path.abspath, sys.argv[1:3]); kbit = int(sys.argv[3]) if len(sys.argv) > 3 else 128
    v = cv2.VideoCapture(src); sec = v.get(cv2.CAP_PROP_FRAME_COUNT) / v.get(cv2.CAP_PROP_FPS)
    with tempfile.TemporaryDirectory() as d:
        with wave.open(d + "/a.wav", "wb") as w:
            w.setnchannels(2); w.setsampwidth(2); w.setframerate(FS); w.writeframes((sound(sec) * 32767).astype("<i2").tobytes())
        subprocess.run(["gst-launch-1.0", "-q", "mp4mux", "name=m", "faststart=true", "!", "filesink", "location=" + d + "/o.mp4",
                        "filesrc", "location=" + src, "!", "qtdemux", "!", "h264parse", "!", "queue", "!", "m.",
                        "filesrc", "location=" + d + "/a.wav", "!", "wavparse", "!", "audioconvert", "!", "lamemp3enc", "target=bitrate", "cbr=true", "bitrate=%d" % kbit,
                        "!", "mpegaudioparse", "!", "queue", "!", "m."], check=True)
        data = open(d + "/o.mp4", "rb").read()
    with open(dst, "wb") as f: f.write(data)
    print("%s: %d bytes, without sound %d (+%.0f %%)" % (dst, len(data), os.path.getsize(src), 100 * (len(data) / os.path.getsize(src) - 1)))


if __name__ == "__main__":
    main()
