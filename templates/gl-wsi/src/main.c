/*
 * gl-wsi — PlayOS raw Wayland/EGL reference client (no raylib)
 *
 * Build modes:
 *   PLAYOS_GL_API=gles3 (default)  EGL_OPENGL_ES_API + GLES 3.x context
 *   PLAYOS_GL_API=gl46             EGL_OPENGL_API + desktop OpenGL 4.6 core
 *
 * Implements the PlayOS game-window contract (Sprint 56): fullscreen
 * xdg_toplevel, configure-driven size, first-frame commit, libplayos
 * lifecycle/input/storage/logging, no trusted PlayOS protocols.
 *
 * SPDX-License-Identifier: MIT
 */
#define _POSIX_C_SOURCE 200809L

#include <wayland-client.h>
#include <wayland-egl.h>
#include <EGL/egl.h>
#include <EGL/eglext.h>

#include "xdg-shell-client-protocol.h"
#include <playos/playos.h>

#if defined(PLAYOS_GL_API_GL46)
#  ifndef GL_GLEXT_PROTOTYPES
#    define GL_GLEXT_PROTOTYPES 1
#  endif
#  include <GL/gl.h>
#  include <GL/glext.h>
#  define API_NAME "GL46"
#  define IS_GLES 0
#else
#  include <GLES3/gl3.h>
#  define API_NAME "GLES3"
#  define IS_GLES 1
#endif

#include <errno.h>
#include <signal.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#ifndef EGL_OPENGL_ES3_BIT
#define EGL_OPENGL_ES3_BIT 0x0040
#endif
#ifndef EGL_OPENGL_BIT
#define EGL_OPENGL_BIT 0x0008
#endif
#ifndef EGL_CONTEXT_MAJOR_VERSION
#define EGL_CONTEXT_MAJOR_VERSION 0x3098
#endif
#ifndef EGL_CONTEXT_MINOR_VERSION
#define EGL_CONTEXT_MINOR_VERSION 0x30FB
#endif
#ifndef EGL_CONTEXT_OPENGL_PROFILE_MASK
#define EGL_CONTEXT_OPENGL_PROFILE_MASK 0x30FD
#endif
#ifndef EGL_CONTEXT_OPENGL_CORE_PROFILE_BIT
#define EGL_CONTEXT_OPENGL_CORE_PROFILE_BIT 0x00000001
#endif

typedef struct {
    struct wl_display    *display;
    struct wl_registry   *registry;
    struct wl_compositor *compositor;
    struct xdg_wm_base   *wm_base;

    struct wl_surface    *surface;
    struct xdg_surface   *xdg_surface;
    struct xdg_toplevel  *toplevel;
    struct wl_egl_window *egl_window;

    EGLDisplay egl_display;
    EGLConfig  egl_config;
    EGLContext egl_context;
    EGLSurface egl_surface;

    int width;
    int height;
    int pending_width;
    int pending_height;
    int configured;
    int running;
    int backgrounded;
    int exit_code;

    GLuint program;
    GLuint vao;
    GLuint vbo;
    GLint  loc_time;
    GLint  loc_tint;
    float  tint;
    unsigned long long start_ms;
    unsigned long long next_frame_ms;
    unsigned long long frames;

    playos_button_mask_t prev_buttons;
    int have_prev_buttons;
} app_state;

static app_state g; /* single mutable state struct */

static volatile sig_atomic_t g_signal_stop = 0;

static void
handle_signal(int sig)
{
    (void)sig;
    g_signal_stop = 1;
}

static unsigned long long
now_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (unsigned long long)ts.tv_sec * 1000ULL +
           (unsigned long long)ts.tv_nsec / 1000000ULL;
}

static void
sleep_ms(unsigned long long ms)
{
    struct timespec ts;
    ts.tv_sec = (time_t)(ms / 1000ULL);
    ts.tv_nsec = (long)((ms % 1000ULL) * 1000000ULL);
    while (nanosleep(&ts, &ts) != 0 && errno == EINTR)
        ;
}

static void
log_lifecycle(const char *name)
{
    PLAYOS_LOG_I("lifecycle", "event: %s", name);
}

