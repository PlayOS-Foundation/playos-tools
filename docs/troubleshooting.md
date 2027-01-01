# PlayOS SDK troubleshooting

Common SDK, profile, toolchain, display, device and packaging failures. For the short
table in the SDK guide see [`sdk.md`](sdk.md) § Troubleshooting; this page gives the
longer explanations and exact checks.

## Environment and SDK layout

| Symptom | Cause | Fix |
|---|---|---|
| `error: PLAYOS_SDK must point at the PlayOS SDK root` | `PLAYOS_SDK` not exported | `export PLAYOS_SDK=/path/to/playos-tools/sdk` (or extract the standalone bundle and point at its `sdk/`). |
| `templates directory not found` | SDK payload/templates checkout missing | run `playos-refdistro/scripts/export-sdk.sh output/ally` or set `PLAYOS_TEMPLATES_DIR`. |
| `playos doctor` reports missing host tools | Linux prerequisites absent | install `playos-refdistro/scripts/setup-ubuntu.sh` packages or use the standalone bundle prerequisites from [`quickstart.md`](quickstart.md). |
| Multiple `libplayos.so.0.x` / stale versions under `sdk/lib` | Exported payload not refreshed | re-run `scripts/export-sdk.sh output/<target>` (or `scripts/export-sdk-bundle.sh` for a bundle). |
| `sdk_manifest` FAIL in `doctor` | Bundle `sdk-manifest.json` invalid or values disagree with the extracted SDK | re-extract the archive and verify the `.sha256` sidecar; do not hand-edit generated payloads. |
| `sdk_manifest_checksums` FAIL | `checksums.sha256` missing/mismatched/extra files | re-extract the bundle; check disk/tar corruption. |
| Bytecode `__pycache__` directories appear in a clean bundle | Python bytecode written into the extracted SDK | run with `PLAYOS_SDK`/launcher behavior as documented; never commit generated caches. |

## Build and pkg-config

| Symptom | Cause | Fix |
|---|---|---|
| `pkg-config` cannot find `raylib-playos` / `sdl3` | SDK pkg-config not isolated | use `playos build`/`sdk/scripts/build-*.sh` (they set `PKG_CONFIG_LIBDIR=$SDK/pkgconfig` and framework `PKG_CONFIG_PATH`), or replicate that isolation. |
| Host `pkg-config` leaks `/usr` paths into a device binary | Buildroot `host/bin/pkg-config` or ambient pkg-config used | put host `/usr/bin/pkg-config` first for desktop; device scripts already isolate; check the `.pc` prefix resolves to `$PLAYOS_SDK`. |
| `cglm/types.h: No such file` / doubled paths | Buildroot host pkg-config injects a sysroot | use host `pkg-config` and the generated Meson cross file (no `sys_root` property). |
| `libSDL3.so.0` links to a host SDL3 | host pkg-config leaked into device build | use `build-device.sh`/Meson cross file; `smoke.sh` checks framework pkg-config isolation. |
| `glslangValidator not found` | Vulkan SPIR-V compiler missing on host | `apt install glslang-tools` or set `PLAYOS_SPIRV_COMPILER=/path/to/glslangValidator` (or `glslc`). No shader compiler ships in the image. |
| Device binary fails with `not found` | Built with glibc host compiler | rebuild with `playos build --profile device`/`build-device.sh`; `file bin/game` must show `ld-musl-x86_64.so.1`. |
| `so.0` symbol not found on device | Binary linked a stale `libplayos` or wrong variant | rebuild against current SDK; check `playos sdk info` shows `libplayos` 0.13.0/API 1 and re-export if needed. |
| `SDLPROFILE`/SDL desktop errors | `sdl3-game` has no desktop profile | use `--profile device` or `--profile emulator`; desktop profile is CMake/raylib/raw-GL only (see `graphics.md`). |
| Meson configure fails (`meson` too old) | system Meson older than required | install current Meson (`>=1.0`; `>=1.10` for Taisei) or use Buildroot host Meson in a workspace. |
| `wayland-scanner` fails parsing protocol XML | host scanner too old for wayland-protocols | use a matching scanner (Buildroot host `wayland-scanner` in workspace builds). |
| LTO archive warning `plugin needed to handle lto object` | old SDK export missing LTO bfd plugin | re-export SDK; `smoke.sh` asserts the plugin. |

## Runtime / profile behavior

