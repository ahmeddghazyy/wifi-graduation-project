"""C versions of the slow loops (fastops.c) for python 3.6 on the board, python 3.10 in jammy and the laptop: compiled
into /dev/shm at the first import (about a second), and the erasure code of fec.py on top of them (same results)."""
import ctypes as C
import hashlib
import os
import platform
import subprocess
import sys

import numpy as np

import fec

_src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fastops.c")
_flags = ["-O3", "-std=gnu99", "-D_GNU_SOURCE", "-fPIC", "-shared"] + (["-mcpu=cortex-a9", "-mfpu=neon", "-mfloat-abi=hard"] if platform.machine().startswith("armv7") else [])
with open(_src, "rb") as _f:
    _lib = "/dev/shm/fastops_%s_%d%d.so" % (hashlib.md5(_f.read() + repr(_flags).encode()).hexdigest()[:8], sys.version_info[0], sys.version_info[1])
if not os.path.exists(_lib):
    _tmp = "%s.%d" % (_lib, os.getpid())
    subprocess.run(["gcc"] + _flags + ["-o", _tmp, _src, "-lm"], check=True)
    os.replace(_tmp, _lib)
_c = C.CDLL(_lib)
_p = C.c_void_p
_c.widen.argtypes = [_p, _p, C.c_int]
_c.levels.argtypes = [_p, C.c_int, C.c_int, C.c_int, _p]
_c.gf_matmul.argtypes = [_p, C.c_int, _p, C.c_int, C.c_int, _p, _p]
_c.widen8.argtypes = [_p, C.c_int64, C.c_int, C.c_int, _p]
_c.ltf.argtypes = [_p, C.c_int64, C.c_int64, C.c_double, _p, _p]
_c.sense.argtypes = [_p, C.c_int64, C.c_int64, C.c_int, C.c_double, _p, _p]
_c.clipped.argtypes, _c.clipped.restype = [_p, C.c_int64, C.c_int64, C.c_int], C.c_double
_c.unroll.argtypes = [_p, C.c_int64, C.c_int64, C.c_int64, _p]
_c.unroll.restype = None
for _n in ("widen", "widen8", "levels", "gf_matmul"):
    getattr(_c, _n).restype = None


def widen(src, dst):
    _c.widen(src.ctypes.data, dst.ctypes.data, len(src))


def widen8(ring, start, n, dst):
    _c.widen8(ring.ctypes.data, start, n, len(ring) // 2, dst.ctypes.data)


def levels(buf, blocks, blk, dec):
    x, out = np.frombuffer(buf, np.int16, blocks * blk * 2), np.empty(blocks, np.float32)
    _c.levels(x.ctypes.data, blocks, blk, dec, out.ctypes.data)
    return out


def ltf(ring, at, fs, ref):
    """measure.snr() in C: burst at about sample `at` of a ring (int8 I,Q) -> (SNR dB, frequency offset Hz, exact start) or None. ref: complex64 [64]"""
    out = np.zeros(4)
    return tuple(out[:3]) if _c.ltf(ring.ctypes.data, len(ring) // 2, int(at), fs, ref.ctypes.data, out.ctypes.data) else None


def sense(ring, at, n, fs, ref):
    """One of our bursts begins somewhere in the n samples behind `at` -> ((SNR dB, frequency offset Hz, exact start) or None, share of clipped samples)"""
    out = np.zeros(4)
    ok = _c.sense(ring.ctypes.data, len(ring) // 2, int(at), n, fs, ref.ctypes.data, out.ctypes.data)
    return (tuple(out[:3]) if ok else None), float(out[3])


def clipped(ring, at, n=1000):
    return _c.clipped(ring.ctypes.data, len(ring) // 2, int(at), n)


def unroll(ring, start, n, dst):
    _c.unroll(ring.ctypes.data, len(ring) // 2, start, n, dst.ctypes.data)


def matmul(coef, data):
    """GF(256) product coef [m, k] x data [k, n] -> [m, n]."""
    coef, data = np.ascontiguousarray(coef, np.uint8), np.ascontiguousarray(data, np.uint8)
    out = np.zeros((coef.shape[0], data.shape[1]), np.uint8)
    _c.gf_matmul(out.ctypes.data, coef.shape[0], data.ctypes.data, data.shape[0], data.shape[1], coef.ctypes.data, fec.MUL.ctypes.data)
    return out


# COEF[j, i] = fec.coef(j, i): weight of data packet i in parity packet j (only used where j + i < 255)
_inv = np.zeros(256, np.uint8)
_inv[1:] = [fec.inv(x) for x in range(1, 256)]
COEF = _inv[(254 - np.arange(255))[:, None] ^ np.arange(255)[None, :]]


def parity(data, m):
    return matmul(COEF[:m, :len(data)], data)


def recover(got, k, n):
    """Same as fec.recover: {number: uint8 [n]}, at least k of them -> data uint8 [k, n]."""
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
    rows = np.array(par) - k
    b = matmul(COEF[rows, :k], data)
    for r, p in enumerate(par):
        b[r] ^= got[p]
    e = len(lost)                                            # invert the e x e matrix (Gauss-Jordan on [a | 1])
    a = np.zeros((e, 2 * e), np.uint8)
    a[:, :e] = COEF[rows][:, lost]
    a[:, e:] = np.eye(e, dtype=np.uint8)
    for c in range(e):
        r = c + int(np.flatnonzero(a[c:, c])[0])
        a[[c, r]] = a[[r, c]]
        a[c] = fec.MUL[fec.inv(a[c, c])][a[c]]
        for r in range(e):
            if r != c and a[r, c]:
                a[r] ^= fec.MUL[a[r, c]][a[c]]
    data[lost] = matmul(a[:, e:], b)
    return data