static const char *
lifecycle_name(PlayOSLifecycleEvent ev)
{
    switch (ev) {
    case PLAYOS_LIFECYCLE_FOREGROUND: return "FOREGROUND";
    case PLAYOS_LIFECYCLE_BACKGROUND: return "BACKGROUND";
    case PLAYOS_LIFECYCLE_SUSPEND:    return "SUSPEND";
    case PLAYOS_LIFECYCLE_RESUME:     return "RESUME";
    case PLAYOS_LIFECYCLE_TERMINATE:  return "TERMINATE";
    }
    return "UNKNOWN";
}

static void
handle_lifecycle(void)
{
    PlayOSLifecycleEvent ev;

    for (;;) {
        int r = playos_lifecycle_poll(&ev);
        if (r != 1)
            break;
        log_lifecycle(lifecycle_name(ev));
        switch (ev) {
        case PLAYOS_LIFECYCLE_FOREGROUND:
        case PLAYOS_LIFECYCLE_RESUME:
            g.backgrounded = 0;
            break;
        case PLAYOS_LIFECYCLE_BACKGROUND:
            g.backgrounded = 1;
            break;
        case PLAYOS_LIFECYCLE_SUSPEND:
            g.backgrounded = 1;
            break;
        case PLAYOS_LIFECYCLE_TERMINATE:
            g.running = 0;
            break;
        }
    }
}

static void
handle_input(void)
{
    PlayOSControllerState cs;
    playos_button_mask_t now;

    if (!playos_input_controller_connected() ||
        playos_input_get_controller_state(&cs) != 0) {
        g.have_prev_buttons = 0;
        return;
    }

    now = cs.buttons;
    if (g.have_prev_buttons) {
        playos_button_mask_t pressed = now & ~g.prev_buttons;
        if (pressed & PLAYOS_BUTTON_EAST) {
            PLAYOS_LOG_I("input", "B pressed -> exiting");
            g.running = 0;
        }
        if (pressed & PLAYOS_BUTTON_SOUTH) {
            g.tint = g.tint > 0.5f ? 0.0f : 1.0f;
            PLAYOS_LOG_I("input", "A pressed -> tint %.1f", g.tint);
        }
    }
    g.prev_buttons = now;
    g.have_prev_buttons = 1;
}

/* ── Wayland listeners ──────────────────────────────────────────────── */

static void
wm_base_handle_ping(void *data, struct xdg_wm_base *wm_base, uint32_t serial)
{
    (void)data;
    xdg_wm_base_pong(wm_base, serial);
}

static const struct xdg_wm_base_listener wm_base_listener = {
    .ping = wm_base_handle_ping,
};

static void
registry_handle_global(void *data, struct wl_registry *registry,
                       uint32_t name, const char *interface, uint32_t version)
{
    (void)data;

    if (strcmp(interface, wl_compositor_interface.name) == 0) {
        uint32_t ver = version < 4 ? version : 4;
        g.compositor = wl_registry_bind(registry, name,
                                        &wl_compositor_interface, ver);
    } else if (strcmp(interface, xdg_wm_base_interface.name) == 0) {
        g.wm_base = wl_registry_bind(registry, name,
                                     &xdg_wm_base_interface, 1);
        xdg_wm_base_add_listener(g.wm_base, &wm_base_listener, NULL);
    }
}

static void
registry_handle_global_remove(void *data, struct wl_registry *registry,
                              uint32_t name)
{
    (void)data;
    (void)registry;
    (void)name;
}

static const struct wl_registry_listener registry_listener = {
    .global = registry_handle_global,
    .global_remove = registry_handle_global_remove,
};

static void
xdg_surface_handle_configure(void *data, struct xdg_surface *xdg_surface,
                             uint32_t serial)
{
    (void)data;
    xdg_surface_ack_configure(xdg_surface, serial);
    g.configured = 1;
}

static const struct xdg_surface_listener xdg_surface_listener = {
    .configure = xdg_surface_handle_configure,
};

static void
xdg_toplevel_handle_configure(void *data, struct xdg_toplevel *toplevel,
                              int32_t width, int32_t height,
                              struct wl_array *states)
{
    (void)data;
    (void)toplevel;
    (void)states;
    if (width > 0 && height > 0) {
        g.pending_width = width;
        g.pending_height = height;
        g.configured = 1;
    }
}

