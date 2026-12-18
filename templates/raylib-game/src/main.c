/*
 * raylib-game — minimal PlayOS SDK raylib starter template.
 *
 * Build variants:
 *   PLAYOS_RAYLIB_VARIANT=es3  (default) -> libraylib.so.600, raylib-playos.pc
 *   PLAYOS_RAYLIB_VARIANT=gl43          -> libraylib-gl43.so.600, raylib-playos-gl43.pc
 *
 * SPDX-License-Identifier: MIT
 */
#include <raylib.h>
#include <playos/playos.h>

#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    int                   running;
    int                   backgrounded;
    int                   controller_connected;
    float                 accent;
    long                  frames;
    PlayOSControllerState controller;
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
    memset(&g, 0, sizeof(g));
    g.running = 1;
    g.accent = 0.45f;
    signal(SIGTERM, on_stop_signal);
    signal(SIGINT, on_stop_signal);

    PLAYOS_LOG_I("boot", "raylib-game template %s starting", RAYLIB_VERSION);
    InitWindow(1920, 1080, "PlayOS Raylib Template");
    if (!IsWindowReady()) {
        PLAYOS_LOG_E("boot", "InitWindow failed");
        return 1;
    }
    SetTargetFPS(60);

    while (g.running && !g_stop_requested && !WindowShouldClose()) {
        handle_lifecycle();
        if (!g.running || g_stop_requested)
            break;
        if (g.backgrounded) {
            WaitTime(0.05f);
            continue;
        }

        g.controller_connected = playos_input_controller_connected();
        if (g.controller_connected)
            (void)playos_input_get_controller_state(&g.controller);
        if (g.controller_connected &&
            playos_input_button_down(&g.controller, PLAYOS_BUTTON_EAST))
            break;
        if (g.controller_connected &&
            playos_input_button_down(&g.controller, PLAYOS_BUTTON_SOUTH))
            g.accent = (g.accent > 0.5f) ? 0.2f : 0.85f;

        float t = (float)GetTime();
        int w = GetScreenWidth();
        int h = GetScreenHeight();
        BeginDrawing();
        ClearBackground((Color){ 12, 20, 38, 255 });
        for (int i = 0; i < 8; i++) {
            float phase = t * 0.8f + (float)i * 0.6f;
            float size = (float)h * 0.10f + (float)i * 8.0f;
            Rectangle r = { (float)w * 0.5f, (float)h * 0.45f, size, size };
            Vector2 origin = { size * 0.5f, size * 0.5f };
            Color c = { (unsigned char)(255 - i * 22),
                        (unsigned char)(110 + g.accent * i * 24),
                        (unsigned char)(80 + i * 20), 220 };
            DrawRectanglePro(r, origin, phase * 57.2958f, c);
        }
        DrawText("PlayOS Raylib Template", 40, 40, 32, RAYWHITE);
        DrawText(TextFormat("variant=%s fps=%d", "SDK", GetFPS()), 40, 86, 20, LIGHTGRAY);
        DrawText("A accent   B exit", 40, h - 48, 20, GRAY);
        EndDrawing();
        g.frames++;
    }

    CloseWindow();
    PLAYOS_LOG_I("exit", "raylib-game template exiting after %ld frames", g.frames);
    return 0;
}
