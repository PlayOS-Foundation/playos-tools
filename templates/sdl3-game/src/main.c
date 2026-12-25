/*
 * sdl3-game — minimal PlayOS SDK SDL3 starter template (Meson).
 *
 * Uses the SDK SDL3 framework (pkg-config sdl3), the PlayOS-SDL3 bridge
 * (playos-sdl: libplayos input -> SDL virtual gamepad, lifecycle, hints and
 * per-profile storage) and libplayos logging. It opens a fullscreen
 * Wayland/EGL desktop GL 3.3 core context, keeps an ALSA stream open (paused on
 * background), reads the virtual gamepad through SDL_Gamepad, and exits on B or
 * TERMINATE. SPDX-License-Identifier: MIT
 */
#include <SDL3/SDL.h>
#include <playos/playos.h>
#include <playos_sdl/playos_sdl.h>

#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef void (*gl_viewport_fn)(int, int, int, int);
typedef void (*gl_clear_color_fn)(float, float, float, float);
typedef void (*gl_clear_fn)(unsigned int);
typedef const unsigned char *(*gl_get_string_fn)(unsigned int);

typedef struct {
    gl_viewport_fn     viewport;
    gl_clear_color_fn  clear_color;
    gl_clear_fn        clear;
    gl_get_string_fn   get_string;
} gl_api;

typedef struct {
    int               running;
    int               backgrounded;
    unsigned char     accent;
    long              frames;
    SDL_AudioStream  *audio;
    gl_api            gl;
} template_state;

static template_state g;
static const unsigned char k_silence[2048];

static const char *lifecycle_name(PlayOSLifecycleEvent ev)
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

static void on_lifecycle(PlayOSLifecycleEvent ev, void *userdata)
{
    template_state *s = userdata;

    PLAYOS_LOG_I("lifecycle", "event: %s", lifecycle_name(ev));
    switch (ev) {
    case PLAYOS_LIFECYCLE_FOREGROUND:
    case PLAYOS_LIFECYCLE_RESUME:
        s->backgrounded = 0;
        if (s->audio)
            (void)SDL_ResumeAudioStreamDevice(s->audio);
        break;
    case PLAYOS_LIFECYCLE_BACKGROUND:
    case PLAYOS_LIFECYCLE_SUSPEND:
        s->backgrounded = 1;
        if (s->audio)
            (void)SDL_PauseAudioStreamDevice(s->audio);
        break;
    case PLAYOS_LIFECYCLE_TERMINATE:
        s->running = 0;
        break;
    }
}

static SDL_AudioStream *open_audio(void)
{
    SDL_AudioSpec spec;
    SDL_AudioStream *stream;

    memset(&spec, 0, sizeof(spec));
    spec.format = SDL_AUDIO_S16LE;
    spec.channels = 2;
    spec.freq = 48000;
    stream = SDL_OpenAudioDeviceStream(SDL_AUDIO_DEVICE_DEFAULT_PLAYBACK,
                                       &spec, NULL, NULL);
    if (!stream) {
        PLAYOS_LOG_W("audio", "SDL_OpenAudioDeviceStream failed: %s",
                     SDL_GetError());
        return NULL;
    }
    if (!SDL_ResumeAudioStreamDevice(stream))
        PLAYOS_LOG_W("audio", "SDL_ResumeAudioStreamDevice failed: %s",
                     SDL_GetError());
    PLAYOS_LOG_I("audio", "stream open (%d Hz, %d ch, S16)",
                 spec.freq, spec.channels);
    return stream;
}

static SDL_Gamepad *log_joysticks(void)
{
    SDL_Gamepad *pad = NULL;
    int count = 0;
    SDL_JoystickID *ids = SDL_GetJoysticks(&count);
    int i;

    PLAYOS_LOG_I("input", "SDL joysticks=%d", count);
    for (i = 0; i < count; ++i) {
        const char *name = SDL_GetJoystickNameForID(ids[i]);
        int virt = SDL_IsJoystickVirtual(ids[i]) ? 1 : 0;
        int is_pad = SDL_IsGamepad(ids[i]) ? 1 : 0;
        PLAYOS_LOG_I("input", "joystick id=%u name=%s virtual=%d gamepad=%d",
                     (unsigned)ids[i], name ? name : "?", virt, is_pad);
        if (pad == NULL && virt && is_pad)
            pad = SDL_OpenGamepad(ids[i]);
    }
    if (ids)
        SDL_free(ids);
    return pad;
}

