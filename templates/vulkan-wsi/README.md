# Vulkan WSI starter template

Minimal raw PlayOS game using `libplayos` + Vulkan 1.3 (`VK_KHR_wayland_surface`) — no raylib.
It follows `playos-spec/src/game-window-contract.md` and compiles its GLSL shaders on the
build host to SPIR-V with `PlayOSShaders.cmake` (`glslangValidator`; install
`glslang-tools`, provided by `playos-refdistro/scripts/setup-ubuntu.sh`). No shader compiler
is needed on the device. One of the nine canonical templates (`gl-wsi`, `raylib-game`, `raylib-2d-starter`, `raylib-recipe`, `cpp-game`, `sdl3-game`, `vulkan-wsi`, `rust-game`, `zig-game`); see [docs/graphics.md](../../docs/graphics.md) for the
capability matrix and [docs/sdk.md](../../docs/sdk.md) for SDK layout and commands.

## Build

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
$PLAYOS_SDK/scripts/build-device.sh . build-device
$PLAYOS_SDK/scripts/build-desktop.sh . build-desktop   # optional host build
```

Or with the unified PlayOS CLI (no variant; desktop supported when host Vulkan is present):

```sh
"$PLAYOS_SDK/bin/playos" new vulkan-wsi my-game
"$PLAYOS_SDK/bin/playos" build my-game --profile device
"$PLAYOS_SDK/bin/playos" build my-game --profile desktop
```

The build writes SPIR-V to `build-device/resources/tri.vert.spv` and `tri.frag.spv`; the
program loads them from `resources/` relative to the working directory. Stage a device
payload with `bin/game`, `manifest.json`, `assets/icon.png`, and the generated `resources/`
under `/data/games/<id>/`.

## Behaviour

Prints `WINDOW: API=VULKAN ...`; A toggles tint, B/TERMINATE/SIGTERM exit cleanly.

## Optional frame telemetry

The exported SDK ships a header-only helper, `$PLAYOS_SDK/include/playos_perf.h` (no libplayos
ABI change). Add `-I$PLAYOS_SDK/include`, define `PLAYOS_PERF_IMPLEMENTATION` in one
translation unit, and call `playos_perf_frame(frame_ms)` once per rendered frame. It is a
no-op unless `PLAYOS_METRICS=1` (dev images set it for games) and writes one
`PERF {json}` line to stderr per 5 s window; see `playos-tools/docs/sdk.md` and
`playos-spec/src/performance-metrics.md`.