| Symptom | Cause | Fix |
|---|---|---|
| `no display available for the desktop profile` | `DISPLAY`/`WAYLAND_DISPLAY` unset | run desktop in a graphical session (or `xvfb-run` for a bounded smoke); build/test works headless. |
| Window never opens / exits immediately | Missing assets or raylib init failure | check stderr/log; verify working directory is the project/game dir so relative `assets/...` paths resolve; check `IsWindowReady()`. |
| No controller input on desktop | Desktop shim has no real evdev controller | expected on desktop; use device/emulator or test input paths with a dev fixture. |
| Audio warning / silence under QEMU or CI | No audio device (`IsAudioDeviceReady()` false) | expected; game must render and log fallback; do not block on audio init. |
| OSK/touch calls report unsupported | Desktop shim or missing PlayOS Wayland backend | expected off-device; PlayOS overlay OSK requires the compositor/overlay on device. |
| Game hangs with backgrounded CPU heat | Busy loop ignoring lifecycle | poll `playos_lifecycle_poll`/`wait`; `WaitTime` while backgrounded; pause audio; see cookbook lifecycle recipe. |
| Saves do not appear | Wrote to install dir or constructed `/data` path | use `playos_storage_get_saves_path()` and atomic writes; saves are per-profile. |
| Cloud calls return `-ENOTSUP`/offline | Desktop/unlinked account transport or offline | expected local-first behavior; local bests/unlocks still record; test on linked device for live sync. |
| `PLAYOS_METRICS=1` produces no PERF lines | `playos_perf.h` not compiled in/enabled, or no rendered frames | define `PLAYOS_PERF_IMPLEMENTATION` in one TU, add `PLAYOS_HAVE_PERF` include path, call `playos_perf_frame` per rendered frame, check stderr. |

## Desktop-hosted session (Sprint 135)

See [`session.md`](session.md) for the full session guide.

| Symptom | Cause | Fix |
|---|---|---|
| `no_wayland_display` | parent `WAYLAND_DISPLAY` unset | run from a Wayland desktop/WSLg or start a headless Weston (`XDG_RUNTIME_DIR=… weston --backend=headless-backend.so`). |
| `session_runtime_missing` | `sdk/session` payload not built | run `playos-refdistro/scripts/build-host-session.sh` (needs `/opt/playos-deps` from `build-host-deps.sh`); `export-sdk.sh` skips it without host deps. |
| `compositor_start_failed` | nested Wayland backend could not start | read `$PLAYOS_SESSION_ROOT/data/log/compositor.log`; check host Mesa/EGL and wayland deps; WSLg/Mesa d3d12 may need a real Linux desktop. |
| `NO gamepad found` in shell log | no readable `/dev/input/event*` gamepad | add the user to the `input` group or attach a gamepad; there is no keyboard forwarding (uinput pad helper parked). |
| Store shows `No store sources configured`; Network `Offline` | expected in a session | no store worker/network daemon runs; device-only requests return typed `unsupported`. |
| Rust/Zig project `unsupported_profile` for session | external Cargo/Zig toolchains | use `--profile desktop` or `--profile device`. |
| Game still runs the old binary after editing | session stages `build-session/` | rebuild with `playos build --profile session` (or use `playos dev --profile session`). |

## Agent surface (Sprint 137)

| Symptom | Cause | Fix |
|---|---|---|
| `unknown_code` from `playos explain` | code not in the catalogue | list codes from `playos context --json` (`error_codes`); codes drift-tested against `codes.py`. |
| `templates_missing` from `playos context --template` | templates directory not resolved | export the SDK or set `PLAYOS_TEMPLATES_DIR`. |
| `agents_write_failed` from `playos new` | project directory not writable | fix permissions; pass `--force` only when overwriting an existing `AGENTS.md` is intended. |
| `shell_not_ready` from `session --screenshot` | shell process exited/not running | check `data/log/shell.log`; rerun the session. |
| `game_start_timeout` | `--launch` game did not start before `--screenshot-timeout` | inspect `data/log/game-*-stderr.log`; increase `--screenshot-timeout`. |
| `screenshot_timeout` | shell did not write a PNG in time | increase `--screenshot-timeout`; check compositor/screencopy support in `compositor.log`. |
| `screenshot_failed` | shell exited, logged `screenshot -> ... (ok=0)` or wrote an invalid PNG | read `shell.log`/`compositor.log`; verify the output directory is writable. |
| MCP tool returns `isError: true` with `usage` / `unknown_tool` | arguments do not match the strict tool schema | call `tools/list` and check required fields/`additionalProperties`. |
| MCP `timeout` | long-running tool exceeded `timeout_s` | raise `timeout_s` (max 3600) or fix the build/session failure reported in the error. |
| `recipe.valid` fail | `data/recipe.json` malformed/out of bounds/unknown behavior/path escape/missing asset | inspect the `recipe.valid` evidence errors or run `playos check <dir> --json`; see [`recipes.md`](recipes.md). |
| `unknown_recipe` | `playos new --recipe` id not bundled for the template | run `playos templates list --json` and use a listed recipe id (`arcade-dodge`, `star-shooter`, `brick-breaker`). |
| `recipe_invalid` | bundled recipe pack failed validation at scaffold time | re-export the SDK/templates checkout; fix the pack and re-run `playos check`. |
| `unknown_asset_kind` | `playos asset generate` kind not supported | use `palette`, `icon`, `sprite`, `sfx`, `music` or `level`. |
| `asset_write_failed` | generator output path is a directory/symlink or not writable | pass a regular file path; parent directories are created automatically. |
| Recipe game exits immediately / logs `invalid recipe` | missing or invalid `data/recipe.json` in the staged game dir | run `playos check` on the project; rebuild/restage with `playos session` (staging copies `data/`). |
| `playos test --acceptance` exits 1 with `tiers.acceptance: fail` | a required acceptance step failed (static, asset, build:session, session_smoke, screenshot, package_verify) | inspect the failing step `message`/`evidence` in `--json` or the report; run `playos explain <code>`; `--keep` preserves temp artifacts for inspection. |
| `session_smoke`/`screenshot` `parked` with `completed:false` | no `WAYLAND_DISPLAY` and `weston` not on PATH | install Weston or run on a Wayland host; pass `--require-session` if parking should fail the run. |
| `session_smoke` fail `timed out waiting for GameStarted` | game crashed or never committed a first frame within `--acceptance-timeout` | check the game log excerpt/session log; fix first-frame/lifecycle; increase `--acceptance-timeout` only if startup is legitimately slow. |
| `screenshot` fail `not a valid PNG` / `too small` / dimension mismatch | screenshot capture failed or expected size changed | verify the session display/size; S137 screenshot validation requires PNG signature/IHDR and ≥1 KiB. |
| `package_verify` fail | manifest executable missing or packaging rules rejected the project | stage the built executable or fix `manifest.json`/assets; acceptance packages a temp copy and copies the session artifact when `bin/game` is absent. |
| `acceptance_timeout` / step `timeout` | build or session exceeded `--acceptance-timeout` | raise `--acceptance-timeout`; child process groups are killed on timeout. |

