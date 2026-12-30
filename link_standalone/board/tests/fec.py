"""Erasure code for lost packets (systematic Reed-Solomon / Cauchy over GF(256)), numpy only, python 3.6.
K data packets + M parity packets: ANY K of the K+M packets give the data back. So a few lost packets need no
second transmission. K + M <= 255 per group."""
import numpy as np

_exp = np.zeros(512, np.int32)
_log = np.zeros(256, np.int32)
_x = 1
for _i in range(255):
    _exp[_i] = _x
    _log[_x] = _i
    _x = (_x << 1) ^ (0x11D if _x & 0x80 else 0)
_exp[255:510] = _exp[:255]
MUL = np.zeros((256, 256), np.uint8)
MUL[1:, 1:] = _exp[_log[1:, None] + _log[None, 1:]]


def inv(a):
    return int(_exp[255 - _log[a]])


def coef(j, i):
    """Weight of data packet i in parity packet j."""
    return inv((254 - j) ^ i)


def parity(data, m):
    """data: uint8 [K, n] -> parity uint8 [m, n]."""
    out = np.zeros((m, data.shape[1]), np.uint8)
    for j in range(m):
        for i in range(len(data)):
            out[j] ^= MUL[coef(j, i)][data[i]]
    return out


def recover(got, k, n):
    """got: {number: uint8 [n]} (0..k-1 data, k.. parity), at least k of them -> uint8 [k, n]."""
    data = np.zeros((k, n), np.uint8)
    lost = []
    for i in range(k):
        if i in got:
            data[i] = got[i]
        else:
            lost.append(i)
    if not lost:
        return data
    par = sorted(x for x in got if x >= k)[:len(lost)]
    if len(par) < len(lost):
        raise ValueError("%d packets lost but only %d parity packets" % (len(lost), len(par)))
    a = [[coef(p - k, i) for i in lost] for p in par]
    b = []
    for p in par:
        v = got[p].copy()
        for i in range(k):
            if i in got:
                v ^= MUL[coef(p - k, i)][data[i]]
        b.append(v)
    e = len(lost)
    for c in range(e):                                   # Gauss-Jordan
        r = next(r for r in range(c, e) if a[r][c])
        a[c], a[r], b[c], b[r] = a[r], a[c], b[r], b[c]
        f = inv(a[c][c])
        a[c] = [int(MUL[f][v]) for v in a[c]]
        b[c] = MUL[f][b[c]]
        for r in range(e):
            if r != c and a[r][c]:
                f = a[r][c]
                a[r] = [x ^ int(MUL[f][y]) for x, y in zip(a[r], a[c])]
                b[r] = b[r] ^ MUL[f][b[c]]
    for i, v in zip(lost, b):
        data[i] = v
    return data
