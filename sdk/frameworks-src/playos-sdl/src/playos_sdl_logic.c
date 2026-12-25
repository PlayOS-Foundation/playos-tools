/**
 * playos_sdl_logic.c — SDL-free pure helpers for the PlayOS SDL3 bridge.
 * SPDX-License-Identifier: MIT
 */
#include "playos_sdl_logic.h"

#include <string.h>

static float clamp_unit(float v)
{
    if (!(v == v)) /* NaN */
        return 0.0f;
    if (v < 0.0f)
        return 0.0f;
    if (v > 1.0f)
        return 1.0f;
    return v;
}

int16_t playos_sdl_axis_to_s16(float value, int is_trigger)
{
    float norm;

    if (!(value == value)) /* NaN -> rest */
        value = is_trigger ? 0.0f : -1.0f;
    if (is_trigger) {
        norm = clamp_unit(value);
    } else {
        if (value < -1.0f)
            value = -1.0f;
        if (value > 1.0f)
            value = 1.0f;
        norm = (value + 1.0f) * 0.5f;
    }

    {
        int32_t scaled = (int32_t)(norm * 65535.0f + 0.5f);
        if (scaled < 0)
            scaled = 0;
        if (scaled > 65535)
            scaled = 65535;
        return (int16_t)(scaled - 32768);
    }
}

int playos_sdl_sequential_index(const unsigned *order, size_t order_len,
                                uint32_t mask, unsigned target)
{
    size_t i;
    int index = 0;

    for (i = 0; i < order_len; ++i) {
        unsigned bit = order[i];
        if (bit >= 32)
            continue;
        if (mask & (1u << bit)) {
            if (bit == target)
                return index;
            ++index;
        }
    }
    return -1;
}

void playos_sdl_lifecycle_init(playos_sdl_lifecycle_state *st)
{
    if (!st)
        return;
    st->backgrounded = 0;
    st->quit = 0;
}

void playos_sdl_lifecycle_apply(playos_sdl_lifecycle_state *st, int event)
{
    if (!st)
        return;
    switch (event) {
    case PLAYOS_SDL_EV_FOREGROUND:
    case PLAYOS_SDL_EV_RESUME:
        st->backgrounded = 0;
        break;
    case PLAYOS_SDL_EV_BACKGROUND:
    case PLAYOS_SDL_EV_SUSPEND:
        st->backgrounded = 1;
        break;
    case PLAYOS_SDL_EV_TERMINATE:
        st->quit = 1;
        break;
    default:
        break;
    }
}

static int copy_str(char *dst, size_t cap, const char *src)
{
    size_t len;

    if (!dst || cap == 0 || !src)
        return -1;
    len = strlen(src);
    if (len + 1 > cap)
        return -1;
    memcpy(dst, src, len + 1);
    return 0;
}

int playos_sdl_plan_paths(const char *save, const char *cache,
                          char *data, size_t data_sz,
                          char *config, size_t config_sz,
                          char *cache_out, size_t cache_sz,
                          char *home, size_t home_sz)
{
    const char *save_dir = (save && *save) ? save : NULL;
    const char *cache_dir = (cache && *cache) ? cache : NULL;
    const char *data_dir = save_dir ? save_dir : cache_dir;
    const char *cac_dir = cache_dir ? cache_dir : save_dir;

    if (!data_dir || !cac_dir)
        return -1;
    if (copy_str(data, data_sz, data_dir) != 0)
        return -1;
    if (copy_str(config, config_sz, data_dir) != 0)
        return -1;
    if (copy_str(cache_out, cache_sz, cac_dir) != 0)
        return -1;
    if (copy_str(home, home_sz, data_dir) != 0)
        return -1;
    return 0;
}
