# PlayOS Graphics Capabilities and Porting Guide

This page is the single capability matrix and migration/porting reference for the
renderer-agnostic graphics stack (ADR-0020, Sprints 55–59). See [sdk.md](sdk.md) for the SDK
layout, profiles and build scripts.

## Capability matrix (verified on the ROG Ally)

The image exposes three native client graphics APIs plus optional raylib and SDL3 framework
variants. Versions below are the device evidence recorded during Sprints 55, 56 and 58
(`gfx_probe`, raw WSI samples and the raylib GL43 probe), re-verified against the refreshed
image stack in Sprint 84 (2026-12-23): kernel 7.4, Mesa 26.3.2, wlroots 0.20.2,
wayland-protocols 1.50, Vulkan loader 1.4.317 / RADV 1.4.363. The driver version is the
image stack ceiling, not a promise that every higher-level API feature is wrapped by a
framework.

| Capability | Device stack / verified version | SDK access | Framework / API ceiling | Shader path | Reference |
|---|---|---|---|---|---|
| OpenGL ES 3.2 | EGL 1.5 via GLVND, Mesa 26.3.2 radeonsi, `libGLESv2.so.2` | core `egl`, `glesv2`, headers in `sdk/include/GLES3`, libs in `sdk/lib` | raylib ES3 is compiled for the GLES 3.0 API (`GRAPHICS_API_OPENGL_ES3`) and may run on the 3.2 driver | host-side GLSL; `#version 300 es` native, S54 translates `#version 330` only on the ES3 raylib variant | `templates/gl-wsi` (default), `playos-samples/gl-wsi-demo` |
| Desktop OpenGL 4.6 Core | EGL + GLVND, `libGL.so.1` + `libGLdispatch`/`libGLX`, Mesa 26.3.2 radeonsi | core `egl`, `gl`, headers in `sdk/include/GL`, libs in `sdk/lib` | raw clients get 4.6 core; raylib GL43 is compiled for GL 4.3 core (`GRAPHICS_API_OPENGL_43`) even if Mesa reports `4.6 (Core Profile)` | native desktop GLSL (`#version 460 core` for 4.6, `#version 330` valid for 4.3 core) | `templates/gl-wsi` with `-DPLAYOS_GL_API=gl46`, `playos-samples/gl-wsi-demo` |
| Vulkan 1.3+ | Khronos loader `1.4.317`, RADV device apiVersion `1.4.363`, `libvulkan.so.1` + `libvulkan_radeon.so`, ICD `/usr/share/vulkan/icd.d` | core `vulkan`, headers in `sdk/include/vulkan`, lib in `sdk/lib` | raw Vulkan only (raylib has no Vulkan backend); target API floor 1.3, SPIR-V compiled for `vulkan1.3` | GLSL → SPIR-V on the build host via `sdk/cmake/PlayOSShaders.cmake` (`glslangValidator -V --target-env vulkan1.3`); target loads `.spv` | `templates/vulkan-wsi`, `playos-samples/vulkan-wsi-demo` |
| Raylib ES3 (default) | `libraylib.so.600`, EGL/GLES3 PlayOS backend (`PLATFORM_PLAYOS`) | framework `sdk/frameworks/raylib/{include,lib}` + `raylib-playos.pc` (`-lraylib -lm`) | GLES 3.0 API; Sprint 54 GLSL 330→ES3 translation active only in this build | described in [sdk.md](sdk.md) § Shader compatibility | `templates/raylib-game` (default), 16 raylib samples, shell |
| Raylib desktop GL 4.3 | `libraylib-gl43.so.600`, EGL desktop context (`EGL_OPENGL_API`, 4.3 core attrs), GLAD via `eglGetProcAddress` | framework + `raylib-playos-gl43.pc` (`-lraylib-gl43 -lm -DGRAPHICS_API_OPENGL_43`) | GL 4.3 core API; no S54 translation; no `libGL`/`libGLESv2` NEEDED | native desktop GLSL (e.g. `#version 330`) | `templates/raylib-game` with `-DPLAYOS_RAYLIB_VARIANT=gl43`; `playos-refdistro/tests/raylib_gl43_probe.c` |
| SDL3 3.4.20 (framework) | `libSDL3.so.0` + closure (FreeType, libpng, libwebp/sharpyuv, zstd, opus/opusfile/ogg, unibreak, zlib); Wayland + EGL desktop GL/GLES + ALSA, virtual joystick on, Vulkan/X11/KMSDRM/PulseAudio/PipeWire/libudev off | framework `sdk/frameworks/sdl3/{include,lib,pkgconfig}` + `sdl3.pc`, closure pcs, `cglm.pc` + static `playos-sdl` bridge (`playos_sdl/playos_sdl.h`, `-lplayos_sdl -lSDL3 -lplayos`); host desktop framework `sdk/frameworks/sdl3/desktop` | SDL3 desktop GL / GLES contexts via EGL; `gl33` porting target; header-only cglm 0.9.7 | project-supplied (GLSL); no shader compiler in SDK | `templates/sdl3-game` (Meson, bridge + GL 3.3 core); `ports/taisei` (S107/S108, see [sdl3-porting.md](sdl3-porting.md)) |

