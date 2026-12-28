/*
 * cpp-game — C++17 + Raylib starter template for PlayOS (Sprint 129).
 *
 * Uses the public libplayos C ABI (headers are C++-safe via extern "C") and
 * the SDK raylib 6.0 framework. SPDX-License-Identifier: MIT
 */
#include <raylib.h>
#include <playos/playos.h>

#include <array>
#include <signal.h>
#include <string>

namespace {

struct TemplateState {
    bool running = true;
    bool backgrounded = false;
    bool controller_connected = false;
    float accent = 0.45f;
    long frames = 0;
    PlayOSControllerState controller{};
};

TemplateState g;
volatile sig_atomic_t g_stop_requested = 0;

void on_stop_signal(int sig)
{
    (void)sig;
    g_stop_requested = 1;
}

const char *lifecycle_name(PlayOSLifecycleEvent ev)
{
    switch (ev) {
    case PLAYOS_LIFECYCLE_FOREGROUND: return "FOREGROUND";
    case PLAYOS_LIFECYCLE_BACKGROUND: return "BACKGROUND";
    case PLAYOS_LIFECYCLE_SUSPEND: return "SUSPEND";
    case PLAYOS_LIFECYCLE_RESUME: return "RESUME";
    case PLAYOS_LIFECYCLE_TERMINATE: return "TERMINATE";
    }
    return "UNKNOWN";
}

void handle_lifecycle()
{
    PlayOSLifecycleEvent ev;
    while (playos_lifecycle_poll(&ev) == 1) {
        PLAYOS_LOG_I("lifecycle", "event: %s", lifecycle_name(ev));
        switch (ev) {
        case PLAYOS_LIFECYCLE_FOREGROUND:
        case PLAYOS_LIFECYCLE_RESUME:
            g.backgrounded = false;
            break;
        case PLAYOS_LIFECYCLE_BACKGROUND:
        case PLAYOS_LIFECYCLE_SUSPEND:
            g.backgrounded = true;
            break;
        case PLAYOS_LIFECYCLE_TERMINATE:
            g.running = false;
            break;
        }
    }
}

} // namespace

int main()
{
    signal(SIGTERM, on_stop_signal);
    signal(SIGINT, on_stop_signal);
    PLAYOS_LOG_I("boot", "cpp-game template starting (raylib %s)", RAYLIB_VERSION);

    InitWindow(1920, 1080, "PlayOS C++ Raylib Template");
    if (!IsWindowReady()) {
        PLAYOS_LOG_E("boot", "InitWindow failed");
        return 1;
    }
    SetTargetFPS(60);

    const std::string title = std::string("PlayOS C++17 / Raylib ") + RAYLIB_VERSION;
    const std::array<const char *, 2> hints = {"A accent", "B exit"};

    while (g.running && !g_stop_requested && !WindowShouldClose()) {
        handle_lifecycle();
        if (!g.running || g_stop_requested)
            break;
        if (g.backgrounded) {
            WaitTime(0.05f);
            continue;
        }

        g.controller_connected = playos_input_controller_connected() != 0;
        if (g.controller_connected)
            (void)playos_input_get_controller_state(&g.controller);
        if (g.controller_connected &&
            playos_input_button_down(&g.controller, PLAYOS_BUTTON_EAST))
            break;
        if (g.controller_connected &&
            playos_input_button_down(&g.controller, PLAYOS_BUTTON_SOUTH))
            g.accent = g.accent > 0.5f ? 0.2f : 0.85f;

        const float t = static_cast<float>(GetTime());
        const int w = GetScreenWidth();
        const int h = GetScreenHeight();
        BeginDrawing();
        ClearBackground(Color{12, 20, 38, 255});
        for (int i = 0; i < 6; ++i) {
            const float phase = t * 0.8f + static_cast<float>(i) * 0.6f;
            const float size = static_cast<float>(h) * 0.10f + static_cast<float>(i) * 8.0f;
            const Rectangle r{w * 0.5f, h * 0.45f, size, size};
            const Vector2 origin{size * 0.5f, size * 0.5f};
            const Color c{static_cast<unsigned char>(230 - i * 24),
                          static_cast<unsigned char>(110 + g.accent * i * 24),
                          static_cast<unsigned char>(80 + i * 20), 220};
            DrawRectanglePro(r, origin, phase * 57.2958f, c);
        }
        DrawText(title.c_str(), 40, 40, 32, RAYWHITE);
        DrawText(TextFormat("fps=%d", GetFPS()), 40, 86, 20, LIGHTGRAY);
        DrawText(hints[0], 40, h - 48, 20, GRAY);
        DrawText(hints[1], 40, h - 24, 20, GRAY);
        EndDrawing();
        ++g.frames;
    }

    CloseWindow();
    PLAYOS_LOG_I("exit", "cpp-game template exiting after %ld frames", g.frames);
    return 0;
}
