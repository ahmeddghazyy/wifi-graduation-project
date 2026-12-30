/* The loops that were too slow in Python on the ARM. Compiled by fastops.py. */
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#ifdef __ARM_NEON
#include <arm_neon.h>
#endif

/* one sample {Q,I} in 32 bits -> the 64-bit word the FPGA receiver takes ({0,0,Q,I}) */
void widen(const uint32_t *restrict src, uint64_t *restrict dst, int n)
{
    for (int i = 0; i < n; i++) dst[i] = src[i];
}

/* n samples from `start` on of the radio's ring (8-bit I,Q; size samples) -> the same 64-bit words, 16-bit scale */
void widen8(const int8_t *ring, int64_t start, int n, int size, uint64_t *restrict dst)
{
    for (int done = 0; done < n;) {
        int at = (int)((start + done) % size), k = n - done < size - at ? n - done : size - at;
        const int8_t *restrict p = ring + 2 * at;
        int16_t *restrict q = (int16_t *)(dst + done);
        int i = 0;
#ifdef __ARM_NEON
        const int32x4_t z = vdupq_n_s32(0);
        for (; i + 8 <= k; i += 8) {
            int8x16_t v = vld1q_s8(p + 2 * i);
            int32x4x2_t a = vzipq_s32(vreinterpretq_s32_s16(vshll_n_s8(vget_low_s8(v), 8)), z), b = vzipq_s32(vreinterpretq_s32_s16(vshll_n_s8(vget_high_s8(v), 8)), z);
            __builtin_prefetch(p + 2 * i + 128);
            vst1q_s32((int32_t *)(q + 4 * i), a.val[0]); vst1q_s32((int32_t *)(q + 4 * i + 8), a.val[1]);
            vst1q_s32((int32_t *)(q + 4 * i + 16), b.val[0]); vst1q_s32((int32_t *)(q + 4 * i + 24), b.val[1]);
        }
#endif
        for (; i < k; i++) { q[4 * i] = p[2 * i] * 256; q[4 * i + 1] = p[2 * i + 1] * 256; q[4 * i + 2] = 0; q[4 * i + 3] = 0; }
        done += k;
    }
}

/* mean |I|,|Q| of every block of blk samples, looking at 1 sample in dec */
void levels(const int16_t *x, int blocks, int blk, int dec, float *out)
{
    for (int b = 0; b < blocks; b++, x += 2 * blk) {
        int32_t s = 0, k = 0;
        for (int i = 0; i < blk; i += dec, k += 2) s += abs(x[2 * i]) + abs(x[2 * i + 1]);
        out[b] = (float)s / k;
    }
}

/* out[m][n] ^= coef[m][k] * data[k][n] over GF(256); mul = 256 x 256 product table */
void gf_matmul(uint8_t *out, int m, const uint8_t *data, int k, int n, const uint8_t *coef, const uint8_t *mul)
{
    for (int i = 0; i < k; i++)
        for (int j = 0; j < m; j++) {
            const uint8_t *t = mul + 256 * coef[j * k + i], *d = data + (size_t)i * n;
            uint8_t *o = out + (size_t)j * n;
            if (!coef[j * k + i]) continue;
            int b = 0;
#ifdef __ARM_NEON
            /* product = table of the low 4 bits ^ table of the high 4 bits: 16 bytes at a time */
            uint8_t lo[16], hi[16];
            for (int x = 0; x < 16; x++) { lo[x] = t[x]; hi[x] = t[x << 4]; }
            const uint8x8x2_t tl = {{vld1_u8(lo), vld1_u8(lo + 8)}}, th = {{vld1_u8(hi), vld1_u8(hi + 8)}};
            const uint8x16_t f = vdupq_n_u8(15);
            for (; b + 16 <= n; b += 16) {
                uint8x16_t v = vld1q_u8(d + b), l = vandq_u8(v, f), h = vshrq_n_u8(v, 4);
                uint8x16_t r = vcombine_u8(veor_u8(vtbl2_u8(tl, vget_low_u8(l)), vtbl2_u8(th, vget_low_u8(h))),
                                           veor_u8(vtbl2_u8(tl, vget_high_u8(l)), vtbl2_u8(th, vget_high_u8(h))));
                vst1q_u8(o + b, veorq_u8(vld1q_u8(o + b), r));
            }
#endif
            for (; b < n; b++) o[b] ^= t[d[b]];
        }
}

