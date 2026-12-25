/**
 * playos_sdl_logic.h — SDL-free pure helpers for the PlayOS SDL3 bridge.
 *
 * Kept free of SDL3/libplayos headers so host unit tests can compile and
 * link them with a plain host compiler (Sprint 106, Decision 9).
 * SPDX-License-Identifier: MIT
 */
#ifndef PLAYOS_SDL_LOGIC_H
#define PLAYOS_SDL_LOGIC_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Mirror PlayOSLifecycleEvent ordinals for the pure state machine. */
enum {
    PLAYOS_SDL_EV_FOREGROUND = 0,
    PLAYOS_SDL_EV_BACKGROUND = 1,
    PLAYOS_SDL_EV_SUSPEND    = 2,
    PLAYOS_SDL_EV_RESUME     = 3,
    PLAYOS_SDL_EV_TERMINATE  = 4
};

typedef struct {
    int backgrounded;
    int quit;
} playos_sdl_lifecycle_state;

/*
 * Convert a PlayOS axis value to a raw SDL joystick axis value:
 *   sticks:   -1..1 -> -32768..32767
 *   triggers:  0..1 -> -32768..32767 (rest SDL_JOYSTICK_AXIS_MIN; SDL's
 *              virtual gamepad mapping rescales to gamepad 0..32767)
 */
int16_t playos_sdl_axis_to_s16(float value, int is_trigger);

/*
 * Sequential index SDL's virtual gamepad mapping assigns to a target bit:
 * walk the fixed SDL order, count set bits in mask, return index of target
 * (or -1 if the target bit is not set).
 */
int playos_sdl_sequential_index(const unsigned *order, size_t order_len,
                                uint32_t mask, unsigned target);

void playos_sdl_lifecycle_init(playos_sdl_lifecycle_state *st);
void playos_sdl_lifecycle_apply(playos_sdl_lifecycle_state *st, int event);

/*
 * Plan per-profile XDG/HOME paths from save/cache dirs:
 *   XDG_DATA_HOME/XDG_CONFIG_HOME/HOME = save (or cache if save is empty)
 *   XDG_CACHE_HOME = cache (or save if cache is empty)
 * Returns 0 on success, -1 if both are empty or a buffer is too small.
 */
int playos_sdl_plan_paths(const char *save, const char *cache,
                          char *data, size_t data_sz,
                          char *config, size_t config_sz,
                          char *cache_out, size_t cache_sz,
                          char *home, size_t home_sz);

#ifdef __cplusplus
}
#endif

#endif /* PLAYOS_SDL_LOGIC_H */
