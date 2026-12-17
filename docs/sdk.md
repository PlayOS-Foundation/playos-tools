# PlayOS SDK

The SDK lets third-party developers build PlayOS games without the Buildroot
tree. It is the `playos-tools/sdk/` directory: the musl cross toolchain, the
frozen `libplayos` public API (`PLAYOS_API_VERSION 1`), Raylib with the
`PLATFORM_PLAYOS` backend, CMake toolchain support, `pkg-config` files, and the
three build profiles.

## Layout

```text
sdk/                          # <- PLAYOS_SDK points here
  toolchain/                  # x86_64-buildroot-linux-musl cross toolchain
  include/playos/*.h          # libplayos public headers
  include/raylib.h            # Raylib header (PLATFORM_PLAYOS backend)
  lib/                        # musl libplayos/libraylib (.so; .a when built)
  desktop/                    # native host raylib + libplayos shim (desktop profile)
  cmake/playos-toolchain.cmake
  pkgconfig/playos.pc
  pkgconfig/raylib-playos.pc
  scripts/build-device.sh
  scripts/build-desktop.sh
  scripts/build-emulator.sh
```

## Build profiles

| Profile | Toolchain | libplayos | libraylib | Use |
|---|---|---|---|---|
| `device` | musl cross | real evdev | PLATFORM_PLAYOS | shippable `bin/game` |
| `desktop` | host gcc | host shim | desktop backend | fast iteration in a window |
| `emulator` | musl cross | real evdev | PLATFORM_PLAYOS | run the device build in QEMU |

## Generate the SDK

From `playos-refdistro` (after `make ally-build`):

```sh
scripts/export-sdk.sh output/ally  # populate playos-tools/sdk/ from the build
```

The export copies the musl toolchain and the device `libplayos`/`libraylib`, and
also builds the `desktop` profile (host raylib from the same vendored source,
plus the `PLAYOS_BACKEND=stub` shim) so both profiles come from one source of
truth. Set `PLAYOS_SDK` to the `sdk/` directory itself.

### Verify the SDK

```sh
PLAYOS_SDK=/path/to/playos-tools/sdk sdk/scripts/smoke.sh
```

Builds `playos-samples/sdk-reference` for the device and desktop profiles and
checks the interpreters (musl on device, host glibc on desktop).

## Build a game

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk

# Device (musl) — shippable artifact
sdk/scripts/build-device.sh my-game

# Desktop (native window)
sdk/scripts/build-desktop.sh my-game

# Emulator (build the device profile, then boot it in QEMU)
sdk/scripts/build-emulator.sh my-game
```

### Emulator profile

The emulator runs the *device* (musl) build inside the minimal PlayOS QEMU
image (init + compositor + shell), so an artifact can be exercised without
hardware. Build the image once:

```sh
cd /path/to/playos-refdistro && make emulator-build
```

then from the SDK:

```sh
export PLAYOS_REFDISTRO=/path/to/playos-refdistro   # default: a sibling checkout
sdk/scripts/build-emulator.sh my-game               # headless; non-zero on failure
sdk/scripts/build-emulator.sh my-game build-emu --display sdl
sdk/scripts/build-emulator.sh my-game build-emu --gamepad /dev/input/event7
```

init launches the game via the `playos.autostart=<game-id>` boot token, and the
runner verifies that the game spawned and that the compositor rendered it.
Input fidelity is a human check — pass a real device with `--gamepad`. Full
design: `playos-spec/src/sdk-emulator-profile.md`.

## pkg-config

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
export PKG_CONFIG_PATH=$PLAYOS_SDK/pkgconfig
gcc $(pkg-config --cflags --libs playos) game.c -o game
```

## Shader compatibility

PlayOS games built with the SDK run on the `PLATFORM_PLAYOS` raylib backend, which
uses EGL + OpenGL ES 3.0. Desktop GLSL 330 shader source is accepted on that
backend:

- **Preferred:** native GLSL ES 3.00 shaders starting with `#version 300 es`
  (as used by the shipped `cel-shading`, `fog` and `spotlight` samples) pass
  through unchanged.
- **Accepted and translated:** vertex and fragment shaders starting with
  `#version 330` or `#version 330 core` are translated at shader-load time to
  GLSL ES 3.00. The version header is rewritten to `#version 300 es`, default
  `precision highp float;` and `precision highp int;` declarations are injected,
  and `#line` preserves the original line numbers in compiler diagnostics. The
  shader body (comments, whitespace, line endings) is preserved. A successful
  translation logs `SHADER: [ID n] translated GLSL 330 -> GLSL ES 3.00 (PlayOS)`.
- **Not translated:** `#version 100`, `#version 300 es`, `#version 330
  compatibility`, newer desktop versions (e.g. `400`) or missing/malformed
  version directives are left untouched and compiled/error-reported normally.
- **Unsupported desktop-only features** (330 compatibility profile,
  geometry/tessellation/compute shaders, desktop-only extensions, fp64, or
  anything GLSL ES 3.00 lacks) are not emulated; they fail with the ES
  compiler's normal diagnostics, now pointing at the original shader lines.
- The compatibility layer only affects the PlayOS ES3 raylib build. Desktop
  profile builds use the host's native desktop GL context and compile desktop
  GLSL 330 directly. Existing games keep `#define GLSL_VERSION 330` and their
  upstream `glsl330/` shader files; manifests remain `graphics: "gles3"`.
  There is no new public API, header, pkg-config entry or manifest field.

## Rules

- Device binaries **must** be musl-linked — never use a glibc host compiler
  for the device profile.
- The same `game.c` must build for all three profiles; do not fork source.
- The public ABI is frozen at `PLAYOS_API_VERSION 1` — do not change headers.