/* ---------- link_adaptive.py: SNR of a burst straight from the ring (8-bit I,Q; size samples) ---------- */
#define FAST __attribute__((optimize("fast-math")))
static float tw[64][2];
static void twiddles(void) { if (tw[0][0] == 0) for (int i = 63; i >= 0; i--) { tw[i][0] = cos(2 * M_PI * i / 64); tw[i][1] = -sin(2 * M_PI * i / 64); } }

/* The burst begins at about sample `at`. Same calculation as measure.snr(): the two training symbols are found by correlation, what they
 * have in common is signal, their difference is noise. ref: 64 complex numbers. out: SNR dB, frequency offset Hz, exact start. 1 = found */
FAST int ltf(const int8_t *ring, int64_t size, int64_t at, double fs, const float *ref, double *out)
{
    enum { FROM = 140, N = 248 };                                                 /* samples at+140 .. at+388 */
    float x[2 * N], c[177], y[2 * 128];
    if (at < 0) return 0;
    twiddles();
    for (int i = 0; i < N; i++) { const int8_t *p = ring + 2 * ((at + FROM + i) % size); x[2 * i] = p[0]; x[2 * i + 1] = p[1]; }
    for (int k = 0; k < 177; k++) {
        const float *w = x + 2 * (k + 4);
        float re = 0, im = 0;
        for (int j = 0; j < 64; j++) { re += w[2 * j] * ref[2 * j] + w[2 * j + 1] * ref[2 * j + 1]; im += w[2 * j + 1] * ref[2 * j] - w[2 * j] * ref[2 * j + 1]; }
        c[k] = sqrtf(re * re + im * im);
    }
    int best = 0;
    for (int k = 1; k < 112; k++) if (c[k] + c[k + 64] > c[best] + c[best + 64]) best = k;
    const float *z = x + 2 * best;                                                /* = first symbol - 4 samples */
    double re = 0, im = 0;
    for (int j = 0; j < 64; j++) { re += z[2 * j] * z[2 * j + 128] + z[2 * j + 1] * z[2 * j + 129]; im += z[2 * j] * z[2 * j + 129] - z[2 * j + 1] * z[2 * j + 128]; }
    double turn = atan2(im, re) / 64, noise = 0, both = 0;                          /* per sample */
    for (int j = 0; j < 128; j++) { float a = cos(turn * j), b = -sin(turn * j); y[2 * j] = z[2 * j] * a - z[2 * j + 1] * b; y[2 * j + 1] = z[2 * j] * b + z[2 * j + 1] * a; }
    for (int f = -26; f <= 26; f++) {
        if (!f) continue;
        float v[4] = {0, 0, 0, 0};
        for (int j = 0; j < 64; j++) {
            const float *t = tw[(f * j) & 63];
            v[0] += y[2 * j] * t[0] - y[2 * j + 1] * t[1]; v[1] += y[2 * j] * t[1] + y[2 * j + 1] * t[0];
            v[2] += y[2 * j + 128] * t[0] - y[2 * j + 129] * t[1]; v[3] += y[2 * j + 128] * t[1] + y[2 * j + 129] * t[0];
        }
        noise += (v[0] - v[2]) * (v[0] - v[2]) + (v[1] - v[3]) * (v[1] - v[3]);
        both += v[0] * v[0] + v[1] * v[1] + v[2] * v[2] + v[3] * v[3];
    }
    noise /= 2 * 52; both /= 2 * 52;
    out[0] = 10 * log10((both - noise > 1e-9 ? both - noise : 1e-9) / (noise > 1e-9 ? noise : 1e-9));
    out[1] = turn / (2 * M_PI) * fs;
    out[2] = (double)(at + FROM + 4 + best - 192);
    return 1;
}

