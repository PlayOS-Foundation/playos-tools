/* SPDX-License-Identifier: MIT */
/* Host test for playos_perf.h: golden compute vectors, no-op, line shape. */
#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#ifndef _DEFAULT_SOURCE
#define _DEFAULT_SOURCE
#endif
#define PLAYOS_PERF_IMPLEMENTATION
#include "playos_perf.h"

#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int failures;
#define CHECK(cond) do { \
    if (!(cond)) { fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); failures++; } \
} while (0)

static int
near(double a, double b)
{
    double d = a - b;
    if (d < 0) d = -d;
    return d <= 0.02;
}

static void
test_vectors(void)
{
    playos_perf__stats_t st;
    double v1[] = {16, 16, 17, 20, 100};
    CHECK(playos_perf__compute(v1, 5, &st) == 1);
    CHECK(st.frames == 5);
    CHECK(near(st.avg_ms, 33.80));
    CHECK(near(st.p50_ms, 17.00));
    CHECK(near(st.p95_ms, 100.00));
    CHECK(near(st.p99_ms, 100.00));
    CHECK(near(st.max_ms, 100.00));
    CHECK(near(st.fps_avg, 29.59));
    CHECK(near(st.fps_1pct_low, 10.00));
    CHECK(near(st.fps_0_1pct_low, 10.00));

    double v2[200];
    for (int i = 0; i < 198; i++) v2[i] = 16.0;
    v2[198] = 50.0; v2[199] = 50.0;
    CHECK(playos_perf__compute(v2, 200, &st) == 1);
    CHECK(st.frames == 200);
    CHECK(near(st.avg_ms, 16.34));
    CHECK(near(st.p50_ms, 16.00));
    CHECK(near(st.p95_ms, 16.00));
    CHECK(near(st.p99_ms, 16.00));
    CHECK(near(st.max_ms, 50.00));
    CHECK(near(st.fps_avg, 61.20));
    CHECK(near(st.fps_1pct_low, 20.00));
    CHECK(near(st.fps_0_1pct_low, 20.00));

    double v3[300];
    for (int i = 0; i < 300; i++) v3[i] = 16.0;
    CHECK(playos_perf__compute(v3, 300, &st) == 1);
    CHECK(st.frames == 300);
    CHECK(near(st.avg_ms, 16.00));
    CHECK(near(st.p50_ms, 16.00));
    CHECK(near(st.p95_ms, 16.00));
    CHECK(near(st.p99_ms, 16.00));
    CHECK(near(st.max_ms, 16.00));
    CHECK(near(st.fps_avg, 62.50));
    CHECK(near(st.fps_1pct_low, 62.50));
    CHECK(near(st.fps_0_1pct_low, 62.50));

    CHECK(playos_perf__compute(v1, 0, &st) == 0);
    double bad[] = {0.0, -5.0, 70000.0};
    CHECK(playos_perf__compute(bad, 3, &st) == 0);
}

static size_t
read_file(const char *path, char *buf, size_t bufsz)
{
    int fd = open(path, O_RDONLY);
    if (fd < 0)
        return 0;
    ssize_t n = read(fd, buf, bufsz - 1);
    close(fd);
    if (n < 0) n = 0;
    buf[n] = '\0';
    return (size_t)n;
}

static void
redirect_stderr(int fd)
{
    dup2(fd, STDERR_FILENO);
}

static void
test_disabled_and_enabled(void)
{
    char tmpl[] = "/tmp/playos_perf_test_XXXXXX";
    int fd = mkstemp(tmpl);
    CHECK(fd >= 0);
    if (fd < 0)
        return;
    int saved = dup(STDERR_FILENO);
    CHECK(saved >= 0);

    /* Disabled: no writes, no environment mutation required. */
    unsetenv("PLAYOS_METRICS");
    unsetenv("PLAYOS_GAME_ID");
    playos_perf__enabled_cache = -1;
    redirect_stderr(fd);
    playos_perf_frame(16.0);
    playos_perf_mark("shader_compile", 12.0);
    fsync(fd);
    redirect_stderr(saved);
    char buf[4096];
    size_t n = read_file(tmpl, buf, sizeof(buf));
    CHECK(n == 0);
    CHECK(playos_perf_enabled() == 0);

    /* Enabled, zero-length window (test build) -> immediate line on frame. */
    setenv("PLAYOS_METRICS", "1", 1);
    setenv("PLAYOS_GAME_ID", "com.playos.sample-bunnymark", 1);
    playos_perf__enabled_cache = -1;
    playos_perf__initialized = 0;
    playos_perf__n = 0;
    playos_perf__mark_count = 0;
    playos_perf_mark("shader_compile", 12.5);
    playos_perf_mark("not valid!", 1.0);
    playos_perf_mark("too_many", 1.0);
    for (int i = 0; i < 10; i++)
        playos_perf_mark("extra_mark", 1.0);
    redirect_stderr(fd);
    playos_perf_frame(-1.0);
    playos_perf_frame(16.5);
    fsync(fd);
    redirect_stderr(saved);
    n = read_file(tmpl, buf, sizeof(buf));
    CHECK(n > 0);
    CHECK(strncmp(buf, "PERF {\"v\":1,", 12) == 0);
    CHECK(strstr(buf, "\"origin\":\"game\"") != NULL);
    CHECK(strstr(buf, "\"role\":\"game\"") != NULL);
    CHECK(strstr(buf, "\"app\":\"com.playos.sample-bunnymark\"") != NULL);
    CHECK(strstr(buf, "\"pid\":") != NULL);
    CHECK(strstr(buf, "\"frames\":1") != NULL);
    CHECK(strstr(buf, "\"shader_compile\"") != NULL);
    CHECK(strstr(buf, "not valid") == NULL);
    CHECK(n <= 1024);

    dup2(saved, STDERR_FILENO);
    close(saved);
    close(fd);
    unlink(tmpl);
    unsetenv("PLAYOS_METRICS");
    unsetenv("PLAYOS_GAME_ID");
}

int
main(void)
{
    test_vectors();
    test_disabled_and_enabled();
    if (failures)
        return 1;
    printf("PASS: playos_perf.h golden vectors, no-op and record shape\n");
    return 0;
}
