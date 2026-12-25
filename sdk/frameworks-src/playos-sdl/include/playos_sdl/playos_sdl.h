/**
 * playos_sdl.h — PlayOS glue for SDL3 games (Sprint 106).
 *
 * Optional framework helper: libplayos controller state -> SDL virtual
 * gamepad, lifecycle events/SIGTERM, and PlayOS video/audio/storage hints.
 * It does not change libplayos or PLAYOS_API_VERSION; games may ignore it.
 *
 * SPDX-License-Identifier: MIT
 */
#ifndef PLAYOS_SDL_H
#define PLAYOS_SDL_H

#include <SDL3/SDL.h>
#include <playos/playos.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef void (*playos_sdl_lifecycle_cb)(PlayOSLifecycleEvent event,
                                        void *userdata);

/**
 * Call BEFORE SDL_Init().
 *
 * Sets the PlayOS SDL hints (Wayland video, ALSA audio, classic Linux
 * joystick driver so no /dev/input/event* is opened, HIDAPI off, app id,
 * libdecor off) and per-profile XDG/HOME environment from the PlayOS storage
 * env (PLAYOS_SAVE_PATH/PLAYOS_CACHE_PATH or playos_storage_get_*).
 *
 * app_id may be NULL: PLAYOS_GAME_ID or "playos.sdl3.game" is used.
 * Returns 0 on success, -1 on invalid state/buffer.
 */
int playos_sdl_preinit(const char *app_id);

/**
 * Call AFTER SDL_Init(), which must include SDL_INIT_JOYSTICK or
 * SDL_INIT_GAMEPAD (plus SDL_INIT_VIDEO). Attaches the virtual gamepad and
 * installs SIGTERM/SIGINT handlers. Returns 0 on success, -1 on failure.
 */
int playos_sdl_init(void);

/**
 * Call once per frame on the main thread. Polls lifecycle events, pushes the
 * current libplayos controller state to the SDL virtual gamepad and calls
 * SDL_UpdateJoysticks(). Returns 0, or -1 if not initialized.
 */
int playos_sdl_update(void);

/**
 * Non-blocking poll for lifecycle events collected by playos_sdl_update().
 * Returns 1 if an event was written, 0 if none, -1 on error.
 */
int playos_sdl_lifecycle_poll(PlayOSLifecycleEvent *event);

/** Returns non-zero once TERMINATE (or SIGTERM/SIGINT) was observed. */
int playos_sdl_terminate_requested(void);

/** Returns non-zero while the game is BACKGROUND/SUSPEND. */
int playos_sdl_is_backgrounded(void);

/**
 * Optional callback invoked by playos_sdl_update() for each lifecycle event.
 * Pass NULL to disable. Events are still available via
 * playos_sdl_lifecycle_poll().
 */
void playos_sdl_set_lifecycle_callback(playos_sdl_lifecycle_cb cb,
                                       void *userdata);

/** The resolved SDL app id set by playos_sdl_preinit(). */
const char *playos_sdl_app_id(void);

/** Detach the virtual gamepad and release resources (safe to call twice). */
void playos_sdl_shutdown(void);

#ifdef __cplusplus
}
#endif

#endif /* PLAYOS_SDL_H */
