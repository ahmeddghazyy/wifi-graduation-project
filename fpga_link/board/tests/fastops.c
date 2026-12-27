/* The loops that were too slow in Python on the ARM. Compiled by fastops.py. */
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
