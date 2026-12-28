/*
 * raylib-2d-starter — richer PlayOS SDK 2D starter template.
 *
 * Demonstrates the public libplayos contract end to end:
 *   - lifecycle foreground/background/suspend/resume/terminate
 *   - controller state + buttons/sticks/triggers (safe without a controller)
 *   - per-profile saves/cache with playos_storage_atomic_write
 *   - raylib audio with graceful fallback when no audio device exists
 *   - texture/icon asset loading with a procedural fallback
 *   - fractional layout that works at any window/panel size
 *   - optional header-only playos_perf frame telemetry (PLAYOS_HAVE_PERF)
 *
 * Controls: left stick/D-pad moves the marker; right trigger zooms; A scores
 * near the gold target; X toggles audio; B/TERMINATE/SIGTERM exits cleanly.
 *
 * SPDX-License-Identifier: MIT
 */
#include <raylib.h>
#include <playos/playos.h>
#ifdef PLAYOS_HAVE_PERF
#define PLAYOS_PERF_IMPLEMENTATION
#include <playos_perf.h>
#endif

#include <math.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define TAG          "starter"
#define STATE_FILE   "starter-state.txt"
#define CACHE_FILE   "last-layout.txt"

typedef struct {
    int                   running;
    int                   backgrounded;
    int                   controller_connected;
    int                   audio_ready;
    int                   sound_ready;
    int                   sound_enabled;
    int                   sound_paused;
    int                   texture_ready;
    long                  frames;
    unsigned              runs;
    int                   score;
    int                   best_score;
    float                 pulse;
    float                 zoom;
    float                 player_x;
    float                 player_y;
    char                  saves_path[512];
    char                  cache_path[512];
    char                  profile_id[64];
    char                  last_event[32];
    Texture2D             icon;
    Sound                 beep;
    PlayOSControllerState controller;
} StarterState;

static StarterState g;
static volatile sig_atomic_t g_stop_requested = 0;

