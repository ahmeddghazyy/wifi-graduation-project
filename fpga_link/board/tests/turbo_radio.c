/* Radio half of link_turbo.py in C on the UHD library (runs inside jammy; compiled there by link_turbo.py).
 * GNU Radio needed 160 % of the two ARM cores to receive 5 Msps, so samples came up to 0.5 s late (27 Dec 2026).
 * One thread receives all the time into a ring in RAM (8-bit I,Q, file <work>/ring.bin) and notes the level of every
 * block of 256 samples; sample numbers follow the USRP clock, so our own transmission is simply skipped.
 * Commands: load <dir> | send <interval_ms> <copies> <dir>=<all|i,j,k>[;...] | more <s> <piece_ms> | quit
 * Answers : ## seg ring <first> <end> <level> <last> <time.time() of the first sample of the train>   (end 0 = nothing)
 *           ## sent <n> <s on the air> <s from command to first burst>          ## loaded <n> <s>
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <getopt.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/time.h>
#include <uhd.h>
#include <unistd.h>

#define BLK 256
#define RING (1 << 24)                 /* samples: 3.3 s at 5 Msps */
#define PRE 2048
#define PAD 20                         /* zeros before and after every burst */
#define MAXSETS 300

static double rate = 5e6, freq = 2400e6, tx_gain = 1, rx_gain = .85, scale = .9, lead = .02, quiet_ms = 8, period_ms = 1.5, min_ms = 3;
static int min_pairs = 2;              /* bursts exactly one period apart that make a signal ours */
static char addr[64] = "", work[200] = "/dev/shm/link";
static uhd_usrp_handle usrp;
static uhd_rx_streamer_handle rxs;
static uhd_tx_streamer_handle txs;
static int8_t *ring;
static float *lev;
static volatile int64_t avail;         /* samples written so far (sample 0 = device time t0) */
static double t0 = -1;                 /* device time of sample 0 */
static volatile double host0 = 1e18;   /* time.time() of sample 0 (smallest seen = least delayed) */
static volatile int overflows, running = 1, streaming;
static float thr = 300;

static double now(void) { struct timeval t; gettimeofday(&t, 0); return t.tv_sec + t.tv_usec * 1e-6; }
static void die(const char *what) { char e[300]; uhd_get_last_error(e, 300); printf("radio: %s: %s\n", what, e); fflush(stdout); _exit(1); }
#define OK(call) do { if (call) die(#call); } while (0)

static void level_of(int64_t first)    /* first: start of a complete block */
{
    const int8_t *p = ring + 2 * (first % RING);
    int s = 0;
    for (int i = 0; i < 2 * BLK; i += 8) s += abs(p[i]) + abs(p[i + 1]);
    __atomic_thread_fence(__ATOMIC_RELEASE);
    lev[first % RING / BLK] = s * (256.f / (2 * BLK / 8 * 2));                  /* same scale as 16-bit samples */
}

static void *receiver(void *x)
{
    enum { N = 2048 };
    static int8_t buf[2 * N];
    void *bufs[1] = {buf};
    uhd_rx_metadata_handle md;
    int64_t pos = 0;
    int silent = 0;
    struct sched_param sp = {.sched_priority = 5};
    if (pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp)) printf("radio: no realtime priority\n");
    uhd_rx_metadata_make(&md);
    while (running) {
        size_t n = 0;
        uhd_rx_metadata_error_code_t e;
        int64_t full; double frac; bool has;
        if (uhd_rx_streamer_recv(rxs, bufs, N, &md, 0.1, false, &n)) die("recv");
        uhd_rx_metadata_error_code(md, &e);
        if (e == UHD_RX_METADATA_ERROR_CODE_OVERFLOW) overflows++;
        silent = n || !streaming ? 0 : silent + 1;                /* 0.1 s each; the N210 can lose its connection ("link dead", 27 Dec 2026) */
        if (silent > 25) { printf("radio: no samples from the USRP for 2.5 s, stopping\n"); fflush(stdout); _exit(1); }
        if (!n) continue;
        uhd_rx_metadata_has_time_spec(md, &has);
        uhd_rx_metadata_time_spec(md, &full, &frac);
        if (has) {
            if (t0 < 0) t0 = full + frac;
            int64_t at = (int64_t)((full + frac - t0) * rate + .5);
            if (at > pos && at - pos < RING) while (pos < at) {                  /* lost samples: zeros keep the clock right */
                ring[2 * (pos % RING)] = ring[2 * (pos % RING) + 1] = 0;
                if (++pos % BLK == 0) level_of(pos - BLK);
            }
        }
        for (size_t i = 0; i < n;) {
            size_t k = BLK - pos % BLK;
            if (k > n - i) k = n - i;
            memcpy(ring + 2 * (pos % RING), buf + 2 * i, 2 * k);
            i += k; pos += k;
            if (pos % BLK == 0) level_of(pos - BLK);
        }
        double h = now() - pos / rate;
        if (h < host0) host0 = h;
        __atomic_store_n(&avail, pos, __ATOMIC_RELEASE);
    }
    return 0;
}

