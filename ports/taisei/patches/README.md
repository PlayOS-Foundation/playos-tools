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