static void
on_stop_signal(int sig)
{
    (void)sig;
    g_stop_requested = 1;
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
load_progress(void)
{
    if (g.saves_path[0] == '\0')
        return;

    char path[600];
    snprintf(path, sizeof(path), "%s/%s", g.saves_path, STATE_FILE);
    FILE *f = fopen(path, "r");
    if (!f)
        return;

    unsigned long runs = 0;
    int best = 0;
    if (fscanf(f, "%lu %d", &runs, &best) == 2) {
        g.runs = (unsigned)runs;
        g.best_score = best;
    }
    fclose(f);
}

static void
save_progress(void)
{
    if (g.saves_path[0] == '\0')
        return;

    char path[600];
    char text[64];
    int len = snprintf(text, sizeof(text), "%u %d\n", g.runs, g.best_score);
    snprintf(path, sizeof(path), "%s/%s", g.saves_path, STATE_FILE);
    if (playos_storage_atomic_write(path, text, (size_t)len) != 0)
        PLAYOS_LOG_W(TAG, "could not write %s", path);
}

static void
write_cache(int width, int height)
{
    if (g.cache_path[0] == '\0')
        return;

    char path[600];
    char text[96];
    int len = snprintf(text, sizeof(text), "width=%d\nheight=%d\nzoom=%.2f\n",
                       width, height, (double)g.zoom);
    snprintf(path, sizeof(path), "%s/%s", g.cache_path, CACHE_FILE);
    if (playos_storage_atomic_write(path, text, (size_t)len) != 0)
        PLAYOS_LOG_W(TAG, "could not write %s", path);
}

static void
pause_audio(void)
{
    if (g.sound_ready && g.sound_enabled && !g.sound_paused) {
        PauseSound(g.beep);
        g.sound_paused = 1;
    }
}

static void
resume_audio(void)
{
    if (g.sound_ready && g.sound_enabled && g.sound_paused) {
        ResumeSound(g.beep);
        g.sound_paused = 0;
    }
}

static void
handle_lifecycle(void)
{
    PlayOSLifecycleEvent ev;

    while (playos_lifecycle_poll(&ev) == 1) {
        snprintf(g.last_event, sizeof(g.last_event), "%s", lifecycle_name(ev));
        PLAYOS_LOG_I("lifecycle", "event: %s", lifecycle_name(ev));
        switch (ev) {
        case PLAYOS_LIFECYCLE_FOREGROUND:
        case PLAYOS_LIFECYCLE_RESUME:
            g.backgrounded = 0;
            resume_audio();
            break;
        case PLAYOS_LIFECYCLE_BACKGROUND:
        case PLAYOS_LIFECYCLE_SUSPEND:
            save_progress();
            pause_audio();
            g.backgrounded = 1;
            break;
        case PLAYOS_LIFECYCLE_TERMINATE:
            save_progress();
            g.running = 0;
            break;
        }
    }
}

static void
load_assets(void)
{
    g.icon = LoadTexture("assets/icon.png");
    if (g.icon.id != 0 && IsTextureValid(g.icon)) {
        g.texture_ready = 1;
    } else {
        g.icon.id = 0;
        PLAYOS_LOG_W(TAG, "assets/icon.png unavailable; using procedural fallback");
    }

    InitAudioDevice();
    g.audio_ready = IsAudioDeviceReady();
    g.sound_enabled = 1;
    if (g.audio_ready) {
        g.beep = LoadSound("assets/beep.wav");
        if (IsSoundValid(g.beep)) {
            g.sound_ready = 1;
            SetSoundVolume(g.beep, 0.35f);
        } else {
            PLAYOS_LOG_W(TAG, "assets/beep.wav unavailable; continuing without audio");
        }
    } else {
        PLAYOS_LOG_W(TAG, "audio device unavailable; continuing silently");
    }
}

static void
unload_assets(void)
{
    if (g.sound_ready) {
        StopSound(g.beep);
        UnloadSound(g.beep);
    }
    if (g.audio_ready)
        CloseAudioDevice();
    if (g.texture_ready)
        UnloadTexture(g.icon);
}

static void
update_player(float dt)
{
    float dx = 0.0f;
    float dy = 0.0f;

    g.controller_connected = playos_input_controller_connected();
    if (g.controller_connected) {
        (void)playos_input_get_controller_state(&g.controller);
        dx = g.controller.axes[PLAYOS_AXIS_LEFT_X];
        dy = g.controller.axes[PLAYOS_AXIS_LEFT_Y];
        if (playos_input_button_down(&g.controller, PLAYOS_BUTTON_DPAD_LEFT))
            dx = -1.0f;
        if (playos_input_button_down(&g.controller, PLAYOS_BUTTON_DPAD_RIGHT))
            dx = 1.0f;
        if (playos_input_button_down(&g.controller, PLAYOS_BUTTON_DPAD_UP))
            dy = -1.0f;
        if (playos_input_button_down(&g.controller, PLAYOS_BUTTON_DPAD_DOWN))
            dy = 1.0f;

        float zoom_axis = g.controller.axes[PLAYOS_AXIS_RIGHT_TRIGGER];
        if (zoom_axis > 0.05f)
            g.zoom = 0.85f + 0.55f * zoom_axis;
        else
            g.zoom = 1.0f;

        if (playos_input_button_down(&g.controller, PLAYOS_BUTTON_EAST))
            g.running = 0;
        if (playos_input_button_down(&g.controller, PLAYOS_BUTTON_WEST) &&
            g.pulse <= 0.0f) {
            g.sound_enabled = !g.sound_enabled;
            if (!g.sound_enabled)
                pause_audio();
            else
                resume_audio();
            g.pulse = 0.25f;
        }
    } else {
        g.zoom = 1.0f;
    }

    float len = sqrtf(dx * dx + dy * dy);
    if (len > 1.0f) {
        dx /= len;
        dy /= len;
    }
    g.player_x += dx * dt * 0.55f;
    g.player_y += dy * dt * 0.55f;
    if (g.player_x < 0.0f) g.player_x = 0.0f;
    if (g.player_x > 1.0f) g.player_x = 1.0f;
    if (g.player_y < 0.0f) g.player_y = 0.0f;
    if (g.player_y > 1.0f) g.player_y = 1.0f;

    if (g.controller_connected &&
        playos_input_button_down(&g.controller, PLAYOS_BUTTON_SOUTH)) {
        float t = (float)GetTime();
        float tx = 0.5f + 0.32f * cosf(t * 0.7f);
        float ty = 0.5f + 0.30f * sinf(t * 1.1f);
        float ddx = g.player_x - tx;
        float ddy = g.player_y - ty;
        if (ddx * ddx + ddy * ddy < 0.022f) {
            g.score++;
            if (g.score > g.best_score)
                g.best_score = g.score;
            g.pulse = 1.0f;
            if (g.sound_ready && g.sound_enabled)
                PlaySound(g.beep);
            PLAYOS_LOG_I("score", "score=%d best=%d", g.score, g.best_score);
        }
    }
}

static void
draw_scene(float dt)
{
    int sw = GetScreenWidth();
    int sh = GetScreenHeight();
    float u = (float)sh / 720.0f;
    float margin = 44.0f * u;
    float header_h = 112.0f * u;
    float play_x = margin;
    float play_y = margin + header_h + 18.0f * u;
    float play_w = (float)sw - margin * 2.0f;
    float play_h = (float)sh - play_y - margin;
    if (play_w < 100.0f * u)
        play_w = 100.0f * u;
    if (play_h < 120.0f * u)
        play_h = 120.0f * u;

    float t = (float)GetTime();
    float tx = play_x + (0.5f + 0.32f * cosf(t * 0.7f)) * play_w;
    float ty = play_y + (0.5f + 0.30f * sinf(t * 1.1f)) * play_h;
    float px = play_x + g.player_x * play_w;
    float py = play_y + g.player_y * play_h;
    float sprite = 26.0f * u * g.zoom;
    int title_size = (int)(28.0f * u);
    int body_size = (int)(16.0f * u);
    if (title_size < 14) title_size = 14;
    if (body_size < 10) body_size = 10;

    BeginDrawing();
    ClearBackground((Color){ 10, 20, 38, 255 });

    DrawRectangleRounded((Rectangle){ margin, margin, (float)sw - margin * 2.0f,
                                     header_h }, 0.18f, 8,
                         (Color){ 22, 48, 86, 255 });
    DrawRectangleRoundedLinesEx((Rectangle){ margin, margin,
                                            (float)sw - margin * 2.0f, header_h },
                                0.18f, 8, 1.0f * u, (Color){ 70, 130, 180, 140 });
    DrawText("PlayOS Raylib 2D Starter", (int)(margin + 22.0f * u),
             (int)(margin + 18.0f * u), title_size, RAYWHITE);
    DrawText(TextFormat("score %d   best %d   runs %u   %s",
                        g.score, g.best_score, g.runs,
                        g.controller_connected ? "controller" : "no controller"),
             (int)(margin + 22.0f * u), (int)(margin + 64.0f * u), body_size, SKYBLUE);
    DrawText(TextFormat("zoom %.2f   audio %s   %s   x%d y%d",
                        (double)g.zoom,
                        g.sound_ready && g.sound_enabled ? "on" : "off",
                        g.last_event, sw, sh),
             (int)(margin + 22.0f * u), (int)(margin + 88.0f * u), body_size,
             LIGHTGRAY);

    if (g.texture_ready) {
        float icon_size = 64.0f * u;
        Rectangle src = { 0.0f, 0.0f, (float)g.icon.width, (float)g.icon.height };
        Rectangle dst = { (float)sw - margin - icon_size - 18.0f * u,
                          margin + 16.0f * u, icon_size, icon_size };
        DrawTexturePro(g.icon, src, dst, (Vector2){ 0.0f, 0.0f }, 0.0f, WHITE);
    } else {
        float icon_size = 64.0f * u;
        DrawRectangleRounded((Rectangle){ (float)sw - margin - icon_size - 18.0f * u,
                                          margin + 16.0f * u, icon_size, icon_size },
                             0.22f, 6, (Color){ 20, 130, 160, 255 });
        DrawCircle((int)((float)sw - margin - icon_size * 0.5f - 18.0f * u),
                   (int)(margin + 16.0f * u + icon_size * 0.5f),
                   (int)(14.0f * u), (Color){ 255, 213, 92, 255 });
    }

    DrawRectangleRounded((Rectangle){ play_x, play_y, play_w, play_h }, 0.04f, 8,
                         (Color){ 14, 32, 58, 255 });
    DrawRectangleRoundedLinesEx((Rectangle){ play_x, play_y, play_w, play_h },
                                0.04f, 8, 1.0f * u, (Color){ 62, 110, 160, 140 });
    DrawCircleLinesV((Vector2){ tx, ty }, 22.0f * u, (Color){ 255, 213, 92, 220 });
    DrawCircleV((Vector2){ tx, ty }, 9.0f * u, (Color){ 255, 213, 92, 255 });
    if (g.pulse > 0.0f) {
        g.pulse -= dt * 2.5f;
        if (g.pulse < 0.0f) g.pulse = 0.0f;
        DrawCircleLinesV((Vector2){ px, py }, (22.0f + 18.0f * (1.0f - g.pulse)) * u,
                         (Color){ 120, 235, 255, (unsigned char)(g.pulse * 220.0f) });
    }
    DrawCircleV((Vector2){ px, py }, sprite, (Color){ 80, 230, 255, 255 });
    DrawCircleLinesV((Vector2){ px, py }, sprite + 3.0f * u, (Color){ 210, 245, 255, 180 });

    DrawText("Left stick/D-pad: move   RT: zoom   A: score   X: audio   B: exit",
             (int)margin, (int)((float)sh - margin + 8.0f * u), body_size, GRAY);
    EndDrawing();
}

int main(void)
{
    memset(&g, 0, sizeof(g));
    g.running = 1;
    g.sound_enabled = 1;
    g.zoom = 1.0f;
    g.player_x = 0.5f;
    g.player_y = 0.5f;
    snprintf(g.last_event, sizeof(g.last_event), "START");

    signal(SIGTERM, on_stop_signal);
    signal(SIGINT, on_stop_signal);

    const char *saves = playos_storage_get_saves_path();
    if (saves) {
        snprintf(g.saves_path, sizeof(g.saves_path), "%s", saves);
        load_progress();
        PLAYOS_LOG_I(TAG, "saves at %s (%u previous runs)", g.saves_path, g.runs);
    } else {
        PLAYOS_LOG_W(TAG, "no saves path available");
    }
    const char *cache = playos_storage_get_cache_path();
    if (cache)
        snprintf(g.cache_path, sizeof(g.cache_path), "%s", cache);
    const char *profile = playos_storage_get_profile_id();
    if (profile)
        snprintf(g.profile_id, sizeof(g.profile_id), "%s", profile);
    g.runs++;

    PLAYOS_LOG_I(TAG, "raylib-2d-starter starting (api %u, profile %s)",
                 (unsigned)playos_system_api_version(),
                 g.profile_id[0] ? g.profile_id : "default");
    if (playos_system_api_version() != (uint32_t)PLAYOS_API_VERSION)
        PLAYOS_LOG_W(TAG, "API mismatch: runtime %u headers %u",
                     (unsigned)playos_system_api_version(),
                     (unsigned)PLAYOS_API_VERSION);

    InitWindow(1280, 720, "PlayOS Raylib 2D Starter");
    if (!IsWindowReady()) {
        save_progress();
        PLAYOS_LOG_E(TAG, "InitWindow failed");
        return 1;
    }
    SetTargetFPS(60);
    load_assets();
    write_cache(GetScreenWidth(), GetScreenHeight());

    double last_frame_time = GetTime();
    while (g.running && !g_stop_requested && !WindowShouldClose()) {
        handle_lifecycle();
        if (!g.running || g_stop_requested)
            break;
        if (g.backgrounded) {
            WaitTime(0.05f);
            last_frame_time = GetTime();
            continue;
        }

        float dt = GetFrameTime();
        if (dt > 0.1f) dt = 0.1f;
        update_player(dt);
        draw_scene(dt);
        g.frames++;
#ifdef PLAYOS_HAVE_PERF
        {
            double now = GetTime();
            playos_perf_frame((now - last_frame_time) * 1000.0);
            last_frame_time = now;
        }
#endif
    }

    save_progress();
    write_cache(GetScreenWidth(), GetScreenHeight());
    unload_assets();
    CloseWindow();
    PLAYOS_LOG_I("exit", "raylib-2d-starter exiting after %ld frames (score %d)",
                 g.frames, g.score);
    return 0;
}
