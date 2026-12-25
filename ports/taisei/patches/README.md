# Taisei port patches

`build.sh` applies every `*.patch` in this directory in lexical order to a
copy of the pinned upstream source (Sprint 107). Patches must be generated
against upstream `v1.4.6` (`5bfc9b842fe6d9bb8d1610f76f442ba07c72c4cf`) and
kept small, musl/GCC-15 or PlayOS-sandbox specific.

- `0001-video-playos-wayland-fullscreen.patch`: the PlayOS compositor sizes
  every xdg_toplevel to the output on its initial configure but does not
  advertise the xdg fullscreen state, so SDL clears `SDL_WINDOW_FULLSCREEN`
  and Taisei falls back to its 800x600 windowed size. When `PLAYOS_GAME_ID` is
  present on Wayland, request `SDL_WINDOW_RESIZABLE` so SDL accepts the
  output-sized configure, and treat an output-sized window as fullscreen
  (`video_is_fullscreen()` / the startup window log).

- `0002-playos-sdl-bridge-and-lifecycle.patch`: link `playos-sdl` and wire the
  bridge into Taisei (`playos_sdl_preinit` before SDL init, `playos_sdl_init`
  after `gamepad_init`, `playos_sdl_update` at the top of `eventloop_run`,
  lifecycle callback, `playos_sdl_shutdown` before gamepad teardown). Adds a
  background/SUSPEND pause path in the event loop and `audio_set_suspended()`
  across the SDL/null audio backends (SDL device pause/resume). `meson.build`
  resolves `playos-sdl` from the SDK framework.

- `0003-video-adaptive-widescreen.patch`: Taisei's virtual screen is a fixed
  4:3 `800x600`, so on a 1920x1080 PlayOS surface the game was pillarboxed to
  1440x1080 with 240px bars on both sides. Replace the compile-time
  `SCREEN_W` with a runtime `screen_w` derived from the actual framebuffer
  aspect (`ceil(SCREEN_H * fb.w / fb.h)`, minimum 800) in
  `video_update_mode_settings()`, so 16:9 outputs use a ~1067x600 virtual
  screen and fill the whole surface. The viewport is snapped to the full
  framebuffer when the integer aspect differs by less than a pixel; outputs
  narrower than 4:3 keep the original 800x600 letterboxing.
