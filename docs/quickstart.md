# PlayOS SDK quickstart

This guide takes a new developer or agent from a clean Linux host to a built, packaged
PlayOS game. It works with either the standalone SDK bundle (no PlayOS workspace needed)
or a workspace-exported SDK (`playos-refdistro/scripts/export-sdk.sh output/ally`).

## 1. Get the SDK

### Option A: standalone release bundle

Release assets include `playos-sdk-<version>-linux-x86_64.tar.xz` and its `.sha256`
sidecar alongside the SDK manifest/checksums:

```sh
sha256sum -c playos-sdk-0.3.51-linux-x86_64.tar.xz.sha256
tar -xf playos-sdk-0.3.51-linux-x86_64.tar.xz
export PLAYOS_SDK="$PWD/playos-sdk-0.3.51-linux-x86_64/sdk"
export PATH="$PLAYOS_SDK/bin:$PATH"
```

Bundle layout:

```text
playos-sdk-<version>-linux-x86_64/
├── sdk/                    # PLAYOS_SDK points here (toolchain, libs, pkgconfig, CLI, ...)
├── templates/              # gl-wsi, raylib-game, raylib-2d-starter, raylib-recipe, cpp-game, sdl3-game, vulkan-wsi, rust-game, zig-game
├── docs/                   # all SDK docs + quickstart + licenses/ + THIRD_PARTY_NOTICES
├── samples/                # sdk-reference, gl-wsi-demo, vulkan-wsi-demo
├── sdk-manifest.json       # version/identity/inventory manifest (sdk-manifest-v1)
└── checksums.sha256        # SHA-256 of every regular bundle file
```

### Option B: workspace export

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
cd /path/to/playos-refdistro
scripts/export-sdk.sh output/ally
```

### Option C: install a release SDK bundle

```sh
playos sdk install 0.3.52           # dev-latest release + .sha256 sidecar
playos sdk install playos-sdk-0.3.52-linux-x86_64.tar.xz --sha256 <64-hex>
playos sdk use 0.3.52               # active cache (PLAYOS_SDK still overrides)
playos sdk list
playos sdk update                   # refresh from cwd lockfile/active
```

Installed bundles cache under `$XDG_CACHE_HOME/playos/sdk` (or `~/.cache/playos/sdk`) and are
verified before activation (SHA-256, safe extraction, manifest/checksum validation).
`playos sdk use --unset` returns to the launcher/workspace SDK.

Verify either SDK:

```sh
playos doctor --verify-checksums    # SDK+bundle checks and host prerequisites
playos sdk info --json              # manifest/version/API/frameworks/inventory
playos templates list               # canonical templates
```

Host prerequisites (Ubuntu/Debian): `pkg-config`, CMake, `meson` (>= 1.0) + `ninja`,
`wayland-scanner`/`wayland-protocols`, host Mesa EGL/GLES/GL/Vulkan/Wayland/ALSA dev
packages, `libdecor-0-dev`, `libxkbcommon-dev`, `glslang-tools`;
`playos-refdistro/scripts/setup-ubuntu.sh` installs them.

**Host matrix:** supported primary host is **Linux x86_64**; **WSL2 Ubuntu x86_64** is the
documented Windows workflow (use `~/` Linux paths, WSLg for desktop windows, LAN SSH to a dev
Ally). Native Windows/macOS host builds are unsupported and fail with `unsupported_host`
guidance; see `playos-spec/src/adr/ADR-0026-sdk-host-support-matrix.md`.
See [`troubleshooting.md`](troubleshooting.md) if `doctor` reports a missing tool.

**WSL2 + WSLg session (Sprint 135):** inside WSL2 Ubuntu x86_64, build the host dependency
stack (`playos-refdistro/scripts/build-host-deps.sh`), export the SDK so
`sdk/session/` exists (`playos-refdistro/scripts/export-sdk.sh`, or
`PLAYOS_EXPORT_SESSION=1`), then run the real PlayOS session on WSLg's
`WAYLAND_DISPLAY=wayland-0`:

```sh
playos build ~/playos-games/my-game --profile session
playos session ~/playos-games/my-game --no-build --launch --size 1280x720
```

`playos doctor` reports `session_runtime`/`session_display`. Keep project paths under
`~/` (not `/mnt/c`); WSLg uses software rendering and `/dev/input` is usually absent (no
controller/keyboard-pad input; see [`session.md`](session.md)).

## 2. Create and validate a project

The richer starter exercises lifecycle, controller input, atomic saves/cache, audio,
assets, fractional layout and optional frame telemetry. Nine canonical starters are
available: `gl-wsi`, `raylib-game`, `raylib-2d-starter`, `raylib-recipe` (data-driven
`game-recipe-v1` runtime with bundled packs), `cpp-game` (C++17 + Raylib), `sdl3-game`
(SDL3/Meson), `vulkan-wsi`, `rust-game` and `zig-game` (FFI templates with external
Cargo/Zig toolchains).

```sh
playos new raylib-2d-starter ~/playos-games/my-game
cd ~/playos-games/my-game
playos validate . --json
playos check . --json              # read-only game contract checks
playos asset check . --json        # assets/audio/shaders/locales (playos-asset-check-v1)
```

`playos new` also writes `AGENTS.md` (deterministic per-project agent orientation: command
loop, rules, docs) next to `playos.lock.json`; an existing file is preserved unless
`--force` is passed.

### Recipe project and procedural content (Sprint 138)

```sh
playos new raylib-recipe ~/playos-games/my-recipe --recipe star-shooter
cd ~/playos-games/my-recipe
playos check . --json                       # recipe.valid checks data/recipe.json
playos asset generate level --seed 7 --out data/recipe.json   # deterministic recipe
playos asset generate sprite --seed 7 --out assets/player.png
playos asset generate sfx --seed 7 --out assets/sfx.wav
playos build . --profile session
playos session . --no-build --launch --screenshot preview.png --json
```

Bundled packs are `arcade-dodge` (default), `star-shooter` and `brick-breaker`;
`playos templates list --json` exposes each template's `recipes` metadata. Generated
output is byte-identical per kind + seed and passes `playos asset check`; full schema,
runtime rules and generator formats are in [`recipes.md`](recipes.md).

For agents and automation, `playos context --json` returns one compact map of the SDK
(`playos-sdk-context-v1`: API, templates, commands, limits, docs, error catalogue),
`playos explain <code>` explains any error/check/finding code, and `playos mcp` serves the
same lifecycle as typed MCP tools over stdio. See [`agent-api.md`](agent-api.md).

Localization follows `assets/locales/<locale>.json` (flat string JSON, `en.json` is the
required baseline); see [`assets.md`](assets.md) for rules and caps.

`playos new` also writes `playos.lock.json` recording the SDK/image/API identity. If you edit
`manifest.json` intentionally, refresh it with `playos lock update .`. Lock mismatches are
reported by `validate`, `build`, `test` and `doctor --project .`; legacy projects without a
lock still work with a `lock_missing` warning.

Edit `manifest.json` to set your own `id` (reverse-DNS), `name`, `version`, `description`
and icon. Keep `assets/icon.png` (square PNG) and `bin/game` in the project when packaging.
The generated project README lists controls and build commands.

## 3. Build and run

```sh
# Device artifact (musl; shippable bin/game)
playos build . --profile device --json

