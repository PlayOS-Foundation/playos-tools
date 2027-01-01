# GL WSI starter template

Minimal raw PlayOS game using `libplayos` + Wayland/EGL/OpenGL — no raylib. It
follows `playos-spec/src/game-window-contract.md` (fullscreen `xdg_toplevel`, configure-driven
size, lifecycle/input via libplayos, ALSA-free visual starter). One of the nine canonical
templates (`gl-wsi`, `raylib-game`, `raylib-2d-starter`, `raylib-recipe`, `cpp-game`, `sdl3-game`, `vulkan-wsi`, `rust-game`, `zig-game`); see
[docs/graphics.md](../../docs/graphics.md) for the capability matrix and
[docs/sdk.md](../../docs/sdk.md) for SDK layout, profiles and commands.

## Build

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
$PLAYOS_SDK/scripts/build-device.sh . build-device                    # GLES3 (default)
$PLAYOS_SDK/scripts/build-device.sh . build-gl46 -DPLAYOS_GL_API=gl46 # desktop GL 4.6 core
$PLAYOS_SDK/scripts/build-desktop.sh . build-desktop                 # host window
```

Or with the unified PlayOS CLI:

```sh
"$PLAYOS_SDK/bin/playos" new gl-wsi my-game
"$PLAYOS_SDK/bin/playos" build my-game --profile device
"$PLAYOS_SDK/bin/playos" build my-game --profile device --variant gl46
"$PLAYOS_SDK/bin/playos" build my-game --profile desktop
```

Runtime shaders are in `resources/` (loaded relative to the game working directory). Stage a
device payload with `bin/game`, `manifest.json`, `assets/icon.png`, and `resources/` under
`/data/games/<id>/` (see `playos-skills/skills/playos/references/device-debug.md`).

## Behaviour

Prints `WINDOW: API=GLES3|GL46 ...`; A toggles tint, B/TERMINATE/SIGTERM exit cleanly. The
device image provides GLES 3.2 and desktop GL 4.6 through EGL/GLVND; require no X11/GLX.

## Optional frame telemetry

The exported SDK ships a header-only helper, `$PLAYOS_SDK/include/playos_perf.h` (no libplayos
ABI change). Add `-I$PLAYOS_SDK/include`, define `PLAYOS_PERF_IMPLEMENTATION` in one
translation unit, and call `playos_perf_frame(frame_ms)` once per rendered frame. It is a
no-op unless `PLAYOS_METRICS=1` (dev images set it for games) and writes one
`PERF {json}` line to stderr per 5 s window; see `playos-tools/docs/sdk.md` and
`playos-spec/src/performance-metrics.md`.
