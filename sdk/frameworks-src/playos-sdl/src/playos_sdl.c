/**
 * playos_sdl.c — PlayOS glue for SDL3 games (Sprint 106).
 *
 * libplayos controller state -> SDL virtual gamepad, lifecycle/SIGTERM,
 * PlayOS hints and per-profile XDG paths. See include/playos_sdl/playos_sdl.h.
 *
 * SPDX-License-Identifier: MIT
 */
#define _POSIX_C_SOURCE 200809L

#include "playos_sdl/playos_sdl.h"
#include "playos_sdl_logic.h"

#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#define PLAYOS_SDL_BUTTON_COUNT 14
#define PLAYOS_SDL_AXIS_COUNT   6
#define PLAYOS_SDL_APP_ID_MAX   128
#define PLAYOS_SDL_EVENT_QUEUE  16
#define PLAYOS_SDL_PATH_MAX     512

/* Verify the pure logic's lifecycle ordinals match PlayOSLifecycleEvent. */
typedef char playos_sdl_lifecycle_order_check[
    ((int)PLAYOS_LIFECYCLE_FOREGROUND == (int)PLAYOS_SDL_EV_FOREGROUND &&
     (int)PLAYOS_LIFECYCLE_BACKGROUND == (int)PLAYOS_SDL_EV_BACKGROUND &&
     (int)PLAYOS_LIFECYCLE_SUSPEND == (int)PLAYOS_SDL_EV_SUSPEND &&
     (int)PLAYOS_LIFECYCLE_RESUME == (int)PLAYOS_SDL_EV_RESUME &&
     (int)PLAYOS_LIFECYCLE_TERMINATE == (int)PLAYOS_SDL_EV_TERMINATE) ? 1 : -1];

typedef struct {
    int          preinited;
    int          inited;
    char         app_id[PLAYOS_SDL_APP_ID_MAX];

    SDL_JoystickID joy_id;
    SDL_Joystick  *joy;
    int           button_index[PLAYOS_SDL_BUTTON_COUNT];
    int           axis_index[PLAYOS_SDL_AXIS_COUNT];

    playos_sdl_lifecycle_state lifecycle;
    volatile sig_atomic_t     signal_seen;
    int                       signal_handled;

    PlayOSLifecycleEvent queue[PLAYOS_SDL_EVENT_QUEUE];
    int                 qhead;
    int                 qtail;
    int                 qcount;

    playos_sdl_lifecycle_cb lifecycle_cb;
    void                   *lifecycle_userdata;
} playos_sdl_state;

static playos_sdl_state g;

/* PlayOS buttons -> SDL gamepad targets (GUIDE/SYSTEM/QUICK_MENU omitted). */
static const struct {
    uint32_t playos_bit;
    unsigned sdl_button;
} k_buttons[PLAYOS_SDL_BUTTON_COUNT] = {
    { PLAYOS_BUTTON_SOUTH,       SDL_GAMEPAD_BUTTON_SOUTH },
    { PLAYOS_BUTTON_EAST,        SDL_GAMEPAD_BUTTON_EAST },
    { PLAYOS_BUTTON_WEST,        SDL_GAMEPAD_BUTTON_WEST },
    { PLAYOS_BUTTON_NORTH,       SDL_GAMEPAD_BUTTON_NORTH },
    { PLAYOS_BUTTON_SELECT,      SDL_GAMEPAD_BUTTON_BACK },
    { PLAYOS_BUTTON_START,       SDL_GAMEPAD_BUTTON_START },
    { PLAYOS_BUTTON_L3,          SDL_GAMEPAD_BUTTON_LEFT_STICK },
    { PLAYOS_BUTTON_R3,          SDL_GAMEPAD_BUTTON_RIGHT_STICK },
    { PLAYOS_BUTTON_L1,          SDL_GAMEPAD_BUTTON_LEFT_SHOULDER },
    { PLAYOS_BUTTON_R1,          SDL_GAMEPAD_BUTTON_RIGHT_SHOULDER },
    { PLAYOS_BUTTON_DPAD_UP,     SDL_GAMEPAD_BUTTON_DPAD_UP },
    { PLAYOS_BUTTON_DPAD_DOWN,   SDL_GAMEPAD_BUTTON_DPAD_DOWN },
    { PLAYOS_BUTTON_DPAD_LEFT,   SDL_GAMEPAD_BUTTON_DPAD_LEFT },
    { PLAYOS_BUTTON_DPAD_RIGHT,  SDL_GAMEPAD_BUTTON_DPAD_RIGHT },
};