static void
xdg_toplevel_handle_close(void *data, struct xdg_toplevel *toplevel)
{
    (void)data;
    (void)toplevel;
    PLAYOS_LOG_I("window", "close requested");
    g.running = 0;
}

static void
xdg_toplevel_handle_configure_bounds(void *data, struct xdg_toplevel *toplevel,
                                     int32_t width, int32_t height)
{
    (void)data;
    (void)toplevel;
    (void)width;
    (void)height;
}

static const struct xdg_toplevel_listener xdg_toplevel_listener = {
    .configure = xdg_toplevel_handle_configure,
    .close = xdg_toplevel_handle_close,
    .configure_bounds = xdg_toplevel_handle_configure_bounds,
};

/* ── Wayland / EGL setup ────────────────────────────────────────────── */

static int
init_wayland(void)
{
    const char *display_name = getenv("WAYLAND_DISPLAY");
    if (!display_name || !display_name[0])
        display_name = "playos-0";

    g.display = wl_display_connect(display_name);
    if (!g.display) {
        fprintf(stderr, "gl-wsi: wl_display_connect(%s) failed\n",
                display_name);
        return -1;
    }

    g.registry = wl_display_get_registry(g.display);
    wl_registry_add_listener(g.registry, &registry_listener, NULL);
    wl_display_roundtrip(g.display);

    if (!g.compositor || !g.wm_base) {
        fprintf(stderr, "gl-wsi: required globals missing "
                "(wl_compositor=%p xdg_wm_base=%p)\n",
                (void *)g.compositor, (void *)g.wm_base);
        return -1;
    }

    g.surface = wl_compositor_create_surface(g.compositor);
    if (!g.surface)
        return -1;
    g.xdg_surface = xdg_wm_base_get_xdg_surface(g.wm_base, g.surface);
    if (!g.xdg_surface)
        return -1;
    xdg_surface_add_listener(g.xdg_surface, &xdg_surface_listener, NULL);

    g.toplevel = xdg_surface_get_toplevel(g.xdg_surface);
    if (!g.toplevel)
        return -1;
    xdg_toplevel_add_listener(g.toplevel, &xdg_toplevel_listener, NULL);
    xdg_toplevel_set_title(g.toplevel, "GL WSI Demo");
    {
        const char *game_id = getenv("PLAYOS_GAME_ID");
        xdg_toplevel_set_app_id(g.toplevel,
                                (game_id && game_id[0]) ? game_id : "gl-wsi");
    }
    xdg_toplevel_set_fullscreen(g.toplevel, NULL);

    /* Initial commit with no buffer requests the first configure. */
    wl_surface_commit(g.surface);
    wl_display_roundtrip(g.display);

    if (!g.configured) {
        /* Some paths may deliver configure later; still require a roundtrip. */
        wl_display_roundtrip(g.display);
    }

    g.width = g.pending_width > 0 ? g.pending_width : 1280;
    g.height = g.pending_height > 0 ? g.pending_height : 720;
    if (g.width <= 0 || g.height <= 0) {
        g.width = 1280;
        g.height = 720;
    }
    return 0;
}

