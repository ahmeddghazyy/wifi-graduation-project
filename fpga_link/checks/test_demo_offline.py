#!/usr/bin/env python3
"""prepare / send / stop with a fake system instead of the boards. A few seconds; shows no window."""
import os, sys, threading, time
sys.dont_write_bytecode = True
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, H + "/../tools")
import demo, run_fast
demo.SOCK = "/tmp/_demo_test.sock"; demo.RESULTS = "/tmp/_demo_results"; shown = []; run_fast.show = shown.append
class X:
    role = "tx"
    def alive(self): return True
class Fake:
    setup_time = 42.0
    def __init__(self, extra, aes): self.tx = self.rx = X(); self.items = {}
    def load(self, image):
        for k, x in self.items.items():
            if x["image"] == image: return k
        self.items[len(self.items)] = dict(image=image, upload=.8, times=dict(bytes=os.path.getsize(image), encrypt=.002, total=.7)); return len(self.items) - 1
    def send(self, slots, fetch=True):
        time.sleep(0.2); fs = []
        for k in slots:
            i = self.items[k]["image"]; p = "/tmp/_demo_test_out%d" % k + os.path.splitext(i)[1]; open(p, "wb").write(open(i, "rb").read())
            fs.append(dict(slot=k, image=i, path=p, same=True, bytes=os.path.getsize(i), repaired=5, decrypt=.003, after=.2))
        return dict(files=fs, same=True, download=.8, confirm=.3, rx={}, tx=dict(total=.24, air=.064, rounds=1, packets=64 * len(slots)))
    def measure(self, slots): return None
    def on_air_bytes(self, slot=0): return os.urandom(12000)
    def close(self): print("fake system closed")
two = [demo.DEFAULT, H + "/../../AES_Military_Demo_New/image_test/original.png"]
assert demo.send([]) == 1                                       # nothing prepared yet
threading.Thread(target=demo.serve, args=([], Fake), daemon=True).start(); time.sleep(3)
assert demo.ask(dict(op="status"))["ready"]
assert demo.send([]) == 0; time.sleep(3)
assert [os.path.basename(x) for x in shown] == ["comparison.png", "report.png"], shown; shown.clear()
assert demo.prepare(two) == 0                                   # a second file while everything is running
assert demo.send([]) == 0; time.sleep(4)                      # both in one transmission
assert [os.path.basename(x) for x in shown] == ["comparison.png", "report.png"], shown; pair = shown[0]; shown.clear()
assert demo.send([__file__]) == 0; time.sleep(3)                # not prepared and not a picture
assert [os.path.basename(x) for x in shown] == ["report.png"], shown; shown.clear()
clip = H + "/../test_video/clip_10s.mp4"
assert demo.send([clip]) == 0; time.sleep(4)                    # a video: report with frames, then the received video itself
assert [x[-4:] for x in shown] == [".png", ".png", ".mp4"], shown
try: demo.send(["/nope.png"]); raise AssertionError
except SystemExit as e: print(e)
print("pictures:", pair, shown)
print("RESULT: PASS")
