/*
 * sdl3-game — minimal PlayOS SDK SDL3 starter template (Meson).
 *
 * Uses the SDK SDL3 framework (pkg-config sdl3) and libplayos lifecycle/input.
 * SPDX-License-Identifier: MIT
 */
#include <SDL3/SDL.h>
#include <playos/playos.h>

#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    int                    running;
    int                    backgrounded;
    int                    controller_connected;
    unsigned char          accent;
    long                   frames;
    PlayOSControllerState  controller;
} template_state;

static template_state g;
static volatile sig_atomic_t g_stop_requested = 0;

static void on_stop_signal(int sig)
{
    (void)sig;
    g_stop_requested = 1;
}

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

static void handle_lifecycle(void)
{
    PlayOSLifecycleEvent ev;
    while (playos_lifecycle_poll(&ev) == 1) {
        PLAYOS_LOG_I("lifecycle", "event: %s", lifecycle_name(ev));
        switch (ev) {
        case PLAYOS_LIFECYCLE_FOREGROUND:
        case PLAYOS_LIFECYCLE_RESUME:
            g.backgrounded = 0;
            break;
        case PLAYOS_LIFECYCLE_BACKGROUND:
        case PLAYOS_LIFECYCLE_SUSPEND:
            g.backgrounded = 1;
            break;
        case PLAYOS_LIFECYCLE_TERMINATE:
            g.running = 0;
            break;
        }
    }
}

int main(void)
{
    SDL_Window *window = NULL;
    SDL_Renderer *renderer = NULL;

    memset(&g, 0, sizeof(g));
    g.running = 1;
    g.accent = 0x60;
    signal(SIGTERM, on_stop_signal);
    signal(SIGINT, on_stop_signal);

    PLAYOS_LOG_I("boot", "sdl3-game template starting (SDL %s)", SDL_GetRevision());
    if (!SDL_Init(SDL_INIT_VIDEO)) {
        PLAYOS_LOG_E("boot", "SDL_Init failed: %s", SDL_GetError());
        return 1;
    }

    SDL_GL_SetAttribute(SDL_GL_CONTEXT_MAJOR_VERSION, 3);
    SDL_GL_SetAttribute(SDL_GL_CONTEXT_MINOR_VERSION, 3);
    SDL_GL_SetAttribute(SDL_GL_CONTEXT_PROFILE_MASK, SDL_GL_CONTEXT_PROFILE_CORE);

    window = SDL_CreateWindow("PlayOS SDL3 Template", 1920, 1080,
                              SDL_WINDOW_OPENGL | SDL_WINDOW_FULLSCREEN);
    if (window == NULL) {
        PLAYOS_LOG_E("boot", "SDL_CreateWindow failed: %s", SDL_GetError());
        SDL_Quit();
        return 1;
    }
    renderer = SDL_CreateRenderer(window, "opengl");
    if (renderer == NULL) {
        PLAYOS_LOG_E("boot", "SDL_CreateRenderer(opengl) failed: %s", SDL_GetError());
        SDL_DestroyWindow(window);
        SDL_Quit();
        return 1;
    }
    SDL_SetRenderVSync(renderer, 1);
    {
        int ww = 0, wh = 0;
        SDL_GetWindowSize(window, &ww, &wh);
        PLAYOS_LOG_I("boot", "SDL3 window %dx%d opengl renderer (%s)",
                     ww, wh, SDL_GetRevision());
    }

    while (g.running && !g_stop_requested) {
        SDL_Event ev;
        while (SDL_PollEvent(&ev)) {
            if (ev.type == SDL_EVENT_QUIT) {
                g.running = 0;
                break;
            }
        }
        handle_lifecycle();
        if (!g.running || g_stop_requested)
            break;
        if (g.backgrounded) {
            SDL_Delay(50);
            continue;
        }

        g.controller_connected = playos_input_controller_connected();
        if (g.controller_connected)
            (void)playos_input_get_controller_state(&g.controller);
        if (g.controller_connected &&
            playos_input_button_down(&g.controller, PLAYOS_BUTTON_EAST)) {
            g.running = 0;
            break;
        }
        if (g.controller_connected &&
            playos_input_button_down(&g.controller, PLAYOS_BUTTON_SOUTH)) {
            g.accent = (g.accent > 0x70) ? 0x30 : 0xa0;
        }

        SDL_SetRenderDrawColor(renderer, 12, 20, 38, 255);
        SDL_RenderClear(renderer);
        g.frames++;
        SDL_RenderPresent(renderer);
    }

    SDL_DestroyRenderer(renderer);
    SDL_DestroyWindow(window);
    SDL_Quit();
    PLAYOS_LOG_I("exit", "sdl3-game template exiting after %ld frames", g.frames);
    return 0;
}