/* ---------- finding burst trains (same rules as link_fast_radio.StreamRecorder) ---------- */
static int64_t next_blk, start = -1, last, edges[400], train;
static int n_edges, inside;
static double sum, cnt;
static int64_t s_first, s_end; static double s_level; static int s_last;

static int ours(void)
{
    int64_t period = (int64_t)(period_ms * 1e-3 * rate + .5);
    int pairs = 0;
    for (int i = 0; i < n_edges; i++)
        for (int j = 0; j < i; j++) if (llabs(edges[i] - edges[j] - period) <= 2 * BLK) { pairs++; break; }
    return pairs >= min_pairs;
}
static void begin(int64_t b, float l) { start = last = b; sum = l; cnt = 1; edges[0] = b; n_edges = 1; if (!inside) train = b; }
static int give(int64_t end, int is_last)
{
    s_first = start - PRE < 0 ? 0 : start - PRE; s_end = end; s_level = sum / cnt; s_last = is_last;
    return 1;
}
static int close_train(void)
{
    int ok = inside || (last + BLK - start >= min_ms * 1e-3 * rate && ours());
    if (ok) give(last + BLK + PRE, 1);
    inside = 0;
    return ok;
}
static int find(double timeout, int64_t piece)
{
    int64_t quiet = (int64_t)(quiet_ms * 1e-3 * rate);
    double deadline = now() + timeout;
    for (;;) {
        int64_t end = __atomic_load_n(&avail, __ATOMIC_ACQUIRE) / BLK * BLK;
        if (end - next_blk > RING - (1 << 20)) { printf("radio: search too slow, samples skipped\n"); next_blk = end; start = -1; inside = 0; }
        while (next_blk < end) {
            int64_t b = next_blk;
            float l = lev[b % RING / BLK];
            next_blk += BLK;
            if (l <= thr) continue;
            int isnew = start < 0 || b - last > BLK;
            if (start >= 0 && b - last > quiet) { int r = close_train(); begin(b, l); if (r) return 1; continue; }
            if (start < 0) { begin(b, l); continue; }
            if (isnew) {
                if (b - start > piece && b - last > 4 * BLK && (inside || ours())) {
                    give(b - BLK, 0); inside = 1; begin(b, l); return 1;
                }
                if (n_edges < 400) edges[n_edges++] = b;
            }
            last = b; sum += l; cnt++;
        }
        if (start >= 0 && end - last > quiet) { int r = close_train(); start = -1; if (r) return 1; }
        double late = now() - deadline;
        if (late > 0 && (start < 0 || late > 1)) { start = -1; inside = 0; return 0; }
        usleep(1000);
    }
}

/* ---------- transmitting ---------- */
struct burst { int16_t *x; int n; };
static struct set { char dir[200]; struct burst *b; int n; int16_t *mem; } sets[MAXSETS];
static int n_sets;

static struct set *find_set(const char *dir) { for (int i = 0; i < n_sets; i++) if (!strcmp(sets[i].dir, dir)) return &sets[i]; return 0; }

