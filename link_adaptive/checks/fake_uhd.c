/* A USRP that exists only here: the UHD functions adaptive_radio.c uses. Receives quiet noise at the real speed; every burst that is
 * transmitted comes back FAKE_DELAY s later with a level that follows both gains (checks/test_radio.py). */
#include <math.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/time.h>
#include <uhd.h>
#include <unistd.h>
#define E(name, ...) uhd_error name(__VA_ARGS__)
#define Z { return 0; }
static double T0, rate = 5e6, rxg = 18.9, txg = 31.5, frq; static long pos; static int on;
static struct { long at; int n; int16_t x[2 * 4096]; } q[512]; static int nq; static pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;
static double now(void) { struct timeval t; gettimeofday(&t, 0); return t.tv_sec + t.tv_usec * 1e-6 - T0; }
E(uhd_get_last_error, char *e, size_t n) { snprintf(e, n, "fake"); return 0; }
E(uhd_usrp_make, uhd_usrp_handle *h, const char *a) { struct timeval t; gettimeofday(&t, 0); T0 = t.tv_sec + t.tv_usec * 1e-6; *h = 0; return 0; }
E(uhd_usrp_free, uhd_usrp_handle *h) Z
E(uhd_usrp_set_rx_rate, uhd_usrp_handle h, double r, size_t c) { rate = r; return 0; }
E(uhd_usrp_set_tx_rate, uhd_usrp_handle h, double r, size_t c) Z
E(uhd_usrp_get_rx_rate, uhd_usrp_handle h, size_t c, double *r) { *r = rate; return 0; }
E(uhd_usrp_set_rx_freq, uhd_usrp_handle h, uhd_tune_request_t *t, size_t c, uhd_tune_result_t *r) { frq = t->target_freq; return 0; }
E(uhd_usrp_set_tx_freq, uhd_usrp_handle h, uhd_tune_request_t *t, size_t c, uhd_tune_result_t *r) Z
E(uhd_usrp_get_rx_freq, uhd_usrp_handle h, size_t c, double *f) { *f = frq; return 0; }
E(uhd_usrp_set_normalized_rx_gain, uhd_usrp_handle h, double g, size_t c) { rxg = 31.5 * g; return 0; }
E(uhd_usrp_set_normalized_tx_gain, uhd_usrp_handle h, double g, size_t c) { txg = 31.5 * g; return 0; }
E(uhd_usrp_set_rx_gain, uhd_usrp_handle h, double g, size_t c, const char *n) { rxg = g; return 0; }
E(uhd_usrp_set_tx_gain, uhd_usrp_handle h, double g, size_t c, const char *n) { txg = g; return 0; }
E(uhd_usrp_get_rx_gain, uhd_usrp_handle h, size_t c, const char *n, double *g) { *g = rxg; return 0; }
E(uhd_usrp_get_tx_gain, uhd_usrp_handle h, size_t c, const char *n, double *g) { *g = txg; return 0; }
E(uhd_usrp_get_rx_gain_range, uhd_usrp_handle h, const char *n, size_t c, uhd_meta_range_handle r) Z
E(uhd_usrp_get_tx_gain_range, uhd_usrp_handle h, const char *n, size_t c, uhd_meta_range_handle r) Z
E(uhd_meta_range_make, uhd_meta_range_handle *h) Z
E(uhd_meta_range_free, uhd_meta_range_handle *h) Z
E(uhd_meta_range_start, uhd_meta_range_handle h, double *v) { *v = 0; return 0; }
E(uhd_meta_range_stop, uhd_meta_range_handle h, double *v) { *v = 31.5; return 0; }
E(uhd_meta_range_step, uhd_meta_range_handle h, double *v) { *v = .5; return 0; }
E(uhd_usrp_set_rx_antenna, uhd_usrp_handle h, const char *a, size_t c) Z
E(uhd_usrp_set_tx_antenna, uhd_usrp_handle h, const char *a, size_t c) Z
E(uhd_usrp_get_time_now, uhd_usrp_handle h, size_t m, int64_t *f, double *r) { double t = now(); *f = (int64_t)t; *r = t - *f; return 0; }
E(uhd_rx_streamer_make, uhd_rx_streamer_handle *h) Z
E(uhd_tx_streamer_make, uhd_tx_streamer_handle *h) Z
E(uhd_rx_streamer_free, uhd_rx_streamer_handle *h) Z
E(uhd_tx_streamer_free, uhd_tx_streamer_handle *h) Z
E(uhd_usrp_get_rx_stream, uhd_usrp_handle h, uhd_stream_args_t *a, uhd_rx_streamer_handle s) Z
E(uhd_usrp_get_tx_stream, uhd_usrp_handle h, uhd_stream_args_t *a, uhd_tx_streamer_handle s) Z
E(uhd_rx_streamer_max_num_samps, uhd_rx_streamer_handle h, size_t *n) { *n = 726; return 0; }
E(uhd_rx_streamer_issue_stream_cmd, uhd_rx_streamer_handle h, const uhd_stream_cmd_t *c) { on = c->stream_mode == UHD_STREAM_MODE_START_CONTINUOUS; pos = (long)(now() * rate); return 0; }
E(uhd_rx_metadata_make, uhd_rx_metadata_handle *h) Z
static long first;
E(uhd_rx_metadata_error_code, uhd_rx_metadata_handle h, uhd_rx_metadata_error_code_t *e) { *e = 0; return 0; }
E(uhd_rx_metadata_has_time_spec, uhd_rx_metadata_handle h, bool *b) { *b = true; return 0; }
E(uhd_rx_metadata_time_spec, uhd_rx_metadata_handle h, int64_t *f, double *r) { *f = (int64_t)(first / rate); *r = first / rate - *f; return 0; }
E(uhd_rx_streamer_recv, uhd_rx_streamer_handle h, void **b, size_t n, uhd_rx_metadata_handle *m, double t, bool o, size_t *got)
{
    int8_t *x = b[0];
    if (!on) { usleep(2000); *got = 0; return 0; }
    while (now() * rate < pos + (long)n) usleep(200);
    for (size_t i = 0; i < 2 * n; i++) x[i] = rand() % 3 == 0 ? rand() % 3 - 1 : 0;
    double k = pow(10, (rxg - 18.9 + txg - 31.5) / 20) / 256 * atof(getenv("FAKE_GAIN") ? getenv("FAKE_GAIN") : "1");
    pthread_mutex_lock(&mu);
    for (int j = 0; j < nq; j++) if (q[j].at + q[j].n > pos && q[j].at < pos + (long)n)
        for (int i = 0; i < q[j].n; i++) { long p = q[j].at + i - pos; if (p >= 0 && p < (long)n) for (int c = 0; c < 2; c++) { double v = q[j].x[2 * i + c] * k; x[2 * p + c] = v > 127 ? 127 : v < -127 ? -127 : v; } }
    int w = 0; for (int j = 0; j < nq; j++) if (q[j].at + q[j].n > pos) { if (w != j) q[w] = q[j]; w++; }
    nq = w; pthread_mutex_unlock(&mu);
    first = pos; pos += n; *got = n; return 0;
}
static double at;
E(uhd_tx_metadata_make, uhd_tx_metadata_handle *h, bool t, int64_t f, double r, bool s, bool e) { at = f + r; return 0; }
E(uhd_tx_metadata_free, uhd_tx_metadata_handle *h) Z
E(uhd_tx_streamer_send, uhd_tx_streamer_handle h, const void **b, size_t n, uhd_tx_metadata_handle *m, double t, size_t *done)
{
    pthread_mutex_lock(&mu);
    if (nq < 512) { q[nq].at = (long)((at + atof(getenv("FAKE_DELAY"))) * rate); q[nq].n = n; memcpy(q[nq].x, b[0], 4 * n); nq++; } else fprintf(stderr, "fake: full\n");
    pthread_mutex_unlock(&mu); *done = n; return 0;
}
E(uhd_async_metadata_make, uhd_async_metadata_handle *h) Z
E(uhd_async_metadata_free, uhd_async_metadata_handle *h) Z
E(uhd_tx_streamer_recv_async_msg, uhd_tx_streamer_handle h, uhd_async_metadata_handle *m, double t, bool *v) { *v = false; return 0; }
E(uhd_async_metadata_event_code, uhd_async_metadata_handle h, uhd_async_metadata_event_code_t *e) Z