/* SDL's fixed virtual-gamepad mapping order (SDL_virtualjoystick.c). */
static const unsigned k_virtual_button_order[] = {
    SDL_GAMEPAD_BUTTON_SOUTH,
    SDL_GAMEPAD_BUTTON_EAST,
    SDL_GAMEPAD_BUTTON_WEST,
    SDL_GAMEPAD_BUTTON_NORTH,
    SDL_GAMEPAD_BUTTON_BACK,
    SDL_GAMEPAD_BUTTON_GUIDE,
    SDL_GAMEPAD_BUTTON_START,
    SDL_GAMEPAD_BUTTON_LEFT_STICK,
    SDL_GAMEPAD_BUTTON_RIGHT_STICK,
    SDL_GAMEPAD_BUTTON_LEFT_SHOULDER,
    SDL_GAMEPAD_BUTTON_RIGHT_SHOULDER,
    SDL_GAMEPAD_BUTTON_DPAD_UP,
    SDL_GAMEPAD_BUTTON_DPAD_DOWN,
    SDL_GAMEPAD_BUTTON_DPAD_LEFT,
    SDL_GAMEPAD_BUTTON_DPAD_RIGHT,
    SDL_GAMEPAD_BUTTON_MISC1,
    SDL_GAMEPAD_BUTTON_RIGHT_PADDLE1,
    SDL_GAMEPAD_BUTTON_LEFT_PADDLE1,
    SDL_GAMEPAD_BUTTON_RIGHT_PADDLE2,
    SDL_GAMEPAD_BUTTON_LEFT_PADDLE2,
    SDL_GAMEPAD_BUTTON_TOUCHPAD,
    SDL_GAMEPAD_BUTTON_MISC2,
    SDL_GAMEPAD_BUTTON_MISC3,
    SDL_GAMEPAD_BUTTON_MISC4,
    SDL_GAMEPAD_BUTTON_MISC5,
    SDL_GAMEPAD_BUTTON_MISC6,
};

static const struct {
    int      playos_axis;
    unsigned sdl_axis;
} k_axes[PLAYOS_SDL_AXIS_COUNT] = {
    { PLAYOS_AXIS_LEFT_X,         SDL_GAMEPAD_AXIS_LEFTX },
    { PLAYOS_AXIS_LEFT_Y,         SDL_GAMEPAD_AXIS_LEFTY },
    { PLAYOS_AXIS_RIGHT_X,        SDL_GAMEPAD_AXIS_RIGHTX },
    { PLAYOS_AXIS_RIGHT_Y,        SDL_GAMEPAD_AXIS_RIGHTY },
    { PLAYOS_AXIS_LEFT_TRIGGER,   SDL_GAMEPAD_AXIS_LEFT_TRIGGER },
    { PLAYOS_AXIS_RIGHT_TRIGGER,  SDL_GAMEPAD_AXIS_RIGHT_TRIGGER },
};

static const unsigned k_virtual_axis_order[] = {
    SDL_GAMEPAD_AXIS_LEFTX,
    SDL_GAMEPAD_AXIS_LEFTY,
    SDL_GAMEPAD_AXIS_RIGHTX,
    SDL_GAMEPAD_AXIS_RIGHTY,
    SDL_GAMEPAD_AXIS_LEFT_TRIGGER,
    SDL_GAMEPAD_AXIS_RIGHT_TRIGGER,
};

static void on_signal(int sig)
{
    (void)sig;
    g.signal_seen = 1;
}

static void enqueue_event(PlayOSLifecycleEvent ev)
{
    if (g.qcount == PLAYOS_SDL_EVENT_QUEUE) {
        g.qhead = (g.qhead + 1) % PLAYOS_SDL_EVENT_QUEUE;
        --g.qcount;
    }
    g.queue[g.qtail] = ev;
    g.qtail = (g.qtail + 1) % PLAYOS_SDL_EVENT_QUEUE;
    ++g.qcount;
}