Host/desktop SDK profile: `build-desktop.sh` uses the host's native graphics libraries
(Mesa/EGL/GLES/GL, Vulkan, Wayland, ALSA) plus the host `libplayos` shim, host raylib
framework when present, and the host SDL3 desktop framework
(`sdk/frameworks/sdl3/desktop`) for Meson/SDL3 projects; it is for development iteration,
not a device ABI check. The device profile is musl (`ld-musl-x86_64.so.1`); raw/GL43
verification happens on the device or emulator.

Session SDK profile (Sprint 135): `build-session.sh` builds the same source for the
desktop-hosted PlayOS session (`sdk/session` payload). Raylib projects link the host
`PLATFORM_PLAYOS` framework via `sdk/session/pkgconfig` (`raylib-playos` ES3 default,
`raylib-playos-gl43` for the GL 4.3 core variant); raw WSI templates (`gl-wsi`,
`vulkan-wsi`) use host EGL/GLES/GL/Vulkan + Wayland pkg-config; `sdl3-game` uses the
host SDL3 desktop framework (`sdk/frameworks/sdl3/desktop`). `session`,
`raylib-game`, `raylib-2d-starter`, `cpp-game`, `sdl3-game`, `gl-wsi` and `vulkan-wsi`
are covered; Rust/Zig starters return `unsupported_profile`. The game renders in the
nested `playos-compositor` window (`PLAYOS_BACKEND=wayland`, `WLR_WL_OUTPUTS`) using the
same PlayOS raylib backend and PlayOS Wayland protocol as the device; see
[`session.md`](session.md).

## SDK access and host prerequisites

- Core pkg-config: `playos`, `egl`, `glesv2`, `gl`, `vulkan`, `wayland-client`,
  `wayland-egl`, `alsa`, `wayland-protocols` (use isolated
  `PKG_CONFIG_LIBDIR=$SDK/pkgconfig PKG_CONFIG_PATH=` for device builds; `build-device.sh`
  sets this, plus `PKG_CONFIG_PATH=$SDK/frameworks/*/pkgconfig`).
- Framework pkg-config: `raylib-playos` (ES3) and `raylib-playos-gl43` (GL43) live under
  `sdk/frameworks/raylib/pkgconfig`; `sdl3` plus the closure pcs (`freetype2`, `libpng16`,
  `libpng`, `libwebp`, `libsharpyuv`, `libzstd`, `opus`, `opusfile`, `ogg`, `libunibreak`,
  `zlib`), `cglm` and the static bridge `playos-sdl` live under
  `sdk/frameworks/sdl3/pkgconfig`; selection is compile/link-time, never runtime. Meson
  projects use the generated cross file (no `sys_root`). The bridge supplies libplayos
  input → SDL virtual gamepad, lifecycle/SIGTERM, hints and per-profile XDG paths; call
  `playos_sdl_preinit()` before `SDL_Init(SDL_INIT_VIDEO | SDL_INIT_GAMEPAD)` and
  `playos_sdl_update()` per frame (see [sdk.md](sdk.md) § PlayOS-SDL3 bridge).