static int load(const char *dir)       /* tx_iq.bin (int16 I,Q, 400 zeros after each packet) + packets.csv -> bursts */
{
    char p[300], line[200];
    int lens[4096], n = 0, idx, by, k;
    snprintf(p, 300, "%.200s/packets.csv", dir);
    FILE *f = fopen(p, "r");
    if (!f) return -1;
    while (n < 4096 && fgets(line, 200, f)) if (sscanf(line, "%d,%d,%d", &idx, &by, &k) == 3) lens[n++] = k;
    fclose(f);
    size_t total = 0, got = 0;
    for (int i = 0; i < n; i++) total += lens[i] + 2 * PAD;
    struct set *s = find_set(dir);
    if (!s) { if (n_sets == MAXSETS) return -1; s = &sets[n_sets++]; snprintf(s->dir, 200, "%.199s", dir); }
    else { free(s->mem); free(s->b); }
    s->mem = calloc(total, 4); s->b = malloc(n * sizeof *s->b); s->n = n;
    snprintf(p, 300, "%.200s/tx_iq.bin", dir);
    if (!(f = fopen(p, "rb"))) return -1;
    int32_t g = (int32_t)(scale * 16384 + .5);
    for (int i = 0; i < n; i++) {
        s->b[i].x = s->mem + 2 * got; s->b[i].n = lens[i] + 2 * PAD; got += s->b[i].n;
        int16_t *x = s->b[i].x + 2 * PAD;
        if (fread(x, 4, lens[i], f) != (size_t)lens[i]) { fclose(f); return -1; }
        for (int j = 0; j < 2 * lens[i]; j++) { int32_t v = (x[j] * g + 8192) >> 14; x[j] = v > 32767 ? 32767 : v < -32767 ? -32767 : v; }
        fseek(f, 400 * 4, SEEK_CUR);
    }
    fclose(f);
    return n;
}

static double device_now(void)
{
    int64_t full; double frac;
    OK(uhd_usrp_get_time_now(usrp, 0, &full, &frac));
    return full + frac;
}

static void stream(int on)
{
    uhd_stream_cmd_t c = {.stream_mode = on ? UHD_STREAM_MODE_START_CONTINUOUS : UHD_STREAM_MODE_STOP_CONTINUOUS, .stream_now = true};
    OK(uhd_rx_streamer_issue_stream_cmd(rxs, &c));
    streaming = on;
}

static void send_cmd(double interval, int copies, char *spec, double t_cmd)
{
    static struct burst list[65536];
    int n = 0;
    char *part, *save;
    for (part = strtok_r(spec, ";", &save); part; part = strtok_r(0, ";", &save)) {
        char *eq = strchr(part, '=');
        if (!eq) continue;
        *eq = 0;
        struct set *s = find_set(part);
        if (!s) { printf("radio: %s is not loaded\n", part); continue; }
        if (!strcmp(eq + 1, "all")) for (int i = 0; i < s->n && n < 65536; i++) list[n++] = s->b[i];
        else for (char *q = eq + 1; *q && n < 65536;) { long i = strtol(q, &q, 10); if (i >= 0 && i < s->n) list[n++] = s->b[i]; if (*q == ',') q++; else break; }
    }
    /* receiving takes most of a core: with it a long train reaches the USRP too late (27 Dec 2026: whole trains lost) */
    int pause = n * copies > 10;
    if (pause) stream(0);
    double t1 = device_now() + lead, at = t1, h1 = now() + lead, end = t1;
    size_t done;
    struct sched_param sp = {.sched_priority = 4}, sn = {.sched_priority = 0};
    pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
    for (int c = 0; c < copies; c++)
        for (int i = 0; i < n; i++) {
            const void *bufs[1] = {list[i].x};
            uhd_tx_metadata_handle md;
            int64_t full = (int64_t)at;
            uhd_tx_metadata_make(&md, true, full, at - full, true, true);
            if (uhd_tx_streamer_send(txs, bufs, list[i].n, &md, 1.0, &done)) die("send");
            uhd_tx_metadata_free(&md);
            end = at + list[i].n / rate;
            at += interval > list[i].n / rate ? interval : list[i].n / rate;
        }
    pthread_setschedparam(pthread_self(), SCHED_OTHER, &sn);
    if (pause) stream(1);                                                         /* all samples are in the USRP, the last ones still leave it */
    next_blk = ((int64_t)((end + .0003 - t0) * rate) / BLK + 1) * BLK;            /* listen from the end of our own signal on */
    start = -1; inside = 0;
    int late = 0;
    bool valid = true;
    uhd_async_metadata_handle am;
    uhd_async_metadata_make(&am);
    while (!uhd_tx_streamer_recv_async_msg(txs, &am, 0, &valid) && valid) {
        uhd_async_metadata_event_code_t e;
        uhd_async_metadata_event_code(am, &e);
        if (e != UHD_ASYNC_METADATA_EVENT_CODE_BURST_ACK) late++;
    }
    uhd_async_metadata_free(&am);
    if (late) printf("radio: %d transmit errors (packets late: raise --lead)\n", late);
    printf("## sent %d %.4f %.4f\n", n * copies, end - t1, h1 - t_cmd);
}

