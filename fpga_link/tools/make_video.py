#!/usr/bin/env python3
"""Makes a test video from the pictures in test_images: 10 s, 640x360, 25 frames/s, H.264, with a running clock.
  make_video.py [seconds] [kbit/s]  ->  test_video/clip_<seconds>s.mp4"""
import glob, os, subprocess, sys
import cv2, numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W, H, FPS = 640, 360, 25


def main():
    sec, kbit = int(sys.argv[1]) if len(sys.argv) > 1 else 10, int(sys.argv[2]) if len(sys.argv) > 2 else 700
    out = ROOT + "/test_video/clip_%ds.mp4" % sec; os.makedirs(os.path.dirname(out), exist_ok=True)
    ims = [cv2.imread(f) for f in sorted(glob.glob(ROOT + "/test_images/*.png"))]
    p = subprocess.Popen(["gst-launch-1.0", "-q", "fdsrc", "!", "rawvideoparse", "width=%d" % W, "height=%d" % H, "format=bgr", "framerate=%d/1" % FPS, "!", "videoconvert",
                          "!", "openh264enc", "bitrate=%d" % (kbit * 1000), "gop-size=50", "!", "h264parse", "!", "mp4mux", "faststart=true", "!", "filesink", "location=" + out], stdin=subprocess.PIPE)
    n = sec * FPS
    for i in range(n):
        x = i * len(ims) / n; im = ims[int(x)]; part = x % 1                 # slow zoom into one picture after the other
        k = max(W / im.shape[1], H / im.shape[0]) * (1.05 + .25 * part)
        big = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_LINEAR)
        y0, x0 = (big.shape[0] - H) // 2, int((big.shape[1] - W) * part)
        f = big[y0:y0 + H, x0:x0 + W].copy()
        cv2.rectangle(f, (0, H - 40), (W, H), (0, 0, 0), -1)
        cv2.putText(f, "frame %03d   %05.2f s" % (i, i / FPS), (12, H - 12), cv2.FONT_HERSHEY_SIMPLEX, .8, (255, 255, 255), 2, cv2.LINE_AA)
        p.stdin.write(np.ascontiguousarray(f).tobytes())
    p.stdin.close()
    if p.wait():
        sys.exit("the video could not be made")
    print(out, os.path.getsize(out), "bytes")


if __name__ == "__main__":
    main()