static void deliver_event(PlayOSLifecycleEvent ev)
{
    playos_sdl_lifecycle_apply(&g.lifecycle, (int)ev);
    enqueue_event(ev);
    if (g.lifecycle_cb)
        g.lifecycle_cb(ev, g.lifecycle_userdata);
    if (ev == PLAYOS_LIFECYCLE_TERMINATE) {
        SDL_Event quit;
        memset(&quit, 0, sizeof(quit));
        quit.type = SDL_EVENT_QUIT;
        (void)SDL_PushEvent(&quit);
    }
}

static int is_trigger_axis(int playos_axis)
{
    return playos_axis == PLAYOS_AXIS_LEFT_TRIGGER ||
           playos_axis == PLAYOS_AXIS_RIGHT_TRIGGER;
}

static int push_input(void)
{
    PlayOSControllerState state;
    int connected = 0;
    int i;
    static uint32_t last_buttons = 0xffffffffu;
    static float last_axes[PLAYOS_SDL_AXIS_COUNT];
    static int have_last;
    int changed = 0;

    memset(&state, 0, sizeof(state));
    if (playos_input_controller_connected()) {
        if (playos_input_get_controller_state(&state) == 0) {
            connected = 1;
        } else {
            memset(&state, 0, sizeof(state));
        }
    }

    if (!have_last || state.buttons != last_buttons)
        changed = 1;
    for (i = 0; i < PLAYOS_SDL_AXIS_COUNT; ++i) {
        if (!have_last || state.axes[k_axes[i].playos_axis] != last_axes[i])
            changed = 1;
        last_axes[i] = state.axes[k_axes[i].playos_axis];
    }
    if (changed) {
        last_buttons = state.buttons;
        have_last = 1;
        PLAYOS_LOG_D("sdl", "input connected=%d buttons=0x%x "
                     "lx=%.2f ly=%.2f rx=%.2f ry=%.2f lt=%.2f rt=%.2f",
                     connected, state.buttons,
                     state.axes[PLAYOS_AXIS_LEFT_X],
                     state.axes[PLAYOS_AXIS_LEFT_Y],
                     state.axes[PLAYOS_AXIS_RIGHT_X],
                     state.axes[PLAYOS_AXIS_RIGHT_Y],
                     state.axes[PLAYOS_AXIS_LEFT_TRIGGER],
                     state.axes[PLAYOS_AXIS_RIGHT_TRIGGER]);
    }

    for (i = 0; i < PLAYOS_SDL_BUTTON_COUNT; ++i) {
        bool down = connected &&
                    (state.buttons & k_buttons[i].playos_bit) != 0u;
        if (!SDL_SetJoystickVirtualButton(g.joy, g.button_index[i], down)) {
            PLAYOS_LOG_W("sdl", "virtual button %d failed: %s",
                         g.button_index[i], SDL_GetError());
            return -1;
        }
    }
    for (i = 0; i < PLAYOS_SDL_AXIS_COUNT; ++i) {
        float v = connected ? state.axes[k_axes[i].playos_axis] : 0.0f;
        Sint16 s16 = playos_sdl_axis_to_s16(
            v, is_trigger_axis(k_axes[i].playos_axis));
        if (!SDL_SetJoystickVirtualAxis(g.joy, g.axis_index[i], s16)) {
            PLAYOS_LOG_W("sdl", "virtual axis %d failed: %s",
                         g.axis_index[i], SDL_GetError());
            return -1;
        }
    }
    SDL_UpdateJoysticks();
    return 0;
}