- Host prerequisites installed by `playos-refdistro/scripts/setup-ubuntu.sh`:
  `pkg-config`, `meson` (>= 1.0; >= 1.10 for Taisei) + `ninja`,
  `wayland-scanner` (`libwayland-bin`), `wayland-protocols`,
  `libwayland-dev`, Mesa EGL/GLES/GL dev packages, `libvulkan-dev`, `libasound2-dev`,
  `libdecor-0-dev`, `libxkbcommon-dev`, and **`glslang-tools`** for SPIR-V compilation.
- Shader compilation is host-only. Vulkan templates/projects include the committed SDK
  helper:
  ```cmake
  list(APPEND CMAKE_MODULE_PATH "$ENV{PLAYOS_SDK}/cmake")
  include(PlayOSShaders)
  playos_compile_spirv(SOURCES shaders/tri.vert shaders/tri.frag
                       OUTPUT_DIR "${CMAKE_CURRENT_BINARY_DIR}/resources"
                       OUTPUTS_VAR SPV_FILES)
  ```
  It produces `<OUTPUT_DIR>/<basename>.spv` (`tri.vert` → `tri.vert.spv`) using
  `glslangValidator -V --target-env vulkan1.3` (or `PLAYOS_SPIRV_COMPILER=...glslc`, using
  `-c --target-env=vulkan1.3`), and fails clearly if no compiler is installed. No shader
  compiler is shipped in the target image.

## Starter templates

Committed under `playos-tools/templates/` (not generated by `export-sdk.sh`):

| Template | What it shows | Build |
|---|---|---|
| `gl-wsi/` | Raw Wayland + xdg-shell + EGL client; GLES3 default or desktop GL 4.6 core; libplayos lifecycle/input; shaders in `resources/` | `build-device.sh .` or `... -DPLAYOS_GL_API=gl46`; `build-desktop.sh .` |
| `vulkan-wsi/` | Raw Wayland + Vulkan 1.3 surface client; host SPIR-V via `PlayOSShaders.cmake`; generated `resources/*.spv` | `build-device.sh .` (needs `glslang-tools`) |
| `raylib-game/` | Raylib starter with `PLAYOS_RAYLIB_VARIANT=es3|gl43`; device uses SDK pkg-config, desktop uses `RAYLIB_DIR` host framework | `build-device.sh .` or `... -DPLAYOS_RAYLIB_VARIANT=gl43`; `build-desktop.sh .` |
| `raylib-2d-starter/` | Richer 2D starter: lifecycle, controller input, atomic saves/cache, audio, assets, fractional layout, guarded `playos_perf.h`, manifest/icon | `build-device.sh .`/`-DPLAYOS_RAYLIB_VARIANT=gl43`; `build-desktop.sh .` |
| `raylib-recipe/` | Data-driven `game-recipe-v1` runtime (`data/recipe.json`) with bundled packs (`arcade-dodge`, `star-shooter`, `brick-breaker`), shared assets, bounded JSON parser, lifecycle/input/saves/audio | `build-device.sh .`/`-DPLAYOS_RAYLIB_VARIANT=gl43`; `build-desktop.sh .`; `build-session.sh .`; see [`recipes.md`](recipes.md) |
| `cpp-game/` | C++17 + Raylib 6.0 CMake starter (`PLAYOS_RAYLIB_VARIANT=es3\|gl43`), fullscreen Wayland/EGL, controller input, lifecycle; device/desktop/emulator/session profiles | `build-device.sh .` or `... -DPLAYOS_RAYLIB_VARIANT=gl43`; `build-desktop.sh .` |
| `sdl3-game/` | Meson + SDL3 framework starter (`sdl3.pc`, `playos-sdl` bridge, fullscreen Wayland/EGL GL 3.3 core context, ALSA stream, virtual gamepad via `SDL_Gamepad`); no `CMakeLists.txt`; device/desktop/emulator/session | `build-device.sh .` (Meson auto-detected); `build-desktop.sh .` (host SDL3 desktop framework); `build-emulator.sh .` |
| `rust-game/` | Cargo FFI starter (`build.rs` links `playos`/SDL3 pkg-config) for external `cargo` toolchain; not built by `playos build` | `cargo check --offline` (or `sdk/scripts/check-ffi-starters.sh`) |
| `zig-game/` | Zig `build.zig` FFI starter for external `zig` toolchain; not built by `playos build` | `zig build` (or `sdk/scripts/check-ffi-starters.sh`) |