## Device deploy / devd

| Symptom | Cause | Fix |
|---|---|---|
| `not_a_dev_device` | devd older than S94 or production image (no devd) | use a dev image built from current pins; `playos-dev doctor`/`status` must advertise `games_deploy`. |
| `device_unreachable` / `device_unauthorized` | SSH tunnel/per-boot token failure | check the Ally is on a dev image and `ssh root@<ally>` works; omit `--token` to fetch fresh token via SSH. |
| `game_running` | Same-id game already running | close it or pass `--replace-running` to `playos run`/`deploy`. |
| `arch_mismatch` | Package/binary is not x86_64 or wrong arch | build for the target architecture; check `manifest.architecture` and binary format. |
| Screenshots/input fail after hot-swap | Shell restarted without virtual input attached | reattach `playos-dev input attach` (or use physical controller); clean up `/data/config/shell-debug-screen` afterwards. |
| Logs missing | Game did not log to stderr or wrong id | use `playos logs <id> --profile device`; ensure `PLAYOS_LOG_I`/`fprintf(stderr)` output and check `/data/log/game-<id>-stderr.log`. |

## Manifest, packaging and publishing

| Symptom | Cause | Fix |
|---|---|---|
| `manifest executable not found in project files` | `bin/game` not built/staged in project before packaging | build and copy `bin/game` into the project (or stage a clean package directory) before `playos pkg package`. |
| `manifest icon not found`/`icon_missing` | icon path absent or excluded | include `assets/icon.png`, keep it outside dotfiles/`.pkgignore`. |
| `api_version N is greater than SDK PLAYOS_API_VERSION` | manifest targets newer API | set `api_version` to `1` (or the SDK's supported version). |
| `invalid_signature` | Package signed with different dev key or tampered | verify with `--key <pub>` matching the package signer, or package with the repo dev key; never use production keys in tests. |
| `package_conflict` | Same app id/version already published with different bytes | bump `manifest.version`; versions are immutable. |
| `unauthorized` / `forbidden_publisher` | Missing/expired token or missing publisher/admin role | supply a fresh Keycloak access token for a publisher account; check role/realm. |
| `payload_too_large` | Package exceeds hosted store limit | reduce size or ask the store operator to raise the server upload limit. |
| `store_error` | Hosted store unreachable/5xx | check URL/network and retry; inspect HTTP status in the error message. |
| `unsupported_store_url` | Non-http(s) URL passed to hosted publish | use `https://...` for hosted store or a local directory for static store v1. |
| `.gpk` accidentally committed | `.gitignore` missing/existing package | remove it; `.gitignore` should cover `*.gpk`, `store.key.sec`, `store.key.pub`; never commit keys. |

## Where to look next

- [`cookbook.md`](cookbook.md) — correct task patterns.
- [`api-reference.md`](api-reference.md) — symbol/return semantics.
- [`sdk.md`](sdk.md) — CLI, profiles, compatibility matrix and full command reference.
- [`packaging.md`](packaging.md) — `.gpk`/store contracts and error codes.
- [`agent-api.md`](agent-api.md) — `context`, `explain`, `AGENTS.md`, `playos mcp` and
  `session --screenshot` contracts.
- [`recipes.md`](recipes.md) — `game-recipe-v1`, `recipe.valid` and `playos asset generate`.
- `playos-memorymap/08-gotchas.md` (`G-###`) — workspace-level traps (device/shell/host).
- On device: `/data/log/game-<id>-stderr.log`, `playos-dev logs`, `playos-dev crashes` and
  `playos-dev doctor`. Record exact image/commit hashes and log lines as evidence.