static int load_gl(void)
{
    union {
        SDL_FunctionPointer raw;
        gl_viewport_fn     viewport;
        gl_clear_color_fn  clear_color;
        gl_clear_fn        clear;
        gl_get_string_fn   get_string;
    } u;

    u.raw = SDL_GL_GetProcAddress("glViewport");
    g.gl.viewport = u.viewport;
    u.raw = SDL_GL_GetProcAddress("glClearColor");
    g.gl.clear_color = u.clear_color;
    u.raw = SDL_GL_GetProcAddress("glClear");
    g.gl.clear = u.clear;
    u.raw = SDL_GL_GetProcAddress("glGetString");
    g.gl.get_string = u.get_string;
    if (!g.gl.viewport || !g.gl.clear_color || !g.gl.clear)
        return -1;
    return 0;
}

int main(void)
{
    SDL_Window *window = NULL;
    SDL_GLContext ctx = NULL;
    SDL_Gamepad *pad = NULL;
    int exit_code = 1;

    memset(&g, 0, sizeof(g));
    g.running = 1;
    g.accent = 0x60;

    /* Hints and per-profile XDG/HOME must be set before SDL_Init. */
    if (playos_sdl_preinit("com.example.template-sdl3-game") != 0) {
        PLAYOS_LOG_E("boot", "playos_sdl_preinit failed");
        return 1;
    }
    PLAYOS_LOG_I("boot", "sdl3-game template starting (SDL %s, app_id=%s)",
                 SDL_GetRevision(), playos_sdl_app_id());

    /* SDL_INIT_GAMEPAD implies JOYSTICK and installs the gamepad event
     * watcher/state; JOYSTICK alone never updates SDL_Gamepad buttons. */
    if (!SDL_Init(SDL_INIT_VIDEO | SDL_INIT_GAMEPAD)) {
        PLAYOS_LOG_E("boot", "SDL_Init failed: %s", SDL_GetError());
        return 1;
    }
    if (!SDL_InitSubSystem(SDL_INIT_AUDIO))
        PLAYOS_LOG_W("audio", "SDL audio init failed: %s", SDL_GetError());

    if (playos_sdl_init() != 0) {
        PLAYOS_LOG_E("boot", "playos_sdl_init failed: %s", SDL_GetError());
        goto out;
    }
    playos_sdl_set_lifecycle_callback(on_lifecycle, &g);
    g.audio = open_audio();

    PLAYOS_LOG_I("boot", "drivers video=%s audio=%s",
                 SDL_GetCurrentVideoDriver() ? SDL_GetCurrentVideoDriver() : "?",
                 SDL_GetCurrentAudioDriver() ? SDL_GetCurrentAudioDriver() : "?");

    /* Explicit KMS/EGL desktop GL 3.3 core for the gl33 porting target. */
    (void)SDL_GL_SetAttribute(SDL_GL_CONTEXT_MAJOR_VERSION, 3);
    (void)SDL_GL_SetAttribute(SDL_GL_CONTEXT_MINOR_VERSION, 3);
    (void)SDL_GL_SetAttribute(SDL_GL_CONTEXT_PROFILE_MASK,
                              SDL_GL_CONTEXT_PROFILE_CORE);

    window = SDL_CreateWindow("PlayOS SDL3 Template", 1920, 1080,
                              SDL_WINDOW_OPENGL | SDL_WINDOW_FULLSCREEN);
    if (window == NULL) {
        PLAYOS_LOG_E("boot", "SDL_CreateWindow failed: %s", SDL_GetError());
        goto out;
    }
    ctx = SDL_GL_CreateContext(window);
    if (ctx == NULL) {
        PLAYOS_LOG_E("boot", "SDL_GL_CreateContext failed: %s",
                     SDL_GetError());
        goto out;
    }
    (void)SDL_GL_MakeCurrent(window, ctx);
    (void)SDL_GL_SetSwapInterval(1);
    (void)SDL_HideCursor();
    if (load_gl() != 0) {
        PLAYOS_LOG_E("boot", "required GL entry points missing");
        goto out;
    }
    {
        int ww = 0, wh = 0;
        int gmaj = 0, gmin = 0;
        const unsigned char *ver = g.gl.get_string ?
            g.gl.get_string(0x1F02u) : NULL; /* GL_VERSION */
        const unsigned char *ren = g.gl.get_string ?
            g.gl.get_string(0x1F01u) : NULL; /* GL_RENDERER */
        SDL_GetWindowSize(window, &ww, &wh);
        (void)SDL_GL_GetAttribute(SDL_GL_CONTEXT_MAJOR_VERSION, &gmaj);
        (void)SDL_GL_GetAttribute(SDL_GL_CONTEXT_MINOR_VERSION, &gmin);
        PLAYOS_LOG_I("boot", "window %dx%d gl=%d.%d version=%s renderer=%s",
                     ww, wh, gmaj, gmin,
                     ver ? (const char *)ver : "?",
                     ren ? (const char *)ren : "?");
    }
    pad = log_joysticks();
    if (pad)
        PLAYOS_LOG_I("input", "virtual gamepad opened via SDL_OpenGamepad");
    else
        PLAYOS_LOG_W("input", "no virtual gamepad found");

    while (g.running) {
        SDL_Event ev;
        while (SDL_PollEvent(&ev)) {
            if (ev.type == SDL_EVENT_QUIT) {
                g.running = 0;
                break;
            }
            if (ev.type == SDL_EVENT_GAMEPAD_BUTTON_DOWN) {
                PLAYOS_LOG_I("input", "gamepad button=%u down",
                             (unsigned)ev.gbutton.button);
            } else if (ev.type == SDL_EVENT_GAMEPAD_BUTTON_UP) {
                PLAYOS_LOG_I("input", "gamepad button=%u up",
                             (unsigned)ev.gbutton.button);
            } else if (ev.type == SDL_EVENT_GAMEPAD_AXIS_MOTION) {
                PLAYOS_LOG_I("input", "gamepad axis=%u value=%d",
                             (unsigned)ev.gaxis.axis, (int)ev.gaxis.value);
            }
        }
        if (playos_sdl_update() != 0)
            PLAYOS_LOG_W("input", "playos_sdl_update failed: %s",
                         SDL_GetError());
        if (!g.running || playos_sdl_terminate_requested())
            break;
        if (g.backgrounded) {
            SDL_Delay(50);
            continue;
        }

        if (pad) {
            if (SDL_GetGamepadButton(pad, SDL_GAMEPAD_BUTTON_EAST)) {
                g.running = 0;
                break;
            }
            if (SDL_GetGamepadButton(pad, SDL_GAMEPAD_BUTTON_SOUTH))
                g.accent = (g.accent > 0x70) ? 0x30 : 0xa0;
        }
        if (g.audio && SDL_GetAudioStreamQueued(g.audio) < 4096)
            (void)SDL_PutAudioStreamData(g.audio, k_silence,
                                         (int)sizeof(k_silence));

        {
            int ww = 0, wh = 0;
            float a = (float)g.accent / 255.0f;
            SDL_GetWindowSize(window, &ww, &wh);
            g.gl.viewport(0, 0, ww, wh);
            g.gl.clear_color(0.05f, 0.08f + a * 0.30f, 0.15f, 1.0f);
            g.gl.clear(0x00004000u); /* GL_COLOR_BUFFER_BIT */
            SDL_GL_SwapWindow(window);
        }
        g.frames++;
    }

    exit_code = 0;

out:
    if (pad)
        SDL_CloseGamepad(pad);
    if (g.audio)
        SDL_DestroyAudioStream(g.audio);
    playos_sdl_shutdown();
    if (ctx)
        (void)SDL_GL_DestroyContext(ctx);
    SDL_DestroyWindow(window);
    SDL_Quit();
    if (exit_code == 0)
        PLAYOS_LOG_I("exit", "sdl3-game template exiting after %ld frames",
                     g.frames);
    return exit_code;
}