Validate all templates against an exported SDK (also run by `smoke.sh`):

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
"$PLAYOS_SDK/scripts/validate-templates.sh"
```

The script builds the template matrix (gl-wsi GLES3/GL46/desktop, vulkan-wsi device +
SPIR-V magic, raylib-game es3/gl43/desktop, raylib-2d-starter es3/gl43/desktop,
raylib-recipe es3/gl43/desktop/session, cpp-game es3/gl43/desktop, sdl3-game
device/desktop via Meson) and checks musl/host ABI, NEEDED
libraries (SDL3/libplayos, no raylib/X11/Pulse/PipeWire/libudev), the generated cross file
(SDK toolchain, no `sys_root`) and no unintended raylib links on raw templates.
`check-ffi-starters.sh` covers `rust-game`/`zig-game` when Cargo/Zig are installed. Templates include `manifest.json`/`assets/icon.png`/`README`;
see each README for payload staging. Starter manifests use `com.example.*` ids — replace the
id/name/icon before shipping a real game.

## Migration and framework porting

### SDK layout migration (pre-Sprint 57 → current)

See the table in [sdk.md](sdk.md) § Migration from the pre-Sprint-57 SDK layout. Key points:

- raylib headers/libs/pcs live under `sdk/frameworks/raylib/` (`raylib-playos.pc` for ES3,
  `raylib-playos-gl43.pc` for GL4.3); `playos.pc` is platform-only and never pulls raylib.
- Core system graphics headers/libs/pc are in `sdk/include`, `sdk/lib`, `sdk/pkgconfig`;
  `wayland-protocols` XML + pc are in `sdk/share/wayland-protocols` and `sdk/pkgconfig`.
- `sdk/desktop/install` is only the host `libplayos` shim; desktop raylib is under
  `sdk/frameworks/raylib/desktop`. Never expose musl `sdk/lib` or `sdk/pkgconfig` to host
  desktop link commands.
- Callers of `pkg-config playos` no longer inherit raylib; use `raylib-playos` explicitly.

### Porting a third-party engine (SDL/GLFW/Godot/custom)

PlayOS does not bundle engines — the platform contract is renderer-agnostic. To port an
engine as a game:

1. **Follow `playos-spec/src/game-window-contract.md`.** Present a fullscreen Wayland
   `xdg_toplevel` on `WAYLAND_DISPLAY=playos-0` (no X11/Xwayland/GLX server, no decorations),
   commit the first buffer before expecting foreground, handle configure/resize, and park all
   thread/lifecycle work around the lifecycle events.
2. **Use `libplayos` for platform services.** Lifecycle (`playos_lifecycle_poll`/fd),
   controller input (`playos_input_get_controller_state`; reserved buttons SYSTEM/QUICK_MENU
   are stripped), saves/cache paths (`playos_storage_*`), logging (`PLAYOS_LOG_*`), audio
   mixer/volume, power/system queries. Audio output uses ALSA. Games must not connect to
   `/run/playos/control.sock`/`compositor.sock` or use trusted protocols.
3. **Build for musl or ship engine libs in the game directory.** The image is musl and
   read-only with no package manager. Engine libraries/plugins/data must live inside
   `/data/games/<id>/` (e.g. `lib/` with RPATH `$ORIGIN/../lib`); do not assume `/usr/lib`
   packages beyond the image's system libs and `libplayos`. A glibc/X11-only engine export
   will not run as-is without a musl/Wayland port.
4. **Choose a supported rendering API.** `libEGL` + GLES3 or desktop GL (GLVND `libGL`), or
   `libvulkan` + RADV; link via SDK pkg-config or vendor/static link compiled against the SDK
   headers. The image driver reports GL 4.6 Core, GLES 3.2 and Vulkan 1.4.x (floor 1.3);
   raylib's ceiling is GL 4.3 core/GLES 3.0 as above. Shaders are compiled on the build host
   (or shipped as SPIR-V/GLSL compiled at build time); no shader compiler ships on target.
5. **Respect the sandbox.** Games run as uid/gid 1001 under Landlock + seccomp with only the
   game directory and explicit system read-only paths (notably `/usr/share/glvnd` and
   `/usr/share/vulkan/icd.d` for graphics discovery). Do not expect writable system paths,
   DRM primary nodes, raw evdev assumptions or network configuration rights.
6. **Porting notes per engine family:** SDL3 is supported as a first-class SDK framework
   (`sdl3.pc` + closure + `cglm.pc`, Meson cross file, `templates/sdl3-game`) for desktop-GL
   (`gl33`) ports; SDL2, SDL-GPU and Vulkan backends are off in Phase 1. Use the
   `playos_sdl` bridge for libplayos input/lifecycle/hints: call `playos_sdl_preinit()`
   before `SDL_Init`, initialize `SDL_INIT_GAMEPAD` (not just JOYSTICK) for `SDL_Gamepad`
   state/events, and let the bridge create the per-profile XKB directory. For a 3.3 core
   context use `SDL_GL_CreateContext`; combining explicit 3.3 attributes with
   `SDL_CreateRenderer("opengl")` makes SDL recreate the window (losing foreground). GLFW
   can run on Wayland with EGL/GLES/Vulkan but needs a libplayos bridge
   and musl cross-build — GLFW built for X11-only will not work; Godot needs a
   Wayland/EGL-capable musl export template plus a libplayos bridge (official glibc/X11
   templates are not compatible as-is); custom engines can use the raw templates directly
   and add `libplayos` calls.

## Limits and rules

- **Wayland only:** no Xorg/Xwayland runtime and no GLX-on-X use; EGL/GLVND and Vulkan
  Wayland surfaces are the supported paths.
- **Fullscreen contract:** game windows are fullscreen `xdg_toplevel` Wayland surfaces; see
  `game-window-contract.md` for first-frame, background/suspend (`SIGSTOP`/`BACKGROUND`),
  `TERMINATE`/SIGTERM exit and input rules.
- **Input/audio/storage:** libplayos-only for input, lifecycle, storage and logging; ALSA
  for audio; no raw trusted IPC, no reserved-button handling in games, no custom compositor
  protocols.
- **Filesystem/sandbox:** `/` is read-only; persistent data is under `/data/games/<id>/` and
  profile paths from libplayos; Landlock allows the game directory and the explicitly
  allowlisted read-only graphics discovery paths.
- **Shader tooling:** host compiler (`glslang-tools`/`glslc` via
  `PLAYOS_SPIRV_COMPILER`) only; SPIR-V/GLSL binaries are shipped as game resources.
- **Performance target:** 1920×1080 at 60 fps; measure on the Ally, not only host/QEMU.

## Evidence and references

Evidence dates: capability matrix first verified on the Ally during Sprints 55–59
(2026-12-17/18); stack versions refreshed by Sprint 84 (2026-12-23: Mesa 26.3.2, kernel 7.4,
wlroots 0.20.2, Vulkan 1.4.363 RADV); SDL3 framework/Meson/porting evidence from Sprints
104–108 (2026-12-25).

- [`cookbook.md`](cookbook.md), [`api-reference.md`](api-reference.md) and
  [`porting.md`](porting.md) — task recipes, public API and engine/FFI/porting hub.
- `playos-spec/src/game-window-contract.md` — normative WSI/background/exit contract.
- `playos-spec/src/sprints/Sprint-55.md` (image graphics stack), `Sprint-56.md` (WSI raw
  samples), `Sprint-57.md` (layer SDK core), `Sprint-58.md` (raylib GL43 variant), `Sprint-59.md`
  (templates, shader helper, consolidation), `Sprint-84.md` (Buildroot/graphics refresh),
  `Sprint-104.md`–`Sprint-108.md` (SDL3 runtime, framework, bridge, porting).
- `playos-refdistro/scripts/gfx-capability-check.sh` + `tests/gfx_probe.c` — root/sandboxed
  device capability probe; `tests/raylib_gl43_probe.c` — raylib GL43 device probe;
  `scripts/export-sdk.sh`, `playos-tools/sdk/scripts/smoke.sh`,
  `playos-tools/sdk/scripts/validate-templates.sh`.