int playos_sdl_preinit(const char *app_id)
{
    const char *id = app_id;
    const char *save;
    const char *cache;
    const char *home;
    char data[PLAYOS_SDL_PATH_MAX];
    char config[PLAYOS_SDL_PATH_MAX];
    char cache_home[PLAYOS_SDL_PATH_MAX];
    char home_dir[PLAYOS_SDL_PATH_MAX];
    int have_paths = 0;

    if (!id || !*id)
        id = getenv("PLAYOS_GAME_ID");
    if (!id || !*id)
        id = "playos.sdl3.game";
    if (snprintf(g.app_id, sizeof(g.app_id), "%s", id) >= (int)sizeof(g.app_id)) {
        PLAYOS_LOG_E("sdl", "app id too long");
        return -1;
    }

    save = playos_storage_get_saves_path();
    if (!save || !*save)
        save = getenv("PLAYOS_SAVE_PATH");
    cache = playos_storage_get_cache_path();
    if (!cache || !*cache)
        cache = getenv("PLAYOS_CACHE_PATH");

    if (playos_sdl_plan_paths(save, cache,
                              data, sizeof(data), config, sizeof(config),
                              cache_home, sizeof(cache_home),
                              home_dir, sizeof(home_dir)) == 0) {
        have_paths = 1;
        (void)setenv("XDG_DATA_HOME", data, 1);
        (void)setenv("XDG_CONFIG_HOME", config, 1);
        (void)setenv("XDG_CACHE_HOME", cache_home, 1);
        home = getenv("HOME");
        if (!home || !*home)
            (void)setenv("HOME", home_dir, 1);
        /* libxkbcommon looks for $XDG_CONFIG_HOME/xkb; the PlayOS images do
         * not ship /usr/share/X11/xkb, so an existing per-profile directory
         * lets SDL's Wayland XKB context initialize (save/ is RW allowed). */
        {
            char xkb_dir[PLAYOS_SDL_PATH_MAX + 8];
            if (snprintf(xkb_dir, sizeof(xkb_dir), "%s/xkb", config)
                    < (int)sizeof(xkb_dir)) {
                if (mkdir(xkb_dir, 0700) != 0 && errno != EEXIST)
                    PLAYOS_LOG_W("sdl", "mkdir %s failed: %s", xkb_dir,
                                 strerror(errno));
            }
        }
    } else {
        PLAYOS_LOG_W("sdl", "no per-profile save/cache paths; XDG/HOME unchanged");
    }

    /* Hints must be set before SDL_Init. */
    (void)SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "wayland");
    (void)SDL_SetHint(SDL_HINT_AUDIO_DRIVER, "alsa");
    (void)SDL_SetHint(SDL_HINT_APP_ID, g.app_id);
    (void)SDL_SetHint(SDL_HINT_VIDEO_WAYLAND_ALLOW_LIBDECOR, "0");
    (void)SDL_SetHint(SDL_HINT_JOYSTICK_LINUX_CLASSIC, "1");
    (void)SDL_SetHint(SDL_HINT_JOYSTICK_HIDAPI, "0");
    (void)SDL_SetHint(SDL_HINT_HIDAPI_UDEV, "0");
    /* PlayOS does not give games Wayland keyboard focus (input comes through
     * libplayos); without this SDL ignores joystick events when unfocused. */
    (void)SDL_SetHint(SDL_HINT_JOYSTICK_ALLOW_BACKGROUND_EVENTS, "1");

    playos_sdl_lifecycle_init(&g.lifecycle);
    g.qhead = g.qtail = g.qcount = 0;
    g.signal_seen = 0;
    g.signal_handled = 0;
    g.preinited = 1;

    PLAYOS_LOG_I("sdl", "preinit app_id=%s xdg_data=%s",
                 g.app_id, have_paths ? data : "(unchanged)");
    return 0;
}

