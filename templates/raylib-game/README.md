# Raylib starter template

Minimal PlayOS game using the SDK raylib framework + `libplayos`. One source builds for the
device/emulator and desktop profiles. One of the nine canonical templates (`gl-wsi`, `raylib-game`, `raylib-2d-starter`, `raylib-recipe`, `cpp-game`, `sdl3-game`, `vulkan-wsi`, `rust-game`, `zig-game`); see [docs/graphics.md](../../docs/graphics.md)
for the capability matrix and [docs/sdk.md](../../docs/sdk.md) for SDK layout and commands.

## Build

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk

# Device (musl), default ES3 variant (libraylib.so.600, raylib-playos.pc)
$PLAYOS_SDK/scripts/build-device.sh . build-device

# Device GL 4.3 core variant (libraylib-gl43.so.600, raylib-playos-gl43.pc)
$PLAYOS_SDK/scripts/build-device.sh . build-gl43 -DPLAYOS_RAYLIB_VARIANT=gl43

# Desktop host window (SDK desktop libplayos shim + host raylib framework)
$PLAYOS_SDK/scripts/build-desktop.sh . build-desktop
```

Or with the unified PlayOS CLI:

```sh
"$PLAYOS_SDK/bin/playos" new raylib-game my-game
"$PLAYOS_SDK/bin/playos" build my-game --profile device
"$PLAYOS_SDK/bin/playos" build my-game --profile device --variant gl43
"$PLAYOS_SDK/bin/playos" build my-game --profile desktop
"$PLAYOS_SDK/bin/playos" run my-game --profile desktop
```

The device raylib selection uses SDK pkg-config (`raylib-playos` or
`raylib-playos-gl43`); desktop uses the host framework via `RAYLIB_DIR`. Both device
libraries are installed in the PlayOS image `/usr/lib`. Stage a device payload with
`bin/game`, `manifest.json`, and `assets/icon.png` under `/data/games/<id>/`.

## Behaviour

Draws an animated window with `libplayos` lifecycle/input; A toggles the accent, B/TERMINATE/
SIGTERM exit cleanly.

## Optional frame telemetry

The exported SDK ships a header-only helper, `$PLAYOS_SDK/include/playos_perf.h` (no libplayos
ABI change). Add `-I$PLAYOS_SDK/include`, define `PLAYOS_PERF_IMPLEMENTATION` in one
translation unit, and call `playos_perf_frame(frame_ms)` once per rendered frame. It is a
no-op unless `PLAYOS_METRICS=1` (dev images set it for games) and writes one
`PERF {json}` line to stderr per 5 s window; see `playos-tools/docs/sdk.md` and
`playos-spec/src/performance-metrics.md`.
