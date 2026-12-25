/*
 * Host pure-logic tests for playos_sdl (Sprint 106).
 * Compiled by sdk/scripts/test-playos-sdl.sh with plain host gcc and no
 * SDL3/libplayos link.
 * SPDX-License-Identifier: MIT
 */
#include "playos_sdl_logic.h"

#include <stdio.h>

static int failures;

#define CHECK(cond)                                                     \
    do {                                                                \
        if (!(cond)) {                                                  \
            fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__,     \
                    #cond);                                             \
            ++failures;                                                 \
        }                                                               \
    } while (0)

static void test_axis_conversion(void)
{
    CHECK(playos_sdl_axis_to_s16(-1.0f, 0) == -32768);
    CHECK(playos_sdl_axis_to_s16(0.0f, 0) == 0);
    CHECK(playos_sdl_axis_to_s16(1.0f, 0) == 32767);
    CHECK(playos_sdl_axis_to_s16(-2.0f, 0) == -32768);
    CHECK(playos_sdl_axis_to_s16(2.0f, 0) == 32767);
    CHECK(playos_sdl_axis_to_s16(0.5f, 0) > 16000);
    CHECK(playos_sdl_axis_to_s16(0.5f, 0) < 17000);

    /* Triggers rest at SDL_JOYSTICK_AXIS_MIN and reach MAX when pressed;
     * the gamepad mapping rescales to 0..32767. */
    CHECK(playos_sdl_axis_to_s16(0.0f, 1) == -32768);
    CHECK(playos_sdl_axis_to_s16(0.5f, 1) == 0);
    CHECK(playos_sdl_axis_to_s16(1.0f, 1) == 32767);
    CHECK(playos_sdl_axis_to_s16(-1.0f, 1) == -32768);
    CHECK(playos_sdl_axis_to_s16(2.0f, 1) == 32767);
}

static void test_sequential_index(void)
{
    static const unsigned order[] = { 0, 1, 2, 3, 4 };
    static const unsigned sdl_order[] = { 0, 1, 2, 3, 4, 5, 6, 7 };
    uint32_t mask = (1u << 0) | (1u << 2) | (1u << 4);
    uint32_t skip_guide = (1u << 0) | (1u << 1) | (1u << 4) | (1u << 6);

    CHECK(playos_sdl_sequential_index(order, 5, mask, 0) == 0);
    CHECK(playos_sdl_sequential_index(order, 5, mask, 2) == 1);
    CHECK(playos_sdl_sequential_index(order, 5, mask, 4) == 2);
    CHECK(playos_sdl_sequential_index(order, 5, mask, 1) == -1);
    CHECK(playos_sdl_sequential_index(order, 5, mask, 3) == -1);

    /* SOUTH=0, EAST=1, BACK=4, START=6 with GUIDE=5 omitted. */
    CHECK(playos_sdl_sequential_index(sdl_order, 8, skip_guide, 0) == 0);
    CHECK(playos_sdl_sequential_index(sdl_order, 8, skip_guide, 1) == 1);
    CHECK(playos_sdl_sequential_index(sdl_order, 8, skip_guide, 4) == 2);
    CHECK(playos_sdl_sequential_index(sdl_order, 8, skip_guide, 6) == 3);
    CHECK(playos_sdl_sequential_index(sdl_order, 8, skip_guide, 5) == -1);
}

static void test_lifecycle(void)
{
    playos_sdl_lifecycle_state st;

    playos_sdl_lifecycle_init(&st);
    CHECK(st.backgrounded == 0);
    CHECK(st.quit == 0);

    playos_sdl_lifecycle_apply(&st, PLAYOS_SDL_EV_BACKGROUND);
    CHECK(st.backgrounded == 1);
    CHECK(st.quit == 0);
    playos_sdl_lifecycle_apply(&st, PLAYOS_SDL_EV_RESUME);
    CHECK(st.backgrounded == 0);
    playos_sdl_lifecycle_apply(&st, PLAYOS_SDL_EV_SUSPEND);
    CHECK(st.backgrounded == 1);
    playos_sdl_lifecycle_apply(&st, PLAYOS_SDL_EV_FOREGROUND);
    CHECK(st.backgrounded == 0);
    playos_sdl_lifecycle_apply(&st, 99);
    CHECK(st.backgrounded == 0);
    CHECK(st.quit == 0);
    playos_sdl_lifecycle_apply(&st, PLAYOS_SDL_EV_TERMINATE);
    CHECK(st.quit == 1);

    playos_sdl_lifecycle_init(&st);
    CHECK(st.backgrounded == 0);
    CHECK(st.quit == 0);
}

static void test_plan_paths(void)
{
    char data[64], config[64], cache[64], home[64];
    char small[2];

    CHECK(playos_sdl_plan_paths("/s", "/c", data, sizeof(data),
                                config, sizeof(config), cache, sizeof(cache),
                                home, sizeof(home)) == 0);
    CHECK(data[0] == '/' && data[1] == 's' && data[2] == '\0');
    CHECK(config[0] == '/' && config[1] == 's' && config[2] == '\0');
    CHECK(cache[0] == '/' && cache[1] == 'c' && cache[2] == '\0');
    CHECK(home[0] == '/' && home[1] == 's' && home[2] == '\0');

    CHECK(playos_sdl_plan_paths(NULL, "/c", data, sizeof(data),
                                config, sizeof(config), cache, sizeof(cache),
                                home, sizeof(home)) == 0);
    CHECK(data[0] == '/' && data[1] == 'c' && data[2] == '\0');
    CHECK(cache[0] == '/' && cache[1] == 'c' && cache[2] == '\0');

    CHECK(playos_sdl_plan_paths("/s", NULL, data, sizeof(data),
                                config, sizeof(config), cache, sizeof(cache),
                                home, sizeof(home)) == 0);
    CHECK(cache[0] == '/' && cache[1] == 's' && cache[2] == '\0');

    CHECK(playos_sdl_plan_paths(NULL, NULL, data, sizeof(data),
                                config, sizeof(config), cache, sizeof(cache),
                                home, sizeof(home)) == -1);
    CHECK(playos_sdl_plan_paths("", "", data, sizeof(data),
                                config, sizeof(config), cache, sizeof(cache),
                                home, sizeof(home)) == -1);
    CHECK(playos_sdl_plan_paths("/s", "/c", small, sizeof(small),
                                config, sizeof(config), cache, sizeof(cache),
                                home, sizeof(home)) == -1);
}

int main(void)
{
    test_axis_conversion();
    test_sequential_index();
    test_lifecycle();
    test_plan_paths();

    if (failures != 0) {
        fprintf(stderr, "playos_sdl tests: %d failure(s)\n", failures);
        return 1;
    }
    printf("playos_sdl tests: ok\n");
    return 0;
}
