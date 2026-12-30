# Porting an SDL3 game to PlayOS (with Taisei as the worked example)

Last verified: 2026-12-25 (Sprints 104–108) against SDL3 3.4.20, cglm 0.9.7, the static
`playos_sdl` bridge, `PLAYOS_API_VERSION 1` / `libplayos` 0.11.0, and the S84 image stack
(kernel 7.4, Mesa 26.3.2).

This guide is for porting an upstream SDL3 game or application to PlayOS using only the
PlayOS SDK. The result is a self-contained game bundle under `/data/games/<id>/`; no
Buildroot package, defconfig, image or `versions.lock` change is required. Taisei Project
(`ports/taisei/`) is the reference implementation of every step below.

## 0. Contract and prerequisites

- Read `playos-spec/src/game-window-contract.md` and `playos-spec/src/security-model.md`.
- Export the SDK from an S104+ image: `playos-refdistro/scripts/export-sdk.sh output/<target>`.
- Minimal Meson starter to copy:
  `playos-tools/templates/sdl3-game` (SDL3 + `playos_sdl` bridge, gl33).
- Host tools: Meson >= 1.10, Python with `compression.zstd` (or `backports.zstd`), ninja,
  git, and a host `pkg-config` that does **not** inject a sysroot. With the Buildroot host
  tools on PATH, `build.sh` deliberately skips `output/<target>/host/bin/pkg-config`.
- An SDL3 game builds against `sdk/frameworks/sdl3` (`sdl3.pc` + dependency closure +
  `cglm.pc` + optional static `playos-sdl` bridge). Use the SDK's shared libraries; never
  download a second SDL3 via Meson wraps.
- For host desktop iteration, the S129 SDK export also provides a host SDL3 desktop
  framework under `sdk/frameworks/sdl3/desktop` and a desktop `playos.pc` under
  `sdk/desktop/install/pkgconfig`; `build-desktop.sh` uses them for Meson projects
  (`templates/sdl3-game`) and `playos doctor` reports `sdl3_desktop`.

## 1. Pin and build

1. Pin the upstream tag/commit and every submodule in `ports/<game>/VERSION.lock`; fetch
   upstream into a cache outside git and verify commits. Do not vendor source or assets.
2. Build in a clean directory with the SDK Meson cross file (`sdk/meson/playos-cross.ini.in`),
   replacing its `pkg-config` entry with the absolute host pkg-config path.