static int
init_egl(void)
{
    EGLint major = 0, minor = 0;
    EGLint cfg_attrs[] = {
        EGL_SURFACE_TYPE, EGL_WINDOW_BIT,
        EGL_RENDERABLE_TYPE, IS_GLES ? EGL_OPENGL_ES3_BIT : EGL_OPENGL_BIT,
        EGL_RED_SIZE, 8,
        EGL_GREEN_SIZE, 8,
        EGL_BLUE_SIZE, 8,
        EGL_ALPHA_SIZE, 8,
        EGL_NONE
    };
    EGLint es_ctx_attrs[] = {
        EGL_CONTEXT_CLIENT_VERSION, 3,
        EGL_NONE
    };
    EGLint gl_ctx_attrs[] = {
        EGL_CONTEXT_MAJOR_VERSION, 4,
        EGL_CONTEXT_MINOR_VERSION, 6,
        EGL_CONTEXT_OPENGL_PROFILE_MASK, EGL_CONTEXT_OPENGL_CORE_PROFILE_BIT,
        EGL_NONE
    };
    EGLint ncfg = 0;

    g.egl_display = eglGetDisplay((EGLNativeDisplayType)g.display);
    if (g.egl_display == EGL_NO_DISPLAY) {
        fprintf(stderr, "gl-wsi: eglGetDisplay failed\n");
        return -1;
    }
    if (!eglInitialize(g.egl_display, &major, &minor)) {
        fprintf(stderr, "gl-wsi: eglInitialize failed: 0x%x\n",
                eglGetError());
        return -1;
    }
    if (!eglBindAPI(IS_GLES ? EGL_OPENGL_ES_API : EGL_OPENGL_API)) {
        fprintf(stderr, "gl-wsi: eglBindAPI failed: 0x%x\n", eglGetError());
        return -1;
    }
    if (!eglChooseConfig(g.egl_display, cfg_attrs, &g.egl_config, 1, &ncfg) ||
        ncfg == 0) {
        fprintf(stderr, "gl-wsi: eglChooseConfig failed: 0x%x\n",
                eglGetError());
        return -1;
    }
    g.egl_context = eglCreateContext(g.egl_display, g.egl_config,
                                     EGL_NO_CONTEXT,
                                     IS_GLES ? es_ctx_attrs : gl_ctx_attrs);
    if (g.egl_context == EGL_NO_CONTEXT) {
        fprintf(stderr, "gl-wsi: eglCreateContext failed: 0x%x\n",
                eglGetError());
        return -1;
    }

    g.egl_window = wl_egl_window_create(g.surface, g.width, g.height);
    if (!g.egl_window) {
        fprintf(stderr, "gl-wsi: wl_egl_window_create failed\n");
        return -1;
    }
    g.egl_surface = eglCreateWindowSurface(g.egl_display, g.egl_config,
                                           (EGLNativeWindowType)g.egl_window,
                                           NULL);
    if (g.egl_surface == EGL_NO_SURFACE) {
        fprintf(stderr, "gl-wsi: eglCreateWindowSurface failed: 0x%x\n",
                eglGetError());
        return -1;
    }
    if (!eglMakeCurrent(g.egl_display, g.egl_surface, g.egl_surface,
                        g.egl_context)) {
        fprintf(stderr, "gl-wsi: eglMakeCurrent failed: 0x%x\n",
                eglGetError());
        return -1;
    }
    eglSwapInterval(g.egl_display, 0);
    PLAYOS_LOG_I("egl", "initialized EGL %d.%d", major, minor);
    return 0;
}

/* ── GL setup ───────────────────────────────────────────────────────── */

static char *
read_text_file(const char *path)
{
    FILE *f = fopen(path, "rb");
    long sz;
    char *buf;

    if (!f) {
        fprintf(stderr, "gl-wsi: cannot open %s: %s\n", path,
                strerror(errno));
        return NULL;
    }
    if (fseek(f, 0, SEEK_END) != 0) {
        fclose(f);
        return NULL;
    }
    sz = ftell(f);
    if (sz < 0 || sz > (1L << 20)) {
        fclose(f);
        return NULL;
    }
    rewind(f);
    buf = malloc((size_t)sz + 1);
    if (!buf) {
        fclose(f);
        return NULL;
    }
    if (fread(buf, 1, (size_t)sz, f) != (size_t)sz) {
        free(buf);
        fclose(f);
        return NULL;
    }
    buf[sz] = '\0';
    fclose(f);
    return buf;
}

static GLuint
compile_shader(GLenum type, const char *src, const char *label)
{
    GLuint sh = glCreateShader(type);
    GLint ok = 0;

    glShaderSource(sh, 1, &src, NULL);
    glCompileShader(sh);
    glGetShaderiv(sh, GL_COMPILE_STATUS, &ok);
    if (!ok) {
        char log[1024];
        GLsizei len = 0;
        glGetShaderInfoLog(sh, (GLsizei)sizeof(log), &len, log);
        log[len < (GLsizei)sizeof(log) ? len : (GLsizei)sizeof(log) - 1] = '\0';
        fprintf(stderr, "gl-wsi: %s shader compile failed: %s\n",
                label, log);
        glDeleteShader(sh);
        return 0;
    }
    return sh;
}

