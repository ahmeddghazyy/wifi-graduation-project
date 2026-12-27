#!/usr/bin/env python3
"""On the TX board: link_turbo_quick.py's packets -> IQ against the original link.Fpga.make(), byte for byte. System must be stopped. About 15 s."""
import os, sys
sys.dont_write_bytecode = True
if os.path.exists("/opt/jammy/root/tests"):                        # running on the board
    sys.path.insert(0, "/opt/jammy/root/tests")
    import time, shutil
    import numpy as np
    import link, link_turbo_quick as Q
    from pathlib import Path
    Q.light_pynq(); Q.T.free_dma_memory(); f = Q.Fpga(Path("/home/xilinx/wifi_aes"), 9600); A, B = Path("/dev/shm/_a"), Path("/dev/shm/_b"); rng, bad = np.random.RandomState(int(time.time())), 0
    for mcs, num in [(7, 40), (0, 8), (7, 5)] + [(m, 6) for m in range(1, 7)]:
        m = f.max_payload(mcs); p = [rng.bytes(m if i % 3 else rng.randint(1, m + 1)) for i in range(num)]
        t = time.time(); link.Fpga.make(f, p, mcs, A); t1 = time.time(); f.make(p, mcs, B); t2 = time.time()
        same = all((A / x).read_bytes() == (B / x).read_bytes() for x in ("tx_iq.bin", "packets.csv")); bad += not same
        print("MCS%d, %2d packets: original %.2f ms, quick %.2f ms per packet, %s" % (mcs, num, (t1 - t) * 1e3 / num, (t2 - t1) * 1e3 / num, "identical" if same else "DIFFERENT"))
    shutil.rmtree(str(A)); shutil.rmtree(str(B)); print("RESULT:", "FAIL" if bad else "PASS"); sys.exit(bad)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/../tools")
import quick_console as Q
port = next(p for p in reversed(Q.ports()))
x = Q.Quick(port); x.retry("put", open(os.path.join(Q.run_fast.ROOT, "board/tests/link_turbo_quick.py"), "rb").read(), path=Q.TESTS + "/link_turbo_quick.py")
x.retry("put", open(__file__, "rb").read(), path="/dev/shm/_same.py"); rc, out = x.sh("python3 -B /dev/shm/_same.py 2>&1; r=$?; rm /dev/shm/_same.py; exit $r", 60); x.call("quit"); print(out); sys.exit(rc)