3. Typical Meson options:
   - renderer: desktop GL 3.3 (`gl33`) only; disable GLES/Vulkan/other backends;
   - `-Dinstall_relocatable=enabled -Dpackage_data=enabled` (or the game's equivalent);
   - `-Dbuildtype=release -Dstrip=true`;
   - `--wrap-mode=nofallback` so missing dependencies fail instead of fetching wraps;
   - pass `--prefix=<stage>` and install into the bundle root.
4. Link the bridge: add `dependency('playos-sdl', required: true)` to the project's
   dependencies. `playos-sdl.pc` requires `sdl3` and `playos`, so the final binary gains
   `libplayos.so.0` (an image library) and links `libplayos_sdl.a` statically.
5. If a local patch is needed, keep it in `ports/<game>/patches/` against the pinned commit
   and ensure the build applies patches in lexical order to a copy of the cache. A patched
   copy is dirty to `git describe`; write `.VERSION` (or the project's equivalent) to keep
   the release version.
6. Build-script checks: musl interpreter on all ELFs, NEEDED allowlist (image/SDK libs only,
   exactly one `libSDL3.so.0`, `libplayos.so.0` when the bridge is linked), no host/build
   paths, manifest fields (id == dirname, version, executable, architecture, graphics,
   icon), and no world-writable files. Compare two clean builds' file lists/NEEDED sets.

See `ports/taisei/build.sh` for a complete, tested implementation.

## 2. Wire the PlayOS lifecycle and input bridge

The S106 bridge (`sdk/frameworks-src/playos-sdl/`, header
`<playos_sdl/playos_sdl.h>`) maps libplayos controller state to an SDL virtual gamepad,
reports lifecycle events, and sets per-profile XDG/HOME defaults.

| Call | Where | Behaviour |
|---|---|---|
| `playos_sdl_preinit("org.example.game")` | before `SDL_Init` | Sets Wayland/ALSA/classic-joystick/HIDAPI-off/background-events hints, `SDL_APP_ID`, per-profile XDG/HOME, creates `<save>/xkb`. |
| `playos_sdl_init()` | after the SDL joystick/gamepad subsystem is initialized (`SDL_INIT_GAMEPAD`/`SDL_INIT_JOYSTICK`) | Attaches the 14-button/6-axis `PlayOS Virtual Gamepad`, installs SIGTERM/SIGINT handling. |
| `playos_sdl_update()` | once per frame, on the main thread, before logic/input polling | Polls lifecycle, pushes controller state, calls `SDL_UpdateJoysticks()`. |
| `playos_sdl_set_lifecycle_callback(cb, arg)` | after init | Calls the game's handler for FOREGROUND/BACKGROUND/SUSPEND/RESUME/TERMINATE. |
| `playos_sdl_shutdown()` | before `SDL_Quit`, while SDL joystick subsystem is still up | Detaches the virtual gamepad and releases the bridge. |

Integration points in a typical SDL game:

- Include `<playos_sdl/playos_sdl.h>`; call preinit before SDL init and init after gamepad
  init. If the game initializes `SDL_INIT_GAMEPAD` later (as Taisei does), call
  `playos_sdl_init()` right after that point.
- Call `playos_sdl_update()` at the top of the main frame loop. If the game does not poll
  SDL events every frame, also call the update before the loop's input read; otherwise
  virtual-pad events queue up and appear one frame late.
- Register a lifecycle callback. On `BACKGROUND`/`SUSPEND`, pause audio (mute the SDL audio
  device) and stop advancing gameplay/render; on `FOREGROUND`/`RESUME`, resume audio and
  normal updates. init sends `BACKGROUND` before its SIGSTOP timeout, so pause promptly.
  `TERMINATE` is also delivered as `SDL_EVENT_QUIT`; exit 0 after saving state. SIGTERM is
  handled by the bridge and delivered as `TERMINATE`.
- Do not use `SDL_GetWindowFlags() & SDL_WINDOW_FULLSCREEN` to decide whether the PlayOS
  surface is fullscreen: the compositor sizes every xdg_toplevel to the output but does not
  advertise the xdg fullscreen state (see `ports/taisei/patches/0001-...`). Request
  `SDL_WINDOW_RESIZABLE` on `PLAYOS_GAME_ID` + Wayland so SDL accepts the output-sized
  configure, and treat an output-sized window as fullscreen.
- An output-sized window is not the whole job: games with a fixed 4:3 virtual screen
  (Taisei's `800x600`) still letterbox themselves to 1440x1080 with 240px side bars inside a
  1920x1080 surface. Adapt the virtual screen width to the framebuffer aspect at runtime
  (Taisei `screen_w` patch 0003) or port a widescreen layout; verify title/menu, gameplay
  (playfield + HUD) and pause screenshots, not just the window log line.
- The wrapper `bin/game` remains responsible for mapping the PlayOS env to the game's own
  paths (`TAISEI_STORAGE_PATH`, `TAISEI_CACHE_PATH`, `TAISEI_RES_PATH`, etc.), setting the
  renderer/audio/video env defaults, and `execv`ing the real binary in the same PID. Do not
  fork a shell or child wrapper.

## 3. Per-profile storage and sandbox

- `PLAYOS_SAVE_PATH` and `PLAYOS_CACHE_PATH` are per-profile and writable; `PLAYOS_INSTALL_PATH`
  (the bundle) is read-only. Map the game's save/config/log/replay/screenshot paths to
  `PLAYOS_SAVE_PATH` and its cache to `PLAYOS_CACHE_PATH`; map XDG/HOME fallbacks as needed.
  Taisei's wrapper sets `TAISEI_STORAGE_PATH`, `TAISEI_CACHE_PATH`, `TAISEI_RES_PATH`,
  `TAISEI_RENDERER=gl33`, the SDL hints, `TAISEI_LOGLVLS_CONSOLE/STDERR=+I` (to capture
  pre-log-file path lines in the init game log), and creates `<save>/xkb`.
- Landlock allows `/dev/input` read-write (libplayos opens evdev devices for input and a
  separate `O_RDWR` handle for `FF_RUMBLE` haptics; the EC/N-KEY nodes stay root-only via
  DAC), `/dev/snd` read-write, `/dev/dri` read-write, `/dev/shm` read-write, `/lib` +
  `/usr/lib` read/execute, and the game/profile paths. `/proc` and `/run/udev` are denied; `/dev` is
  enumerable but `/dev/null` may be denied. Never edit the allowlist for a game port.
- Expected non-fatal noise: Mesa prints `/usr/share/libdrm/amdgpu.ids: Permission denied`
  under the sandbox. Missing upstream optional resources (for example Taisei's
  `res/shader/global.pp` and `res/config.default` in v1.4.6) are also non-fatal.
- Haptics in SDL3 games: `playos_sdl` maps libplayos controller state to an SDL virtual
  gamepad and has no rumble callback; SDL's `SDL_GameControllerRumble()` is not wired to
  the device. Call `playos_input_haptics_supported()`/`playos_input_set_rumble()`/
  `playos_input_stop_rumble()` directly alongside `playos_sdl`; the same applies to
  raylib's `SetGamepadVibration()`, which is a no-op on the PlayOS backend. Controller
  identity/hotplug comes from `playos_input_get_controller_info()` /
  `playos_input_controller_generation()`.
- SDL must not scan raw input devices: build-config has `SDL_JOYSTICK_LINUX_CLASSIC=1`,
  HIDAPI/udev off; the image has no `/dev/input/js*` and kernels lack `CONFIG_INPUT_JOYDEV`.
  `playos_sdl_init()` attaches the only SDL joystick the game sees. libplayos itself opens
  `/dev/input/event*` in-process (check `/proc/<pid>/fd` for event nodes and no `js*` or
  `/run/udev`).

## 4. Bundle layout and manifest

```
org.example.game/
  manifest.json          # id == directory name; name, version, executable, api_version: 1,
                         # architecture: x86_64, graphics: "gl33", controllers, network,
                         # description, icon: assets/icon.png
  assets/icon.png
  bin/game               # static-musl or musl wrapper; executable
  <game binary>          # relocatable install root (e.g. taisei)
  data/                  # game assets/data zips
  COPYING.txt            # upstream license/attribution
```

Build the wrapper with the SDK musl compiler; set `-s` so CRT debug strings do not embed
the Buildroot build path (the static validator rejects host/build paths). Keep the bundle
directory name equal to `manifest.json`'s `id`. Deploy with the `device-debug` SSH-tar
recipe in the consolidated `playos` skill (`playos-skills/skills/playos/references/device-debug.md`): stream to `/data/games/<id>.new`, atomically swap into `/data/games/<id>` keeping
`.old` until verified, then remove `.old` (the devd `games list` scan also reads
`<id>.old/manifest.json` and lists the game twice).

## 5. Verification matrix

| Layer | Check |
|---|---|
| Host/build | `build.sh` static validation; two clean builds identical (file list + NEEDED); `smoke.sh` for SDK. |
| Emulator | Optional `scripts/emulator-run.sh --game-dir ... --game-id ... --keep`; software GL is slow, the 1 GiB VM may OOM on large assets, and the image has no devd/SSH/screenshots/ALSA. Record the limitation; do not gate on emulator input. |
| Ally launch | Shell `games list`, `games launch`; init `GameSurfaceReady` + `CompositorStateChanged state=GAME_FOREGROUND`; `Created a new window: 1920x1080 (fullscreen)`; screenshot via `playos-dev shot`; `playos-dev perf` game entry (`fps_avg`, `frame_ms_p50/p95/p99`) and boot-to-first-frame from init timestamps. |
| Controller-only | Use a clean-layout uinput gamepad (not devd's synthetic pad while the built-in pad is bound): unbind the physical `1-2:1.0` xpad, start an exact-layout uinput pad (or a clean helper), launch, then drive menus/gameplay via the bridge. Verify reserved MODE/KEY_PROG1 never changes game input. |
| Lifecycle | Toggle the overlay with a uinput `KEY_PROG1` keyboard: compositor `GAME_FOREGROUND -> PLAYOS_UI_FOREGROUND_WITH_GAME_BACKGROUND`, game `PlayOS lifecycle: BACKGROUND`, audio suspended, process `T (stopped)`; toggle again for FOREGROUND/audio resumed. `games terminate` and SIGTERM both exit `code=0 signal=0` in <= 2 s with config/progress saved. |
| Storage/profiles | Launch as two profiles via trusted IPC `SetActiveProfile`; verify distinct `Storage path`/`Cache path` in the game log, files under each `saves/<id>` and `cache/<id>`, and persistence across restart. |
| Sandbox audit | Grep game log for Landlock/seccomp errors; inspect `/proc/<pid>/fd` (no `/run/udev`, no `js*`, only expected libplayos evdev nodes); no writes outside game/profile paths. |

## 6. Taisei worked example

- Recipe: `playos-tools/ports/taisei/` — `VERSION.lock` pins v1.4.6 (`5bfc9b8…`) + submodules;
  `build.sh` fetches/verifies, applies `patches/*.patch`, cross-builds with Meson/musl,
  validates and assembles `org.taisei-project.taisei/`.
- Patch 0001 (`0001-video-playos-wayland-fullscreen.patch`): PlayOS compositor fullscreen
  detection (`SDL_WINDOW_RESIZABLE` on `PLAYOS_GAME_ID` + Wayland, output-sized window
  treated as fullscreen; `Created a new window: 1920x1080 (fullscreen)`).
- Patch 0002 (`0002-playos-sdl-bridge-and-lifecycle.patch`): links `playos-sdl`; calls
  `playos_sdl_preinit` before `init_sdl`, `playos_sdl_init` after `gamepad_init`; adds
  `playos_sdl_update()` to `eventloop_run` with background pause; adds
  `audio_set_suspended()` across the audio backend (`SDL_PauseAudioDevice`/`ResumeAudioDevice`);
  registers a lifecycle callback and calls `playos_sdl_shutdown` before `gamepad_init`
  teardown.
- Patch 0003 (`0003-video-adaptive-widescreen.patch`): replaces compile-time `SCREEN_W`
  with a runtime `screen_w` derived from the framebuffer aspect (`ceil(SCREEN_H * w / h)`,
  minimum 800) and snaps the viewport to the full framebuffer when rounding is sub-pixel.
  16:9 outputs get a ~1067x600 virtual screen and fill 1920x1080; outputs narrower than 4:3
  keep the original 800x600 letterboxing.
- Build flags: `-Dallocator=libc` (mimalloc cross-configure fails), LTO enabled (uses the
  SDK `bfd-plugins` LTO plugin), `-Ddefault_library=shared -Dkoishi:default_library=static`
  (so SDK `libSDL3.so` is used instead of sysroot `libSDL3.a`), gl33 only, relocatable +
  package_data, release/strip.
- Verified on the Ally (S104 dev image, slot b, 0.3.30): 1080p full-frame title/difficulty/
  character-select/gameplay/pause screenshots (no side bars after patch 0003),
  controller-only menu -> difficulty -> character -> gameplay, pause menu,
  overlay BACKGROUND/RESUME with audio suspend/resume and process SIGSTOP, MODE stripped
  from game input, 59.98 fps (p50/p95/p99 17 ms), boot-to-`GameSurfaceReady` ~1.0 s,
  `games terminate` exit code 0 in ~0.4 s (SIGTERM ~0.4 s), two-profile storage
  (`default` and `u5`) with distinct progress and persistence, no Landlock/seccomp denials
  beyond the known non-fatal `amdgpu.ids` read.

## 7. Pitfalls checklist

- Buildroot `host/bin/pkg-config` injects a sysroot; use the host pkg-config path in the
  cross file (otherwise `cglm/types.h: No such file` with doubled SDK paths).
- Add the Buildroot host `bin` directory to `PATH` as an **absolute** path when running a
  port build; a relative `PATH` entry makes Meson store a relative `python3` and configure
  fails to execute subproject scripts (koishi `checkfile.py`).
- Taisei-like projects with `default_library=static` resolve the toolchain sysroot's
  `libSDL3.a`; configure fresh with `-Ddefault_library=shared`.
- SDK `ar` LTO support requires `toolchain/lib/bfd-plugins/liblto_plugin.so` from the
  current `export-sdk.sh`; `smoke.sh` asserts it. Older SDK exports need a re-export or
  `-Db_lto=false`.
- devd's synthetic uinput pad registers `BTN_TL2`/`BTN_TR2`, shifting SDL/evdev DB button
  indices (START can arrive as L3); use an exact-layout uinput pad for controller tests and
  unbind the built-in xpad while injecting.
- `playos-dev input` has no `KEY_PROG1`/`KEY_F16`/`KEY_F17`; use a small uinput keyboard
  helper for overlay/reserved-button tests.
- `playos-dev perf` reports the shell's current scene at top level; read the running game's
  entry under `games[]` (or the compositor `PERF role=game` lines).
- Keep `.old` only until verified; its manifest makes `games list` show the game twice.
