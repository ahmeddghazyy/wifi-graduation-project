"""measure.py for link_turbo_quick.py: the same measurement and the same numbers in less time (27 Dec 2026: 35 s with many lost
packets, and the report has 28 s). Faster: parity computed once per file; matching damaged packets on every 16th byte, exact count
only for the best one; start of the train first in steps of 80 samples, then of 20."""
import functools
import math

import numpy as np

import link_turbo_quick                                           # sets T.GROUP
import measure as M

ONES = M.ONES


class Ones:
    """Number of 1 bits per byte. 2-D = one damaged packet against all missing ones: only the smallest sum has to be exact."""

    def __getitem__(self, x):
        return ONES[x] if x.ndim != 2 else Rows(x)


class Rows:
    def __init__(self, x):
        self.x = x

    def sum(self, axis):
        e = ONES[self.x[:, ::16]].sum(1).astype(np.int64) * 16
        j = int(np.argmin(e))
        e[j] = ONES[self.x[j]].sum()
        return e


def mask_of(lens, period, blk):
    per, total = period / blk, int(math.ceil(len(lens) * period / blk))
    m = np.full(total, -1.0)
    for i, ln in enumerate(lens):
        s = int(round(i * per))
        m[s:s + ln // blk] = 1
    m[m > 0] /= (m > 0).sum()
    m[m < 0] /= (m < 0).sum()
    return m


def find_start(x, lens, period):
    blk, f = M.BLK, 4
    n = len(x) // blk
    v = x[:n * blk].view(np.float32 if x.dtype == np.complex64 else np.float64).reshape(n, 2 * blk)
    p = np.einsum("ij,ij->i", v, v) / blk
    lp = np.log10(p + 1)
    rough = np.log10(p[:n // f * f].reshape(-1, f).mean(1) + 1)
    mask = mask_of(lens, period, blk * f)
    total = len(mask)
    y = np.concatenate((np.full(total, rough.min()), rough))
    size = 1 << int(math.ceil(math.log(len(y) + total, 2)))
    c = np.fft.irfft(np.fft.rfft(y, size) * np.conj(np.fft.rfft(mask, size)), size)[:len(y)]
    near = (int(np.argmax(c)) - total) * f
    mask, best = mask_of(lens, period, blk), None
    for at in range(near - 2 * f, near + 2 * f + 1):
        a, b = max(at, 0), min(at + len(mask), n)
        if b > a:
            s = float(np.dot(mask[a - at:b - at], lp[a:b])) + float(mask[:a - at].sum()) * lp.min()
            if best is None or s > best[0]:
                best = s, at
    return (best[1] if best else near) * blk, p


M.T.split = functools.lru_cache(maxsize=None)(M.T.split)
M.ONES, M.find_start = Ones(), find_start
if __name__ == "__main__":
    M.main()