int playos_sdl_init(void)
{
    SDL_VirtualJoystickDesc desc;
    SDL_JoystickID id;
    SDL_Joystick *joy;
    uint32_t button_mask = 0;
    uint32_t axis_mask = 0;
    size_t i;

    if (!g.preinited) {
        PLAYOS_LOG_E("sdl", "playos_sdl_preinit() must run before SDL_Init()");
        return -1;
    }
    if (g.inited)
        return 0;
    if ((SDL_WasInit(SDL_INIT_JOYSTICK | SDL_INIT_GAMEPAD) &
         (SDL_INIT_JOYSTICK | SDL_INIT_GAMEPAD)) == 0) {
        PLAYOS_LOG_E("sdl", "SDL joystick/gamepad subsystem not initialized; "
                           "call SDL_Init(SDL_INIT_VIDEO | SDL_INIT_JOYSTICK)");
        return -1;
    }

    for (i = 0; i < PLAYOS_SDL_BUTTON_COUNT; ++i)
        button_mask |= 1u << k_buttons[i].sdl_button;
    for (i = 0; i < PLAYOS_SDL_AXIS_COUNT; ++i)
        axis_mask |= 1u << k_axes[i].sdl_axis;

    for (i = 0; i < PLAYOS_SDL_BUTTON_COUNT; ++i) {
        int idx = playos_sdl_sequential_index(
            k_virtual_button_order,
            sizeof(k_virtual_button_order) / sizeof(k_virtual_button_order[0]),
            button_mask, k_buttons[i].sdl_button);
        if (idx < 0) {
            PLAYOS_LOG_E("sdl", "no virtual button index for target %u",
                         k_buttons[i].sdl_button);
            return -1;
        }
        g.button_index[i] = idx;
    }
    for (i = 0; i < PLAYOS_SDL_AXIS_COUNT; ++i) {
        int idx = playos_sdl_sequential_index(
            k_virtual_axis_order,
            sizeof(k_virtual_axis_order) / sizeof(k_virtual_axis_order[0]),
            axis_mask, k_axes[i].sdl_axis);
        if (idx < 0) {
            PLAYOS_LOG_E("sdl", "no virtual axis index for target %u",
                         k_axes[i].sdl_axis);
            return -1;
        }
        g.axis_index[i] = idx;
    }

    SDL_INIT_INTERFACE(&desc);
    desc.type = SDL_JOYSTICK_TYPE_GAMEPAD;
    desc.vendor_id = 0;
    desc.product_id = 0;
    desc.naxes = PLAYOS_SDL_AXIS_COUNT;
    desc.nbuttons = PLAYOS_SDL_BUTTON_COUNT;
    desc.button_mask = button_mask;
    desc.axis_mask = axis_mask;
    desc.name = "PlayOS Virtual Gamepad";

    id = SDL_AttachVirtualJoystick(&desc);
    if (id == 0) {
        PLAYOS_LOG_E("sdl", "SDL_AttachVirtualJoystick failed: %s",
                     SDL_GetError());
        return -1;
    }
    joy = SDL_OpenJoystick(id);
    if (joy == NULL) {
        PLAYOS_LOG_E("sdl", "SDL_OpenJoystick failed: %s", SDL_GetError());
        (void)SDL_DetachVirtualJoystick(id);
        return -1;
    }

    g.joy = joy;
    g.joy_id = id;
    g.inited = 1;

    (void)signal(SIGTERM, on_signal);
    (void)signal(SIGINT, on_signal);

    if (push_input() != 0)
        PLAYOS_LOG_W("sdl", "initial virtual gamepad push failed: %s",
                     SDL_GetError());

    {
        int count = 0;
        SDL_JoystickID *ids = SDL_GetJoysticks(&count);
        PLAYOS_LOG_I("sdl", "virtual gamepad attached id=%u buttons=%d axes=%d "
                     "SDL joysticks=%d", (unsigned)id,
                     PLAYOS_SDL_BUTTON_COUNT, PLAYOS_SDL_AXIS_COUNT, count);
        SDL_free(ids);
    }
    return 0;
}

int playos_sdl_update(void)
{
    PlayOSLifecycleEvent ev;
    int r;

    if (!g.inited)
        return -1;

    while ((r = playos_lifecycle_poll(&ev)) == 1)
        deliver_event(ev);
    /* r < 0 means no lifecycle fd (foreground-only) or a read error. */

    if (g.signal_seen && !g.signal_handled) {
        g.signal_handled = 1;
        deliver_event(PLAYOS_LIFECYCLE_TERMINATE);
    }

    return push_input();
}

int playos_sdl_lifecycle_poll(PlayOSLifecycleEvent *event)
{
    if (!event || g.qcount == 0)
        return 0;
    *event = g.queue[g.qhead];
    g.qhead = (g.qhead + 1) % PLAYOS_SDL_EVENT_QUEUE;
    --g.qcount;
    return 1;
}

int playos_sdl_terminate_requested(void)
{
    return g.lifecycle.quit || g.signal_seen;
}

int playos_sdl_is_backgrounded(void)
{
    return g.lifecycle.backgrounded;
}

void playos_sdl_set_lifecycle_callback(playos_sdl_lifecycle_cb cb,
                                       void *userdata)
{
    g.lifecycle_cb = cb;
    g.lifecycle_userdata = userdata;
}

const char *playos_sdl_app_id(void)
{
    return g.app_id;
}

void playos_sdl_shutdown(void)
{
    if (g.joy) {
        SDL_CloseJoystick(g.joy);
        g.joy = NULL;
    }
    if (g.joy_id != 0) {
        (void)SDL_DetachVirtualJoystick(g.joy_id);
        g.joy_id = 0;
    }
    g.inited = 0;
}
