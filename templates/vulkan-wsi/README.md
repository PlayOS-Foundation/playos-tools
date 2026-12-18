# Vulkan WSI starter template

Minimal raw PlayOS game using `libplayos` + Vulkan 1.3 (`VK_KHR_wayland_surface`) — no raylib.
It follows `playos-spec/src/game-window-contract.md` and compiles its GLSL shaders on the
build host to SPIR-V with `PlayOSShaders.cmake` (`glslangValidator`; install
`glslang-tools`, provided by `playos-refdistro/scripts/setup-ubuntu.sh`). No shader compiler
is needed on the device.

## Build

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
$PLAYOS_SDK/scripts/build-device.sh . build-device
$PLAYOS_SDK/scripts/build-desktop.sh . build-desktop   # optional host build
```

The build writes SPIR-V to `build-device/resources/tri.vert.spv` and `tri.frag.spv`; the
program loads them from `resources/` relative to the working directory. Stage a device
payload with `bin/game`, `manifest.json`, `assets/icon.png`, and the generated `resources/`
under `/data/games/<id>/`.

## Behaviour

Prints `WINDOW: API=VULKAN ...`; A toggles tint, B/TERMINATE/SIGTERM exit cleanly.
