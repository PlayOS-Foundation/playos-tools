# Standalone SDK quickstart (Sprint 92)

The release asset `playos-sdk-<version>-linux-x86_64.tar.xz` is a self-contained PlayOS
SDK: musl cross toolchain, `libplayos`, graphics/audio stack, raylib and SDL3 frameworks,
the `playos` CLI, templates, docs and smoke samples. It works without a PlayOS workspace
or Buildroot checkout.

## Download and extract

```sh
# Download the tarball and its .sha256 from the GitHub release (tag v<version> or dev-v<version>)
sha256sum -c playos-sdk-0.3.50-linux-x86_64.tar.xz.sha256
tar -xf playos-sdk-0.3.50-linux-x86_64.tar.xz
export PLAYOS_SDK="$PWD/playos-sdk-0.3.50-linux-x86_64/sdk"
export PATH="$PLAYOS_SDK/bin:$PATH"
```

Bucket layout (single canonical manifest at the bundle root):

```text
playos-sdk-<version>-linux-x86_64/
├── sdk/                    # PLAYOS_SDK points here (toolchain, libs, pkgconfig, CLI, ...)
├── templates/              # gl-wsi, raylib-game, sdl3-game, vulkan-wsi
├── docs/                   # all SDK docs + quickstart + licenses/ + THIRD_PARTY_NOTICES
├── samples/                # sdk-reference, gl-wsi-demo, vulkan-wsi-demo
├── sdk-manifest.json       # version/identity/inventory manifest (sdk-manifest-v1)
└── checksums.sha256        # SHA-256 of every regular bundle file
```

## Host prerequisites

Linux x86_64 with the usual host tools for the profiles you build (same list as the SDK
docs; `playos doctor` reports what is missing):

- CMake, `pkg-config`, a host C compiler (desktop profile), `tar`/`xz` (`sha256sum`)
- `meson` (>= 1.0) + `ninja` and `wayland-scanner` (`libwayland-bin`) for `sdl3-game`/`gl-wsi`
- `glslang-tools` (`glslangValidator`) for the Vulkan template
- host Mesa EGL/GLES/desktop GL, Vulkan, Wayland and ALSA development packages, plus
  `libdecor-0-dev`/`libxkbcommon-dev` for the desktop raylib profile.
  `playos-refdistro/scripts/setup-ubuntu.sh` installs the full set.

No `PLAYOS_TEMPLATES_DIR`, `PLAYOS_SAMPLES_DIR`, `PLAYOS_REFDISTRO` or workspace checkout is
needed for the commands below.

## Verify the bundle

```sh
playos doctor --verify-checksums     # manifest, SDK files, host tools, checksums.sha256
playos sdk info --json               # manifest + exported SDK versions
playos templates list
```

`doctor` reports `sdk_manifest` and `sdk_manifest_checksums` checks; a missing manifest is
informational outside bundles, while a corrupt/mismatched manifest or checksum mismatch
fails.

## Create, build and run

```sh
playos new raylib-game ~/playos-games/my-game
playos validate ~/playos-games/my-game
playos build  ~/playos-games/my-game --profile device     # musl bin/game
playos build  ~/playos-games/my-game --profile desktop    # host window
playos run    ~/playos-games/my-game --profile desktop
```

`sdl3-game` uses Meson and supports device/emulator only (no desktop profile); `gl-wsi`
supports `--variant gles3|gl46`; `raylib-game` supports `--variant es3|gl43`.

Bundle scripts can be used directly:

```sh
"$PLAYOS_SDK/scripts/validate-templates.sh"   # builds all four templates
"$PLAYOS_SDK/scripts/smoke.sh"                # samples (samples/ is auto-discovered)
```

## Manifest and version compatibility

`sdk-manifest.json` (`playos-spec/schemas/sdk-manifest-v1.json`) records the SDK/image
version (they match in v1), channel (`dev`/`prod`), `PLAYOS_API_VERSION`, `libplayos`
version, kernel/Mesa/raylib/SDL3/cglm versions, frameworks, templates, the constituent
source commits, and the bundle inventory. The SDK bundle is built from and compatible with
its originating image release; `PLAYOS_API_VERSION` is the hard ABI gate. The
compatibility table is in [`sdk.md`](sdk.md) § SDK/image compatibility.

## Limits

- Emulator runs need a separate `playos-refdistro` checkout / emulator image
  (`PLAYOS_REFDISTRO`); the emulator image is not bundled.
- Device deployment targets a **dev image** running `playos-devd` over SSH (Sprint 94):
  `playos deploy <project|.gpk> --host <ally>`, `playos run --profile device --host
  <ally>`, `playos logs <id> --profile device --host <ally>` (see [`sdk.md`](sdk.md)
  § Device deploy, run and log loop). On-device `.gpk`/store installation is not part of
  the SDK bundle; `.gpk` host packaging is in [`packaging.md`](packaging.md).
- More guides: [`sdk.md`](sdk.md), [`graphics.md`](graphics.md),
  [`sdl3-porting.md`](sdl3-porting.md), [`cloud-services.md`](cloud-services.md),
  [`packaging.md`](packaging.md).