static int
init_gl(void)
{
    const char *vs_path = IS_GLES ? "resources/quad_gles3.vs"
                                  : "resources/quad_gl46.vs";
    const char *fs_path = IS_GLES ? "resources/quad_gles3.fs"
                                  : "resources/quad_gl46.fs";
    char *vs_src = read_text_file(vs_path);
    char *fs_src = read_text_file(fs_path);
    GLuint vs = 0, fs = 0;
    GLint ok = 0;
    const char *version, *renderer;
    static const float verts[] = {
        -1.0f, -1.0f, 0.0f, 0.0f,
         1.0f, -1.0f, 1.0f, 0.0f,
        -1.0f,  1.0f, 0.0f, 1.0f,
         1.0f,  1.0f, 1.0f, 1.0f
    };

    if (!vs_src || !fs_src) {
        free(vs_src);
        free(fs_src);
        return -1;
    }
    vs = compile_shader(GL_VERTEX_SHADER, vs_src, "vertex");
    fs = compile_shader(GL_FRAGMENT_SHADER, fs_src, "fragment");
    free(vs_src);
    free(fs_src);
    if (!vs || !fs) {
        if (vs) glDeleteShader(vs);
        if (fs) glDeleteShader(fs);
        return -1;
    }
    g.program = glCreateProgram();
    glAttachShader(g.program, vs);
    glAttachShader(g.program, fs);
    glLinkProgram(g.program);
    glGetProgramiv(g.program, GL_LINK_STATUS, &ok);
    glDeleteShader(vs);
    glDeleteShader(fs);
    if (!ok) {
        char log[1024];
        GLsizei len = 0;
        glGetProgramInfoLog(g.program, (GLsizei)sizeof(log), &len, log);
        log[len < (GLsizei)sizeof(log) ? len : (GLsizei)sizeof(log) - 1] = '\0';
        fprintf(stderr, "gl-wsi: program link failed: %s\n", log);
        return -1;
    }

    g.loc_time = glGetUniformLocation(g.program, "u_time");
    g.loc_tint = glGetUniformLocation(g.program, "u_tint");

    glGenVertexArrays(1, &g.vao);
    glBindVertexArray(g.vao);
    glGenBuffers(1, &g.vbo);
    glBindBuffer(GL_ARRAY_BUFFER, g.vbo);
    glBufferData(GL_ARRAY_BUFFER, (GLsizeiptr)sizeof(verts), verts,
                 GL_STATIC_DRAW);
    glEnableVertexAttribArray(0);
    glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 4 * (GLsizei)sizeof(float),
                          (const void *)0);
    glEnableVertexAttribArray(1);
    glVertexAttribPointer(1, 2, GL_FLOAT, GL_FALSE, 4 * (GLsizei)sizeof(float),
                          (const void *)(2 * sizeof(float)));

    version = (const char *)glGetString(GL_VERSION);
    renderer = (const char *)glGetString(GL_RENDERER);
    fprintf(stderr, "WINDOW: API=%s VERSION=%s RENDERER=%s\n",
            API_NAME, version ? version : "?", renderer ? renderer : "?");
    fflush(stderr);
    return 0;
}

/* ── Frame loop ─────────────────────────────────────────────────────── */

static int
pump_wayland(int timeout_ms)
{
    struct pollfd fds[2];
    int n = 0;
    int lc_fd;

    if (!g.display)
        return -1;

    wl_display_dispatch_pending(g.display);
    if (wl_display_flush(g.display) < 0)
        return -1;

    fds[0].fd = wl_display_get_fd(g.display);
    fds[0].events = POLLIN;
    fds[0].revents = 0;
    n = 1;
    lc_fd = playos_lifecycle_fd();
    if (lc_fd >= 0) {
        fds[n].fd = lc_fd;
        fds[n].events = POLLIN;
        fds[n].revents = 0;
        n++;
    }

    if (poll(fds, (nfds_t)n, timeout_ms) > 0) {
        if (fds[0].revents & (POLLIN | POLLERR | POLLHUP)) {
            if (wl_display_dispatch(g.display) < 0)
                return -1;
        }
    }
    wl_display_dispatch_pending(g.display);
    return 0;
}