/* share of clipped samples */
double clipped(const int8_t *ring, int64_t size, int64_t at, int n)
{
    int c = 0;
    for (int i = 0; i < n; i++) { const int8_t *q = ring + 2 * ((at + i) % size); c += (abs(q[0]) >= 126) + (abs(q[1]) >= 126); }
    return c / (2. * n);
}

/* One burst of ours begins somewhere in the n samples behind `at` (n = one period + 400): out as ltf() + out[3] = share of clipped samples.
 * Its first 160 samples repeat every 16. Other WiFi on the channel is just as loud but does not repeat that long, so the energy alone would
 * lead to the wrong place (30 Dec 2026: -6 dB reported while 63 of 64 packets arrived). The best places are tried, the highest SNR is ours. */
int sense(const int8_t *ring, int64_t size, int64_t at, int n, double fs, const float *ref, double *out)
{
    enum { LAG = 16, WIN = 128, MAX = 8192, TRY = 3 };
    static float like[MAX], power[MAX];
    int m = (n > MAX ? MAX : n) - LAG - WIN, all = m + LAG + WIN, clip = 0, found = 0;
    if (at < 0 || m < 1) return 0;
    #define S(i) (ring + 2 * ((at + (i)) % size))
    int64_t re = 0, im = 0, w = 0, sum = 0;
    for (int i = 0; i < all; i++) { const int8_t *q = S(i); clip += (abs(q[0]) >= 126) + (abs(q[1]) >= 126); }
    for (int i = 0; i < m + WIN; i++) {
        const int8_t *p = S(i), *q = S(i + LAG);
        re += p[0] * q[0] + p[1] * q[1]; im += p[0] * q[1] - p[1] * q[0]; w += p[0] * p[0] + p[1] * p[1] + q[0] * q[0] + q[1] * q[1];
        if (i >= WIN) {
            p = S(i - WIN); q = S(i - WIN + LAG);
            re -= p[0] * q[0] + p[1] * q[1]; im -= p[0] * q[1] - p[1] * q[0]; w -= p[0] * p[0] + p[1] * p[1] + q[0] * q[0] + q[1] * q[1];
        }
        int k = i - WIN + 1;
        if (k >= 0 && k < m) { power[k] = w; sum += w; like[k] = w ? 2 * sqrtf((float)re * re + (float)im * im) / w : 0; }
    }
    for (int k = 0; k < m; k++) if (power[k] < .05f * sum / m) like[k] = 0;            /* the gaps: only a rest of the carrier */
    out[3] = clip / (2. * all);
    for (int t = 0; t < TRY; t++) {
        int best = 0; double o[3];
        for (int k = 1; k < m; k++) if (like[k] > like[best]) best = k;
        if (like[best] < .3f) break;
        if (ltf(ring, size, at + best, fs, ref, o) && (!found || o[0] > out[0])) { found = 1; memcpy(out, o, sizeof o); }
        if (found && out[0] > 12) break;
        for (int k = best > 200 ? best - 200 : 0; k < m && k <= best + 200; k++) like[k] = 0;
    }
    if (found) out[3] = clipped(ring, size, out[2] < 0 ? 0 : (int64_t)out[2], 1000);
    #undef S
    return found;
}

/* samples start .. start + n of the ring -> dst, in one piece */
void unroll(const int8_t *ring, int64_t size, int64_t start, int64_t n, int8_t *dst)
{
    for (int64_t done = 0; done < n;) {
        int64_t at = (start + done) % size, k = n - done < size - at ? n - done : size - at;
        memcpy(dst + 2 * done, ring + 2 * at, 2 * k);
        done += k;
    }
}
