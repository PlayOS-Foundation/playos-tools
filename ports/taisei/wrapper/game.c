/*
 * Taisei Project PlayOS launcher wrapper (Sprint 107).
 *
 * Maps the PlayOS game contract environment onto Taisei's paths and SDL
 * hints, then execs the Taisei binary so init supervises a single PID.
 *
 * SPDX-License-Identifier: MIT
 */
#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define TAISEI_GAME_ID "org.taisei-project.taisei"
#define TAISEI_PATH_BUF 4096

static void set_env(const char *key, const char *value)
{
    if (value != NULL && value[0] != '\0') {
        if (setenv(key, value, 1) != 0) {
            fprintf(stderr, "taisei wrapper: setenv(%s) failed: %s\n",
                    key, strerror(errno));
        }
    }
}

static int mkdir_p(const char *path)
{
    char buf[TAISEI_PATH_BUF];
    size_t len;
    char *p;

    if (path == NULL || path[0] == '\0') {
        errno = EINVAL;
        return -1;
    }
    len = strlen(path);
    if (len >= sizeof(buf)) {
        errno = ENAMETOOLONG;
        return -1;
    }
    memcpy(buf, path, len + 1);
    if (buf[len - 1] == '/') {
        buf[len - 1] = '\0';
    }
    for (p = buf + 1; *p != '\0'; ++p) {
        if (*p != '/') {
            continue;
        }
        *p = '\0';
        if (mkdir(buf, 0700) != 0 && errno != EEXIST) {
            return -1;
        }
        *p = '/';
    }
    if (mkdir(buf, 0700) != 0 && errno != EEXIST) {
        return -1;
    }
    return 0;
}

static int join_path(char *dst, size_t dst_sz, const char *dir,
                     const char *name)
{
    int n = snprintf(dst, dst_sz, "%s/%s", dir, name);
    return (n > 0 && (size_t)n < dst_sz) ? 0 : -1;
}

int main(int argc, char **argv)
{
    const char *install = getenv("PLAYOS_INSTALL_PATH");
    const char *save = getenv("PLAYOS_SAVE_PATH");
    const char *cache = getenv("PLAYOS_CACHE_PATH");
    const char *home = getenv("HOME");
    char game_dir[TAISEI_PATH_BUF];
    char res_dir[TAISEI_PATH_BUF];
    char exe_path[TAISEI_PATH_BUF];
    char xkb_dir[TAISEI_PATH_BUF];

    (void)argc;

    if (install != NULL && install[0] != '\0') {
        if (snprintf(game_dir, sizeof(game_dir), "%s", install)
                >= (int)sizeof(game_dir)) {
            fprintf(stderr, "taisei wrapper: PLAYOS_INSTALL_PATH too long\n");
            return 127;
        }
    } else if (getcwd(game_dir, sizeof(game_dir)) == NULL) {
        fprintf(stderr, "taisei wrapper: cannot determine game directory: %s\n",
                strerror(errno));
        return 127;
    }

    if (join_path(res_dir, sizeof(res_dir), game_dir, "data") != 0 ||
        join_path(exe_path, sizeof(exe_path), game_dir, "taisei") != 0) {
        fprintf(stderr, "taisei wrapper: game path too long\n");
        return 127;
    }

    set_env("TAISEI_RES_PATH", res_dir);
    set_env("TAISEI_RENDERER", "gl33");
    /* Release builds only log alerts to stderr, and the path lines are
     * emitted before Taisei attaches its storage/log.txt output. Add INFO to
     * the console/stderr levels so init's game-stderr log captures the
     * Resource/Storage/Cache path and startup banner lines. */
    set_env("TAISEI_LOGLVLS_CONSOLE", "+I");
    set_env("TAISEI_LOGLVLS_STDERR", "+I");

    if (save != NULL && save[0] != '\0') {
        set_env("TAISEI_STORAGE_PATH", save);
        set_env("XDG_DATA_HOME", save);
        set_env("XDG_CONFIG_HOME", save);
        /* libxkbcommon looks for $XDG_CONFIG_HOME/xkb; the PlayOS image does
         * not ship /usr/share/X11/xkb, so provide a per-profile directory. */
        if (join_path(xkb_dir, sizeof(xkb_dir), save, "xkb") == 0) {
            (void)mkdir_p(xkb_dir);
        }
    }
    if (cache != NULL && cache[0] != '\0') {
        set_env("TAISEI_CACHE_PATH", cache);
        set_env("XDG_CACHE_HOME", cache);
    }
    if (home == NULL || home[0] == '\0') {
        if (save != NULL && save[0] != '\0') {
            set_env("HOME", save);
        } else if (cache != NULL && cache[0] != '\0') {
            set_env("HOME", cache);
        }
    }

    set_env("SDL_VIDEO_DRIVER", "wayland");
    set_env("SDL_AUDIO_DRIVER", "alsa");
    set_env("SDL_APP_ID", TAISEI_GAME_ID);
    set_env("SDL_VIDEO_WAYLAND_ALLOW_LIBDECOR", "0");
    set_env("SDL_JOYSTICK_LINUX_CLASSIC", "1");
    set_env("SDL_JOYSTICK_HIDAPI", "0");
    set_env("SDL_HIDAPI_UDEV", "0");
    set_env("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1");

    execv(exe_path, argv);
    fprintf(stderr, "taisei wrapper: exec %s failed: %s\n",
            exe_path, strerror(errno));
    return 127;
}