# Desktop preview (needs DISPLAY or WAYLAND_DISPLAY)
playos build . --profile desktop --json
playos run . --profile desktop
# Real PlayOS UI on the host (Sprint 135) with automated preview capture (Sprint 137)
playos build . --profile session --json
playos session . --no-build --launch --screenshot preview.png --json
# SDL3 desktop builds resolve the SDK host SDL3 desktop framework (or host sdl3)

# Emulator (device musl build inside the minimal QEMU image)
playos build . --profile emulator --json
# Use PLAYOS_EMULATOR_IMAGE, PLAYOS_REFDISTRO, or a verified cached payload:
playos sdk fetch-emulator playos-emulator-0.3.52-linux-x86_64.tar.xz \
  --sha256 <64-hex> --version 0.3.52
playos run . --profile emulator

# Build a signed delta between two package versions (optional)
playos pkg delta --from my-game-1.0.0.gpk --to my-game-1.0.1.gpk \
  -o my-game-1.0.0-to-1.0.1.gpd --json
playos pkg verify-delta my-game-1.0.0-to-1.0.1.gpd --json

# Publish full + automatic deltas (store deltas.json + .gpd; or --no-delta / --delta-from old.gpk)
playos publish --store https://store.playos.dev --token "$TOKEN" my-game-1.0.1.gpk --json

# Validate + contract-check + build supported profiles in one command
playos test .
playos test . --report report.json          # deterministic playos-test-report-v1 report
playos test . --runtime --runtime-timeout 3 # optional bounded desktop startup probe
```

One source should build for all profiles; do not fork source. See
[`sdk.md`](sdk.md) for layout, pkg-config, variants (`--variant es3|gl43` for raylib
projects, `gles3|gl46` for `gl-wsi`) and exit codes.

### Run on a dev ROG Ally

Device deploy/run/log works only on a **dev** image running `playos-devd` over SSH:

```sh
playos deploy . --host <ally-ip>            # atomically install to /data/games/<id>
playos run . --profile device --host <ally-ip> --timeout 30
playos logs <game-id> --profile device --host <ally-ip> --lines 80
```

### Iterate with the developer workbench (Sprint 123)

```sh
# Watch sources, rebuild and relaunch on desktop, or deploy+launch on a dev Ally:
playos dev . --profile desktop --debounce-ms 300
playos dev . --profile device --host <ally-ip> --replace-running
playos dev . --profile device --host <ally-ip> --once --json

