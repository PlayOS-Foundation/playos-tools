/*
 * playos_perf.h — optional header-only frame telemetry for PlayOS SDK apps.
 *
 * Not part of libplayos: standalone C99/C++11, no heap, no threads.
 * Include it in exactly one .c/.cc translation unit with
 * PLAYOS_PERF_IMPLEMENTATION defined before the include:
 *
 *     #define PLAYOS_PERF_IMPLEMENTATION
 *     #include <playos_perf.h>
 *
 * Other translation units include <playos_perf.h> without the macro.
 * Telemetry is a no-op unless the environment variable PLAYOS_METRICS is "1"
 * (dev images set it for game processes only). Enabled builds emit one
 * `PERF {json}` line to stderr per 5 s window with at least one frame.
 *
 * The record schema and formulas are specified in
 * playos-spec/src/performance-metrics.md.
 *
 * Mirrored at playos-refdistro/br2-external/package/playos-samples/playos_perf.h
 * for the direct Buildroot sample build; keep the two copies identical.
 *
 * SPDX-License-Identifier: MIT
 */
#ifndef PLAYOS_PERF_H
#define PLAYOS_PERF_H

#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 199309L
#endif

#ifdef __cplusplus
extern "C" {
#endif

int  playos_perf_enabled(void);
void playos_perf_frame(double frame_ms);
void playos_perf_mark(const char *name, double ms);

#ifdef PLAYOS_PERF_IMPLEMENTATION

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#ifndef PLAYOS_PERF_RING_CAP
#define PLAYOS_PERF_RING_CAP 2048
#endif
#ifndef PLAYOS_PERF_WINDOW_MS
#define PLAYOS_PERF_WINDOW_MS 5000
#endif
#ifndef PLAYOS_PERF_MAX_MARKS
#define PLAYOS_PERF_MAX_MARKS 8
#endif

typedef struct {
    int    frames;
    double avg_ms;
    double p50_ms;
    double p95_ms;
    double p99_ms;
    double max_ms;
    double fps_avg;
    double fps_1pct_low;
    double fps_0_1pct_low;
} playos_perf__stats_t;

static double playos_perf__samples[PLAYOS_PERF_RING_CAP];
static double playos_perf__sorted[PLAYOS_PERF_RING_CAP];
static int    playos_perf__n;
static int    playos_perf__initialized;
static long long playos_perf__window_start_ms;

static struct {
    char   name[33];
    double ms;
} playos_perf__marks[PLAYOS_PERF_MAX_MARKS];
static int playos_perf__mark_count;

static int playos_perf__enabled_cache = -1;

static int
playos_perf__cmp(const void *a, const void *b)
{
    double x = *(const double *)a;
    double y = *(const double *)b;
    return (x > y) - (x < y);
}

static int
playos_perf__pct_index(int n, int pct)
{
    int idx = (pct * n + 99) / 100 - 1;
    if (idx < 0) idx = 0;
    if (idx >= n) idx = n - 1;
    return idx;
}

static int
playos_perf__compute(const double *intervals_ms, int n,
                     playos_perf__stats_t *out)
{
    if (!out)
        return 0;
    memset(out, 0, sizeof(*out));
    if (!intervals_ms || n <= 0)
        return 0;
    if (n > PLAYOS_PERF_RING_CAP)
        n = PLAYOS_PERF_RING_CAP;

    double sum = 0.0;
    int used = 0;
    for (int i = 0; i < n; i++) {
        double v = intervals_ms[i];
        if (!(v > 0.0 && v <= 60000.0))
            continue;
        playos_perf__sorted[used++] = v;
        sum += v;
    }
    if (used == 0)
        return 0;

    qsort(playos_perf__sorted, (size_t)used, sizeof(double), playos_perf__cmp);
    out->frames = used;
    out->avg_ms = sum / (double)used;
    out->p50_ms = playos_perf__sorted[playos_perf__pct_index(used, 50)];
    out->p95_ms = playos_perf__sorted[playos_perf__pct_index(used, 95)];
    out->p99_ms = playos_perf__sorted[playos_perf__pct_index(used, 99)];
    out->max_ms = playos_perf__sorted[used - 1];
    out->fps_avg = out->avg_ms > 0.0 ? 1000.0 / out->avg_ms : 0.0;

    int k1 = (used + 99) / 100;
    if (k1 < 1) k1 = 1;
    int k0 = (used + 999) / 1000;
    if (k0 < 1) k0 = 1;
    double slow1 = 0.0, slow0 = 0.0;
    for (int i = 0; i < k1; i++)
        slow1 += playos_perf__sorted[used - 1 - i];
    for (int i = 0; i < k0; i++)
        slow0 += playos_perf__sorted[used - 1 - i];
    double mean1 = slow1 / (double)k1;
    double mean0 = slow0 / (double)k0;
    out->fps_1pct_low = mean1 > 0.0 ? 1000.0 / mean1 : 0.0;
    out->fps_0_1pct_low = mean0 > 0.0 ? 1000.0 / mean0 : 0.0;
    return 1;
}

static long long
playos_perf__now_ms(void)
{
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
        return 0;
    return (long long)ts.tv_sec * 1000LL + (long long)(ts.tv_nsec / 1000000L);
}

static int
playos_perf__text_ok(const char *s, size_t maxlen, size_t *out_len)
{
    if (!s || !s[0])
        return 0;
    size_t len = strlen(s);
    if (len > maxlen)
        return 0;
    for (size_t i = 0; i < len; i++) {
        unsigned char c = (unsigned char)s[i];
        int ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                 (c >= '0' && c <= '9') || c == '.' || c == '_' || c == '-';
        if (!ok)
            return 0;
    }
    if (out_len)
        *out_len = len;
    return 1;
}

static void
playos_perf__flush(long long now_ms, long long window_ms)
{
    playos_perf__stats_t st;
    if (!playos_perf__compute(playos_perf__samples, playos_perf__n, &st))
        return;

    char app_part[96] = "";
    const char *app = getenv("PLAYOS_GAME_ID");
    size_t app_len = 0;
    if (app && playos_perf__text_ok(app, 64, &app_len)) {
        (void)app_len;
        snprintf(app_part, sizeof(app_part), ",\"app\":\"%s\"", app);
    }

    char marks_part[512] = "";
    if (playos_perf__mark_count > 0) {
        size_t off = 0;
        int left = (int)sizeof(marks_part);
        int w = snprintf(marks_part + off, (size_t)left, ",\"marks\":[");
        if (w > 0 && w < left) {
            off += (size_t)w;
            left -= w;
        }
        for (int i = 0; i < playos_perf__mark_count; i++) {
            w = snprintf(marks_part + off, (size_t)left, "%s{\"name\":\"%s\",\"ms\":%.2f}",
                         i ? "," : "", playos_perf__marks[i].name,
                         playos_perf__marks[i].ms);
            if (w > 0 && w < left) {
                off += (size_t)w;
                left -= w;
            } else {
                left = 0;
                break;
            }
        }
        if (left > 1) {
            w = snprintf(marks_part + off, (size_t)left, "]");
            if (w <= 0 || w >= left)
                marks_part[0] = '\0';
        } else {
            marks_part[0] = '\0';
        }
    }

    char line[1024];
    int len = snprintf(line, sizeof(line),
        "PERF {\"v\":1,\"kind\":\"perf\",\"ts_ms\":%lld,\"origin\":\"game\","
        "\"role\":\"game\"%s,\"pid\":%ld,\"window_ms\":%lld,\"frames\":%d,"
        "\"fps_avg\":%.2f,\"frame_ms\":{\"avg\":%.2f,\"p50\":%.2f,\"p95\":%.2f,"
        "\"p99\":%.2f,\"max\":%.2f},\"lows\":{\"fps_1pct\":%.2f,"
        "\"fps_0_1pct\":%.2f}%s}\n",
        now_ms, app_part, (long)getpid(), window_ms, st.frames,
        st.fps_avg, st.avg_ms, st.p50_ms, st.p95_ms, st.p99_ms, st.max_ms,
        st.fps_1pct_low, st.fps_0_1pct_low, marks_part);
    if (len > 0 && (size_t)len < sizeof(line)) {
        ssize_t wr = write(STDERR_FILENO, line, (size_t)len);
        (void)wr;
    }
}

int
playos_perf_enabled(void)
{
    if (playos_perf__enabled_cache < 0) {
        const char *v = getenv("PLAYOS_METRICS");
        playos_perf__enabled_cache = (v && strcmp(v, "1") == 0) ? 1 : 0;
    }
    return playos_perf__enabled_cache;
}

void
playos_perf_frame(double frame_ms)
{
    if (!playos_perf_enabled())
        return;
    if (!(frame_ms > 0.0 && frame_ms <= 60000.0))
        return;

    long long now = playos_perf__now_ms();
    if (!playos_perf__initialized) {
        playos_perf__initialized = 1;
        playos_perf__window_start_ms = now;
    }
    if (playos_perf__n >= PLAYOS_PERF_RING_CAP) {
        memmove(&playos_perf__samples[0], &playos_perf__samples[1],
                (size_t)(PLAYOS_PERF_RING_CAP - 1) * sizeof(double));
        playos_perf__n = PLAYOS_PERF_RING_CAP - 1;
    }
    playos_perf__samples[playos_perf__n++] = frame_ms;

    if (now - playos_perf__window_start_ms >= PLAYOS_PERF_WINDOW_MS) {
        long long window_ms = now - playos_perf__window_start_ms;
        if (playos_perf__n > 0)
            playos_perf__flush(now, window_ms);
        playos_perf__n = 0;
        playos_perf__mark_count = 0;
        playos_perf__window_start_ms = now;
    }
}

void
playos_perf_mark(const char *name, double ms)
{
    if (!playos_perf_enabled())
        return;
    size_t len = 0;
    if (!playos_perf__text_ok(name, 32, &len))
        return;
    if (!(ms == ms && ms >= 0.0 && ms <= 1000000.0))
        return;
    if (playos_perf__mark_count >= PLAYOS_PERF_MAX_MARKS)
        return;
    int idx = playos_perf__mark_count++;
    memcpy(playos_perf__marks[idx].name, name, len + 1);
    playos_perf__marks[idx].ms = ms;
}

#endif /* PLAYOS_PERF_IMPLEMENTATION */

#ifdef __cplusplus
}
#endif

#endif /* PLAYOS_PERF_H */
