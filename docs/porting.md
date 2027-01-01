# Porting and FFI guide

This hub covers engine, language and FFI paths for bringing an existing game or engine to
PlayOS. It links the detailed graphics and SDL3 guides instead of duplicating them:

- [`graphics.md`](graphics.md) — capability matrix, raw GL/Vulkan/SDL3/SDL bridge access,
  templates and the engine porting checklist.
- [`sdl3-porting.md`](sdl3-porting.md) — the SDL3 + `playos_sdl` bridge playbook and Taisei
  worked example.
- [`api-reference.md`](api-reference.md) — public `libplayos` reference.
- [`cookbook.md`](cookbook.md) — task recipes (lifecycle, input, storage, audio, cloud).
- Normative contracts: [`game-window-contract.md`](https://github.com/PlayOS-Foundation/playos-spec/blob/main/src/game-window-contract.md),
  [`platform-api.md`](https://github.com/PlayOS-Foundation/playos-spec/blob/main/src/platform-api.md),
  [`security-model.md`](https://github.com/PlayOS-Foundation/playos-spec/blob/main/src/security-model.md).

## Non-negotiable rules for any engine

1. **Use `libplayos` for platform services.** No `/run/playos` IPC sockets, DRM/KMS,
   compositor internals or raw evdev reserved-button access from game code.
2. **Present a fullscreen Wayland `xdg_toplevel` on `WAYLAND_DISPLAY=playos-0`** (no X11,
   Xwayland or GLX); commit the first buffer before waiting for foreground and handle
   configure/resize. See `game-window-contract.md`.
3. **Respect lifecycle events.** Pause rendering/audio on `BACKGROUND`/`SUSPEND`, save
   immediately, exit cleanly on `TERMINATE`; no busy-spin while hidden.
4. **Ship musl-compatible binaries and all engine libraries/assets inside the game
   directory.** The rootfs is read-only and has no general package manager; `.gpk` packages
   carry `bin/game` plus assets/manifest/icon (see [`packaging.md`](packaging.md)).
5. **No bundled engines in the OS/SDK.** Engine runtimes/plugins are game content or
   external build prerequisites; do not add them to the image or SDK payload.
6. **No general game network API in the current MVP.** Cloud leaderboards/achievements are
   local-first through `playos_cloud.h` (see [`cloud-services.md`](cloud-services.md));
   do not assume arbitrary sockets are permitted by the sandbox.

## C/C++

Public headers are C99 and C++11 consumable with `extern "C"` guards. The SDK includes a
C++ header compile/link check in `sdk/tests/cpp_headers.cpp`, driven by
`sdk/scripts/check-cpp-headers.sh` (run by `smoke.sh` and CI)
so ABI/C linkage regressions are caught before shipping. Include the umbrella header and
link `playos` via CMake or pkg-config:

```cpp
#include <playos/playos.h>

int main() {
    if (playos_system_api_version() != PLAYOS_API_VERSION)
        return 1;
    PlayOSControllerState pad{};
    if (playos_input_controller_connected())
        (void)playos_input_get_controller_state(&pad);
    return 0;
}
```

- Use a CMake project like `templates/cpp-game` (C++17 + Raylib), `templates/raylib-game`/
  `raylib-2d-starter` and select a raylib variant (`es3` or `gl43`), or a raw GL/Vulkan
  template.
- Keep C ABI structs/headers unchanged when wrapping in C++; an ABI change requires an ADR
  and SONAME decision (`platform-api.md`).
- Do not link host glibc libs into device builds; `build-device.sh` isolates SDK
  pkg-config and produces musl binaries.

## Rust / Zig and other C-FFI languages

Rust and Zig can consume `playos/*.h` through the C ABI. The SDK does not bundle `cargo`
or `zig`; treat them as external toolchains and document their versions in your project.

- **Headers:** point the FFI generator/wrapper at `$PLAYOS_SDK/include/playos/` (and
  platform headers as needed). Keep the generated bindings checked in or reproducible.
- **Linking on device:** use the SDK musl toolchain/libs (`$PLAYOS_SDK/lib`,
  `$PLAYOS_SDK/pkgconfig/playos.pc`) via your language's C cross-linking mechanism; the
  final binary must be musl and link `libplayos.so.0`.
- **Desktop iteration:** link the host shim under `$PLAYOS_SDK/desktop/install/lib` plus
  host graphics/audio libs; do not use device musl libraries for host desktop binaries.
- **Startup/lifecycle:** call `playos_system_api_version()`, poll lifecycle in your event
  loop, and use `playos_storage_*` rather than assuming paths. Never load `/run/playos` or
  raw DRM/evdev.
- **FFI safety:** keep callback/ownership rules simple (the C API uses process-lifetime
  path strings and caller-freed JSON from cloud calls); validate all game/manifest ids.
- **Starters:** `templates/rust-game` (Cargo + `build.rs`) and `templates/zig-game`
  (`build.zig`) are copyable FFI starters; the SDK does not bundle `cargo` or `zig`.
  `sdk/scripts/check-ffi-starters.sh` compile-checks them when the toolchains are present
  and prints `PARKED` otherwise (run by `smoke.sh`/CI).

## SDL3 / GLFW / Raylib / custom engines

- **SDL3:** use the SDK `sdk/frameworks/sdl3` framework (plus the host desktop
  `sdk/frameworks/sdl3/desktop` for desktop iteration) and static `playos_sdl` bridge
  (input/lifecycle/hints/storage mapping). `templates/sdl3-game` is the Meson starter
  with device/desktop/emulator/session profiles; `sdl3-porting.md` describes the full porting loop
  and Taisei example. The bridge is optional for non-SDL engines.
- **GLFW/custom engines:** follow `game-window-contract.md` for Wayland/EGL/GLES/GL/
  Vulkan surfaces and link only the needed core SDK libraries. Prefer an existing raw
  template (`gl-wsi`, `vulkan-wsi`) as a starting point; handle input/lifecycle/storage
  through `libplayos`.
- **Third-party engines (Godot/LOVE/Unity or others):** out of scope for the current SDK
  starter track; no engine runtime is shipped in the PlayOS image/SDK, and no engine
  export kit is promised. If an engine is considered later, it needs a separate
  timeboxed spike/ADR (musl export template, Wayland/GL/audio bring-up, packaging) before
  support is claimed. For an existing Linux/musl-compatible build, set a fullscreen
  Wayland surface per the contract, replace platform services with `libplayos`, then
  package as a normal `.gpk` and audit it.
- Always audit the resulting game directory with the same rules: only `libplayos` for
  platform services, no secrets/build junk in `.gpk`, manifest/icon/executable valid, and
  no raw device/socket access.

## Emulator and device verification

Build for device with the SDK toolchain; run on a dev Ally with
`playos deploy`/`playos run --profile device`/`playos logs` (dev images only), or on the
emulator when a `playos-refdistro` emulator image is available. Keep a copyable source
layout and record device evidence (image/commit hashes, log lines, screenshots) separately
from host/compile checks.