# Structured dev-device queries (same fields as devd + ok/command):
playos profile --host <ally-ip> --seconds 10 --out report.json --csv report.csv
playos bench --host <ally-ip> --duration-ms 2000 --target shell
playos crash --host <ally-ip> --lines 200

# Same operations through the playos-dev MCP server (stdio):
#   playos-dev --host <ally-ip> mcp   (dev_select/profile/bench/crash/log/deploy tools)
```

`--replace-running` replaces a running same-id game; use a physical controller or the
documented devd input path for UI testing. Production images have no devd/SSH; games
reach production devices through the PlayOS Store/`.gpk` flow.

## 4. Package and publish

```sh
# Build/stage bin/game + manifest.json + assets in the project, then:
playos pkg package . my-game.gpk --json
playos pkg verify my-game.gpk
playos pkg inspect my-game.gpk --files

# Hosted PlayOS Store release (publisher/admin Keycloak token; keep it secret):
playos publish --store https://store.playos.dev --token "$TOKEN" my-game.gpk --json
```

`.gpk` packaging is deterministic, signed with the dev key by default (or `--key`/
`PLAYOS_DEV_KEY`), and rejects missing/suspicious files. See
[`packaging.md`](packaging.md) for `.pkgignore`, signing keys, static stores and error
codes. On-device installation and catalog icons are handled by the PlayOS Store
worker/shell (S24/S119/S121).

## 5. Generate a CI workflow

```sh
playos ci init .                  # writes .github/workflows/playos-ci.yml
playos ci init . --sdk-version 0.3.51 --json
```

The generated workflow downloads and verifies the standalone SDK bundle, then runs
`playos doctor --verify-checksums`, `playos sdk info`, `validate`, `check`,
`test --report`, and a clean staged `pkg package`/`pkg verify` round-trip. Re-running is
idempotent; an existing non-generated workflow is refused unless `--force` is passed.
See [`ci.md`](ci.md) for the workflow contents and hosted publishing notes.

## 6. Where to go next

- [`cookbook.md`](cookbook.md) — lifecycle, input, saves, audio, assets/shaders, power/
  display, cloud, perf and packaging recipes with code.
- [`api-reference.md`](api-reference.md) — per-module `libplayos` reference.
- [`porting.md`](porting.md) — engine/C++/Rust/Zig/FFI and SDL3 guides.
- [`ci.md`](ci.md) — GitHub Actions workflow using the SDK bundle.
- [`agent-api.md`](agent-api.md) — agent surface: `context`, `explain`, `AGENTS.md`,
  `playos mcp` tools and `session --screenshot`.
- [`recipes.md`](recipes.md) — game recipes (`game-recipe-v1`) and `playos asset generate`.
- [`ci.md`](ci.md) — CI workflow and the `playos test --acceptance` verdict (Sprint 139).
- [`sdk.md`](sdk.md) — full workbench, MCP parity and emulator payload resolution.
- [`sdk.md`](sdk.md) — full SDK layout, pkg-config, shader compatibility, perf and ports.
- [`graphics.md`](graphics.md) / [`sdl3-porting.md`](sdl3-porting.md) — capability matrix
  and SDL3/Taisei playbook.
- [`cloud-services.md`](cloud-services.md) — local-first leaderboards/achievements.
- [`troubleshooting.md`](troubleshooting.md) — common failures and fixes.
- Full validation: `"$PLAYOS_SDK/scripts/validate-templates.sh"` and
  `"$PLAYOS_SDK/scripts/smoke.sh"` (exported SDK; manual/self-hosted);
  `sdk/scripts/check-ffi-starters.sh` compile-checks `rust-game`/`zig-game` when Cargo/Zig
  are installed and reports `PARKED` otherwise.
- Agent skill: `playos-skills/skills/playos/SKILL.md` + `references/`.

## Limits and environment notes

- `sdl3-game` uses Meson and supports device/desktop/emulator/session; desktop/session builds use the SDK
  host SDL3 desktop framework (`sdk/frameworks/sdl3/desktop`) or a host `sdl3` +
  `playos-sdl` installation.
- `rust-game`/`zig-game` need external `cargo`/`zig` toolchains; `playos build` reports
  `unsupported_build_system` and the starter scripts park when the toolchain is absent.
- Emulator runs need a separate `playos-refdistro` checkout/emulator image; it is not in
  the SDK bundle.
- Audio hardware may be absent under QEMU/CI; check `IsAudioDeviceReady()` and fall back
  gracefully. The current MVP has no general game network API; cloud services are
  local-first through `playos_cloud.h`.
- Do not commit generated SDK payloads (`sdk/toolchain`, `sdk/lib`, ...), `book/`, build
  directories, `*.gpk` or secrets.

## Licensing your game (Sprint 154)

Your game is yours: pick a license (for example `"license": "MIT"` in `manifest.json`,
or set it in the publisher console) and it is shown on the Store app page. The PlayOS SDK
and templates are MIT-licensed; see https://playos.dev/licenses.html and
`docs/THIRD_PARTY_NOTICES.md`.