static int cmp(const void *a, const void *b) { float x = *(float *)a, y = *(float *)b; return (x > y) - (x < y); }

int main(int argc, char **argv)
{
    static struct option o[] = {{"addr", 1, 0, 'a'}, {"freq", 1, 0, 'f'}, {"rate", 1, 0, 'r'}, {"tx-gain", 1, 0, 't'}, {"rx-gain", 1, 0, 'g'}, {"scale", 1, 0, 's'},
        {"lead", 1, 0, 'l'}, {"quiet-ms", 1, 0, 'q'}, {"period-ms", 1, 0, 'p'}, {"min-ms", 1, 0, 'm'}, {"min-pairs", 1, 0, 'n'}, {"work", 1, 0, 'w'}, {0, 0, 0, 0}};
    int c;
    while ((c = getopt_long(argc, argv, "", o, 0)) != -1) switch (c) {
        case 'a': snprintf(addr, 64, "%s", optarg); break;
        case 'w': snprintf(work, 200, "%s", optarg); break;
        case 'f': freq = atof(optarg); break;
        case 'r': rate = atof(optarg); break;
        case 't': tx_gain = atof(optarg); break;
        case 'g': rx_gain = atof(optarg); break;
        case 's': scale = atof(optarg); break;
        case 'l': lead = atof(optarg); break;
        case 'm': min_ms = atof(optarg); break;
        case 'n': min_pairs = atoi(optarg); break;
        case 'q': quiet_ms = atof(optarg); break;
        case 'p': period_ms = atof(optarg); break;
        default: return 2;
    }
    setvbuf(stdout, 0, _IOLBF, 0);
    char p[300], line[1 << 16];
    snprintf(p, 300, "%s/ring.bin", work);
    int fd = open(p, O_RDWR | O_CREAT | O_TRUNC, 0644);
    if (fd < 0 || ftruncate(fd, 2 * RING)) { printf("radio: no memory for the ring\n"); return 1; }
    ring = mmap(0, 2 * RING, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_POPULATE, fd, 0);
    lev = calloc(RING / BLK, sizeof *lev);
    if (ring == MAP_FAILED) return 1;
    snprintf(p, 300, "addr=%s,recv_buff_size=8000000", addr);                     /* never send_buff_size: see link_radio.py */
    OK(uhd_usrp_make(&usrp, p));
    uhd_tune_request_t tr = {.target_freq = freq, .rf_freq_policy = UHD_TUNE_REQUEST_POLICY_AUTO, .dsp_freq_policy = UHD_TUNE_REQUEST_POLICY_AUTO, .args = ""};
    uhd_tune_result_t res;
    size_t ch = 0, one;
    double got, g1, g2;
    OK(uhd_usrp_set_rx_rate(usrp, rate, 0)); OK(uhd_usrp_set_tx_rate(usrp, rate, 0));
    OK(uhd_usrp_get_rx_rate(usrp, 0, &got));
    if (got - rate > 1 || rate - got > 1) { printf("radio: the USRP cannot do %.3f Msps\n", rate / 1e6); return 1; }
    OK(uhd_usrp_set_rx_freq(usrp, &tr, 0, &res)); OK(uhd_usrp_set_tx_freq(usrp, &tr, 0, &res));
    OK(uhd_usrp_set_normalized_rx_gain(usrp, rx_gain, 0)); OK(uhd_usrp_set_normalized_tx_gain(usrp, tx_gain, 0));
    OK(uhd_usrp_set_rx_antenna(usrp, "TX/RX", 0)); OK(uhd_usrp_set_tx_antenna(usrp, "TX/RX", 0));
    OK(uhd_usrp_get_rx_gain(usrp, 0, "", &g1)); OK(uhd_usrp_get_tx_gain(usrp, 0, "", &g2));
    uhd_stream_args_t ra = {.cpu_format = "sc8", .otw_format = "sc8", .args = "", .channel_list = &ch, .n_channels = 1};
    uhd_stream_args_t ta = {.cpu_format = "sc16", .otw_format = "sc16", .args = "", .channel_list = &ch, .n_channels = 1};
    OK(uhd_rx_streamer_make(&rxs)); OK(uhd_tx_streamer_make(&txs));
    OK(uhd_usrp_get_rx_stream(usrp, &ra, rxs)); OK(uhd_usrp_get_tx_stream(usrp, &ta, txs));
    uhd_rx_streamer_max_num_samps(rxs, &one);
    usleep(300000);                                                             /* local oscillators settle */
    stream(1);
    pthread_t th;
    pthread_create(&th, 0, receiver, 0);
    double t = now();
    while (avail < rate * .3 && now() - t < 5) usleep(10000);
    if (avail < rate * .3) { printf("radio: no samples from the USRP in 5 s\n"); _exit(1); }
    int nb = (int)(rate * .25) / BLK;                                            /* noise = level that 20 % of the blocks stay under */
    float *l = malloc(nb * sizeof *l);
    memcpy(l, lev, nb * sizeof *l); qsort(l, nb, sizeof *l, cmp);
    float noise = l[nb / 5];
    thr = 2.5f * noise > 300 ? 2.5f * noise : 300;
    next_blk = avail / BLK * BLK;
    printf("radio: noise level %.0f, activity threshold %.0f, %zu samples per network packet\n", noise, thr, one);
    printf("## ready %.3f %.1f %.1f %.0f\n", got / 1e6, g1, g2, noise);
    int seen = 0;
    while (fgets(line, sizeof line, stdin)) {
        double tc = now(), a = 0, b = 0;
        static char spec[1 << 16];
        int k = 0;
        if (overflows != seen) { printf("radio: %d receive overflows (samples lost)\n", overflows - seen); seen = overflows; }
        if (!strncmp(line, "quit", 4)) break;
        if (sscanf(line, "more %lf %lf", &a, &b) == 2) {
            if (find(a, (int64_t)(b * 1e-3 * rate)))
                printf("## seg ring %lld %lld %.0f %d %.6f\n", (long long)s_first, (long long)s_end, s_level, s_last, host0 + train / rate);
            else printf("## seg ring 0 0 0 1 0\n");
        } else if (sscanf(line, "load %199s", spec) == 1) {
            k = load(spec);
            if (k < 0) printf("radio: cannot load %s\n", spec);
            printf("## loaded %d %.3f\n", k, now() - tc);
        } else if (sscanf(line, "send %lf %d %65535s", &a, &k, spec) == 3) send_cmd(a * 1e-3, k, spec, tc);
        else printf("## unknown\n");
    }
    running = 0;
    pthread_join(th, 0);
    stream(0);
    uhd_rx_streamer_free(&rxs); uhd_tx_streamer_free(&txs); uhd_usrp_free(&usrp);
    return 0;
}