static void
sync_size(void)
{
    if (g.pending_width > 0 && g.pending_height > 0 &&
        (g.pending_width != g.width || g.pending_height != g.height)) {
        g.width = g.pending_width;
        g.height = g.pending_height;
        if (g.egl_window)
            wl_egl_window_resize(g.egl_window, g.width, g.height, 0, 0);
        glViewport(0, 0, g.width, g.height);
        PLAYOS_LOG_I("window", "configured size %dx%d", g.width, g.height);
    }
}

static void
render_frame(void)
{
    double t = (double)(now_ms() - g.start_ms) / 1000.0;

    glViewport(0, 0, g.width, g.height);
    glClearColor(0.04f, 0.06f, 0.12f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT);
    glUseProgram(g.program);
    if (g.loc_time >= 0)
        glUniform1f(g.loc_time, (float)t);
    if (g.loc_tint >= 0)
        glUniform1f(g.loc_tint, g.tint);
    glBindVertexArray(g.vao);
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
    eglSwapBuffers(g.egl_display, g.egl_surface);
    g.frames++;
}

static void
cleanup(void)
{
    if (g.program) {
        glDeleteProgram(g.program);
        g.program = 0;
    }
    if (g.vbo) {
        glDeleteBuffers(1, &g.vbo);
        g.vbo = 0;
    }
    if (g.vao) {
        glDeleteVertexArrays(1, &g.vao);
        g.vao = 0;
    }
    if (g.egl_display != EGL_NO_DISPLAY) {
        eglMakeCurrent(g.egl_display, EGL_NO_SURFACE, EGL_NO_SURFACE,
                       EGL_NO_CONTEXT);
        if (g.egl_surface != EGL_NO_SURFACE)
            eglDestroySurface(g.egl_display, g.egl_surface);
        if (g.egl_window)
            wl_egl_window_destroy(g.egl_window);
        if (g.egl_context != EGL_NO_CONTEXT)
            eglDestroyContext(g.egl_display, g.egl_context);
        eglTerminate(g.egl_display);
    } else if (g.egl_window) {
        wl_egl_window_destroy(g.egl_window);
    }
    if (g.toplevel)
        xdg_toplevel_destroy(g.toplevel);
    if (g.xdg_surface)
        xdg_surface_destroy(g.xdg_surface);
    if (g.surface)
        wl_surface_destroy(g.surface);
    if (g.wm_base)
        xdg_wm_base_destroy(g.wm_base);
    if (g.compositor)
        wl_compositor_destroy(g.compositor);
    if (g.registry)
        wl_registry_destroy(g.registry);
    if (g.display) {
        wl_display_flush(g.display);
        wl_display_disconnect(g.display);
    }
}

int
main(void)
{
    g.egl_display = EGL_NO_DISPLAY;
    g.egl_context = EGL_NO_CONTEXT;
    g.egl_surface = EGL_NO_SURFACE;
    g.running = 1;
    signal(SIGTERM, handle_signal);
    signal(SIGINT, handle_signal);

    if (init_wayland() != 0 || init_egl() != 0 || init_gl() != 0) {
        cleanup();
        return 1;
    }

    PLAYOS_LOG_I("gl-wsi", "API=%s size=%dx%d", API_NAME, g.width,
                 g.height);
    g.start_ms = now_ms();
    g.next_frame_ms = g.start_ms;

    while (g.running && !g_signal_stop) {
        long long elapsed;

        handle_lifecycle();
        if (!g.running || g_signal_stop)
            break;

        if (pump_wayland(g.backgrounded ? 50 : 0) != 0) {
            if (g_signal_stop)
                break;
            g.exit_code = 1;
            break;
        }
        if (g_signal_stop)
            break;
        sync_size();
        handle_input();

        if (!g.running || g.backgrounded)
            continue;

        render_frame();

        elapsed = (long long)(now_ms() - g.next_frame_ms);
        if (elapsed < 0)
            elapsed = 0;
        if (elapsed < 16)
            sleep_ms((unsigned long long)(16 - elapsed));
        g.next_frame_ms += 16;
        if (g.next_frame_ms < now_ms())
            g.next_frame_ms = now_ms();
    }

    PLAYOS_LOG_I("gl-wsi", "exiting frames=%llu", g.frames);
    cleanup();
    return g.exit_code;
}
