# PlayOS SDK

The SDK lets third-party developers build PlayOS games, demos and programs without the
Buildroot tree. Since Sprint 57 it is layered:

- **Platform Core** — the musl cross toolchain, the frozen `libplayos` public API
  (`PLAYOS_API_VERSION 1`), the system graphics/audio development stack (Wayland, EGL,
  GLES, desktop GL/GLVND, Vulkan, ALSA) with headers, link inputs and `pkg-config`, the
  `wayland-protocols` XML, CMake support and the build scripts.
- **Optional frameworks** — engines layered on top of Core. Raylib 6.0 with the
  `PLATFORM_PLAYOS` backend lives under `frameworks/raylib/`, shipped in two variants:
  GLES 3.0 (default) and desktop OpenGL 4.3 core. The SDL3 3.4.20 framework lives under
  `frameworks/sdl3/` with its runtime dependency closure (FreeType, libpng, libwebp,
  libsharpyuv, zstd, opus/opusfile/ogg, libunibreak, zlib) and header-only cglm 0.9.7.
  A project that does not use raylib or SDL3 never sees those frameworks.

The SDK is the `playos-tools/sdk/` directory; `PLAYOS_SDK` points at it.

## Cloud services

Leaderboards and achievements (PlayOSUniverse P4/P5) are documented in
[cloud-services.md](cloud-services.md): manifest definitions, local-first
`playos_cloud.h` calls, offline queue files and the trusted-shell helpers.

## Quick reference

All commands assume `export PLAYOS_SDK=/path/to/playos-tools/sdk`. Last verified
2026-12-28 against the S84+ stack (see the compatibility table below).

| Task | Command |
|---|---|
| Generate/refresh the SDK | `cd playos-refdistro && scripts/export-sdk.sh output/ally` |
| List templates | `"$PLAYOS_SDK/bin/playos" templates list --json` |
| Create a recipe project | `"$PLAYOS_SDK/bin/playos" new raylib-recipe my-game --recipe star-shooter` |
| Generate a procedural asset | `"$PLAYOS_SDK/bin/playos" asset generate sprite --seed 7 --out assets/player.png` |
| Orient an agent (SDK/API/limits map) | `"$PLAYOS_SDK/bin/playos" context --json` |
| Explain an error/check/finding code | `"$PLAYOS_SDK/bin/playos" explain <code> --json` |
| Run the SDK MCP server (stdio JSON-RPC) | `"$PLAYOS_SDK/bin/playos" mcp` |
| Create a project | `"$PLAYOS_SDK/bin/playos" new raylib-2d-starter my-game` |
| Validate a project | `"$PLAYOS_SDK/bin/playos" validate my-game --json` |
| Contract checks (read-only) | `"$PLAYOS_SDK/bin/playos" check my-game --json` |
| Validate assets/audio/shaders/locales | `"$PLAYOS_SDK/bin/playos" asset check my-game --json` |
| Install/activate a standalone SDK | `"$PLAYOS_SDK/bin/playos" sdk install 0.3.52` / `sdk use 0.3.52` |
| Refresh the project lockfile | `"$PLAYOS_SDK/bin/playos" lock update my-game` |
| Build for a profile | `"$PLAYOS_SDK/bin/playos" build my-game --profile device` (or `desktop`, `emulator`, `session`) |
| Run desktop / emulator / session | `"$PLAYOS_SDK/bin/playos" run my-game --profile desktop` / `session` |
| Start the desktop-hosted PlayOS session | `"$PLAYOS_SDK/bin/playos" session my-game --launch` |
| Capture a session screenshot and stop | `"$PLAYOS_SDK/bin/playos" session my-game --no-build --launch --screenshot preview.png --json` |
| Test (validate + check + build) | `"$PLAYOS_SDK/bin/playos" test my-game --report report.json` |
| Acceptance verdict (S139) | `"$PLAYOS_SDK/bin/playos" test my-game --acceptance --screenshot preview.png --report report.json --json` |
| Generate CI workflow | `"$PLAYOS_SDK/bin/playos" ci init my-game` |
| Watch / iterate (desktop, session or dev device) | `"$PLAYOS_SDK/bin/playos" dev my-game --profile desktop` / `--profile session` / `--profile device --host <ally-ip>` |
| Profile / bench / crash a dev device | `"$PLAYOS_SDK/bin/playos" profile --host <ally-ip>` / `bench` / `crash` |
| Check SDK/host health | `"$PLAYOS_SDK/bin/playos" doctor --json` |
| SDK info | `"$PLAYOS_SDK/bin/playos" sdk info --json` |
| Fetch an emulator payload | `"$PLAYOS_SDK/bin/playos" sdk fetch-emulator <url|path> --sha256 HEX` |
| Build a `.gpk` package | `"$PLAYOS_SDK/bin/playos" pkg package my-game my-game.gpk` |
| Verify / inspect a `.gpk` | `"$PLAYOS_SDK/bin/playos" pkg verify my-game.gpk` / `pkg inspect my-game.gpk` |
| Create/verify a static store | `"$PLAYOS_SDK/bin/playos" store init my-store` / `store verify my-store` |
| Publish to a v1 store | `"$PLAYOS_SDK/bin/playos" publish --store my-store my-game.gpk` |
| Publish to a hosted API-first store (Sprint 117) | `"$PLAYOS_SDK/bin/playos" publish --store https://store.playos.dev --token "$TOKEN" my-game.gpk --json` |
| Build a device (musl) binary | `"$PLAYOS_SDK/scripts/build-device.sh" my-game` |
| Build a desktop (host) binary | `"$PLAYOS_SDK/scripts/build-desktop.sh" my-game` |
| Build a session (host, real PlayOS UI) binary | `"$PLAYOS_SDK/scripts/build-session.sh" my-game` |
| Build and boot in QEMU | `"$PLAYOS_SDK/scripts/build-emulator.sh" my-game` |
| Validate one manifest | `python3 "$PLAYOS_SDK/scripts/validate-manifest.py" my-game/manifest.json my-game` |
| Validate all nine templates | `"$PLAYOS_SDK/scripts/validate-templates.sh"` |
| Full exported-SDK smoke | `"$PLAYOS_SDK/scripts/smoke.sh"` |
| `playos_sdl` host tests | `"$PLAYOS_SDK/scripts/test-playos-sdl.sh"` |
| CLI host tests | `python3 -m unittest discover -s sdk/tests` (from `playos-tools`) |
| Doc/path/skill truth check | `tools/check-sdk-docs.sh` (from `playos-tools`) |
| Standalone bundle quickstart | [`quickstart.md`](quickstart.md) |
| Task recipes / API reference | [`cookbook.md`](cookbook.md) / [`api-reference.md`](api-reference.md) |
| Assets, audio, shaders and localization | [`assets.md`](assets.md) |
| Desktop-hosted PlayOS session | [`session.md`](session.md) |
| Agent surface (context, explain, MCP, AGENTS.md, screenshot) | [`agent-api.md`](agent-api.md) |
| Game recipes and procedural content kit | [`recipes.md`](recipes.md) |
| CI workflow / troubleshooting / porting | [`ci.md`](ci.md) / [`troubleshooting.md`](troubleshooting.md) / [`porting.md`](porting.md) |
| Start a new project manually | copy `playos-tools/templates/<gl-wsi\|vulkan-wsi\|raylib-game\|raylib-2d-starter\|raylib-recipe\|cpp-game\|sdl3-game\|rust-game\|zig-game>` |

Implemented today: the unified `playos` CLI (Sprint 91), `.gpk` packaging and static store
v1 tooling (Sprint 93), the standalone versioned SDK bundle (Sprint 92), the device
deploy/run/log loop (Sprint 94), hosted publishing (Sprint 117), game contract checks,
test reports and CI workflow generation (Sprint 122), the developer workbench (`dev`,
`profile`/`bench`/`crash`, emulator fetch and MCP parity, Sprint 123), project lockfile,
verified SDK manager/cache and the Linux/WSL2 host matrix (Sprint 128), the Raylib and SDL3
starter expansion (Sprint 129), the commands above, the nine templates, the richer
`raylib-2d-starter`, the desktop-hosted PlayOS session (`playos session`, `session`
profile, Sprint 135), asset/content validation (`playos asset check`, Sprint 130),
cookbook/API-reference/troubleshooting/CI/porting docs (Sprint 95),
and the engine-agnostic SDK scripts. The on-device Store client/worker and Shell Store
screens are S24/S119/S121; cloud runtime/saves/definitions are S125/S127/S134/S136.
Only the optional SDK follow-up S131 (crash diagnostics) remains in
`playos-spec/src/sprints/roadmap.md`; it is **not yet available** — do not document it
as existing. The S20 native media/browser assessment is **parked**
(2027-01-01; PlayOS-native browser app embedding WPE WebKit, foundation BF-1…BF-8 in
`playos-spec/src/sprints/Sprint-20.md`; no browser is shipped). See
[`../README.md`](../README.md) and [`quickstart.md`](quickstart.md).

## playos CLI (Sprint 91)

`$PLAYOS_SDK/bin/playos` is a stdlib-only Python 3 CLI. If `PLAYOS_SDK` is unset it resolves
the SDK root from its own location (`sdk/bin/playos` → `sdk/`), so `--help`, `templates list`,
`new`, `validate` and `sdk info` work in a repo checkout without an exported SDK.

| Command | Purpose |
|---|---|
| `playos --version` | print the CLI version |
| `playos sdk info [--json]` | SDK root/source (`PLAYOS_SDK`, active `sdk_manager` cache, or launcher), export state, `PLAYOS_API_VERSION`, `libplayos` version, templates dir, profiles |
| `playos sdk fetch-emulator <url\|path> --sha256 HEX [--version V] [--force] [--json]` | download/verify/safely extract an emulator payload archive into the cache (Sprint 123; see below) |
| `playos sdk install <version\|bundle-path\|url> [--url URL] [--sha256 HEX] [--channel dev\|prod] [--force] [--json]` | download/verify/install a standalone SDK bundle into `$XDG_CACHE_HOME/playos/sdk` (or `~/.cache/playos/sdk`); checksum required (`--sha256` or `.sha256` sidecar), safe bounded extraction, manifest+checksums verified, version conflict refused unless `--force` (Sprint 128) |
| `playos sdk use <version\|--unset> [--json]` | activate an installed SDK version (`<cache>/current`); resolution order is `PLAYOS_SDK` > active cache > launcher |
| `playos sdk update [<version\|bundle-path>] [--url URL] [--sha256 HEX] [--channel dev\|prod] [--force] [--json]` | force-refresh an SDK version (argument, active version, or cwd lockfile); preserves the active selection |
| `playos sdk list [--json]` | list installed SDK versions, cache dir, active version, sha/source and validity |
| `playos lock update [dir] [--sdk-sha256 HEX] [--json]` | write/refresh `playos.lock.json` atomically from the active SDK/manifest (unknown keys preserved; reports `changed`) |
| `playos templates list [--json]` | template ids, descriptions, variants, profiles, required files and bundled `recipes` metadata (`[{id,title,genre}]`, empty for non-recipe templates) |
| `playos new <template> <dir> [--id ID] [--name NAME] [--version VER] [--description TEXT] [--recipe PACK] [--force] [--json]` | copy a canonical template, substitute manifest identity/README id+name, validate the result, write `playos.lock.json` and a deterministic per-project `AGENTS.md` (preserved unless `--force`; Sprint 137); for `raylib-recipe` install the selected/ default (`arcade-dodge`) pack to `data/recipe.json`, validate it and remove the template `recipes/` dir; `--json` adds `recipe`/`recipe_path`; unknown pack exits 2 `unknown_recipe`; refuses a non-empty target unless `--force`; default id = target directory name |
| `playos validate [dir] [--installed] [--json]` | validate `manifest.json` (bundled `game-manifest-v1` schema: required fields, types, safe id, relative paths, icon existence, cloud arrays, `api_version` ≤ SDK `PLAYOS_API_VERSION`); `--installed` also checks id == directory name and the payload executable |
| `playos build [dir] --profile device\|desktop\|emulator\|session [--variant V] [--build-dir DIR] [--json] [-- cmake args]` | delegate to `sdk/scripts/build-{device,desktop,session}.sh` with an explicit build dir; report artifact, ABI (`musl`/`glibc`), warnings; `emulator` is build-only (no QEMU boot); `session` builds the host PlayOS-UI profile (Rust/Zig return `unsupported_profile`) |
| `playos session [dir] [--size WxH] [--no-overlay] [--overlay PATH] [--launch] [--timeout S] [--screenshot FILE] [--screenshot-timeout S] [--build\|--no-build] [--json]` | start the desktop-hosted PlayOS session: `playos-session` + nested `playos-compositor` (`WAYLAND_DISPLAY` parent required; `WLR_WL_OUTPUTS=PlayOS:WxH`) + `playos-shell` + overlay; stages the project under `$PLAYOS_SESSION_ROOT/data/games/<id>`; `--launch` sends `LaunchGame`; `--screenshot FILE` captures a PNG via the shell `SIGUSR1` screencopy path then stops and adds a `screenshot` metadata object to the JSON (Sprint 137); JSON reports roots, size, pids and exit codes (Sprint 135; see `session.md`, `agent-api.md`) |
| `playos run [dir] --profile desktop\|emulator\|device\|session [--build\|--no-build] [--timeout S] [--lines N] [--host HOST] [--replace-running] [--display MODE] [--gamepad DEV] [--keep] [--json]` | desktop runs the built binary from the project cwd (needs a display); session starts the desktop-hosted PlayOS session with the staged game; emulator stages `game-payload` and delegates to `emulator-run.sh` (resolves `PLAYOS_EMULATOR_IMAGE` → `PLAYOS_REFDISTRO` → cached fetch payload → sibling refdistro); device builds/deploys to a dev device, launches via devd and follows logs for `--timeout` seconds (`0` = return after launch) |
| `playos deploy <project\|file.gpk> [--host HOST] [--direct --port P] [--token T] [--key PUB] [--build\|--no-build] [--variant V] [--build-dir DIR] [--replace-running] [--json]` | dev image only: stage the project (or verify + extract a `.gpk`) into a ustar, push `game_tar`, call devd `games_deploy` (atomic `/data/games/<id>` install); SSH tunnel + per-boot token by default |
| `playos logs <id> --profile device [--lines N] [--follow] [--level L] [--grep TEXT] [--since-boot] [--host HOST] [--json]` | show or follow a game's log (`/data/log/game-<id>-stderr.log` via devd `logs`); `--follow` streams lines until Ctrl-C |
| `playos dev [dir] --profile desktop\|session\|device [--variant V] [--build-dir DIR] [--debounce-ms MS] [--once] [--max-builds N] [--host HOST] [--replace-running] [--json]` | watch-validate-build-run loop (Sprint 123): polls project files (ignores `.git`, `build*`, `dist`, `out`, `cmake-build*`, `__pycache__`, `*.pyc`, `*.gpk`, `.playos-*`), debounces changes (default 300 ms), builds once per quiet period and relaunches desktop, restarts the hosted session, or deploy/launch on a dev device (`--replace-running` is explicit); Ctrl-C stops cleanly; `--json` emits one final object with `iterations[]` |
| `playos profile [--seconds S] [--target T]... [--label L] [--out FILE] [--csv FILE] [--host HOST] [--json]` | dev device only: capture a cross-role profile through devd `profile`; targets `shell\|game\|overlay\|game:<id>` (default all), seconds 1–300 (default 10), returns devd fields verbatim plus `ok`/`command`, optional report downloads |
| `playos bench [--duration-ms N] [--target T] [--host HOST] [--json]` | dev device only: devd `bench` over a bounded window (default 2000 ms/shell); returns devd fields plus `ok`/`command` |
| `playos crash [--lines N] [--host HOST] [--json]` | dev device only: devd `crashes` triage (dmesg 10–500 lines, default 200; coredumps; service log context); returns devd fields plus `ok`/`command` |
| `playos check [dir] [--report FILE] [--json]` | read-only game contract checks (Sprint 122/138): manifest, assets, executable/build-system rule, safe paths, package hygiene, secrets, forbidden runtime access, SDK API compatibility, recipe.valid (optional `data/recipe.json`); exit `1` only on error-severity failures (`warning` never fails) |
| `playos asset check [dir] [--report FILE] [--json]` | read-only content validation (Sprint 130): `playos-asset-check-v1` findings (stable IDs/severities) for manifest icon/PNG/JPEG headers, audio headers (`.wav/.ogg/.mp3/.flac`), static shader/SPIR-V checks, and the `assets/locales/<locale>.json` convention (`en.json` baseline, key parity); stdlib-only, no external tools; exit `1` on error findings; see [`assets.md`](assets.md) |
| `playos asset generate <kind> --seed N --out PATH [--json]` | deterministic stdlib procedural generators (Sprint 138): kinds `palette`, `icon`, `sprite`, `sfx`, `music`, `level`; same kind+seed = byte-identical output (documented LCG PRNG, stored-deflate PNG, 16-bit PCM WAV); `--json` returns `playos-asset-generate-v1`; `level` emits a complete `game-recipe-v1` JSON; unknown kind exits 2 `unknown_asset_kind`, write errors exit 1 `asset_write_failed`; see [`recipes.md`](recipes.md) |
| `playos context [--format json\|markdown] [--template TEMPLATE] [--json]` | emit the compact deterministic `playos-sdk-context-v1` SDK/API/template/limits/docs map for agents (default markdown; `--json` = `--format json`; bounded to 96 KiB; Sprint 137; see [`agent-api.md`](agent-api.md)) |
| `playos explain <code> [--json]` | explain a stable CLI error, `playos check` ID or `playos asset check` finding (`playos-explain-v1`: kind, summary, hint, doc, cli_commands); unknown code exits 2 with `unknown_code`; Sprint 137 |
| `playos mcp` | run the stdlib-only stdio MCP server (JSON-RPC 2.0, protocol `2024-11-05`, 17 bounded `sdk_*` tools; long builds/sessions run in a child process group with `timeout_s` killed on timeout; no deploy/publish/auth tools); Sprint 137 |
| `playos test [dir] [--variant V] [--profile P]... [--report FILE] [--runtime] [--runtime-timeout S] [--json]` | run `check` then build the supported profiles (default: device + desktop; `--profile session` builds the session profile) and report `static`/`build`/`host`/`device` tiers; `--report` writes `playos-test-report-v1`; `--runtime` runs an opt-in bounded desktop probe (timeout pass, missing display `parked`); legacy `manifest`/`profiles_tested`/`results` fields are preserved |
| `playos test [dir] --acceptance [--acceptance-timeout S] [--screenshot FILE\|--screenshot-dir DIR] [--require-session] [--keep] [--report FILE] [--json]` | generated-game acceptance tier (Sprint 139): deterministic `playos-acceptance-v1` steps `validate`, `check`, `asset_check`, `build:session`, `session_smoke`, `screenshot`, `package_verify`, optional parked `host_profile`; private headless Weston when no `WAYLAND_DISPLAY`/`weston`, honest `parked`/`completed:false` (failed with `--require-session`); PNG signature/IHDR/1 KiB checks; temp `.gpk` package+verify; adds `acceptance` and `tiers.acceptance` (`pass\|fail\|parked`) to the test report; default profile builds skipped unless `--profile` is passed; errors/timeouts bounded by `--acceptance-timeout` (default 60s); see [`ci.md`](ci.md) and `playos-spec/src/testing.md` |
| `playos ci init [dir] [--provider github] [--sdk-version VERSION] [--force] [--json]` | write a working GitHub Actions workflow at `.github/workflows/playos-ci.yml` (doctor/sdk info/validate/check/test/package verify with SDK-bundle download); idempotent, refuses non-generated files unless `--force`, contains no secrets |
| `playos doctor [--project DIR] [--verify-checksums] [--json]` | read-only SDK + host prerequisite checks (host platform/Python, toolchain, pkg-config isolation, templates, CMake, Meson/ninja, wayland-scanner, glslangValidator, host dev libs, `sdl3_desktop`, `session_runtime`/`session_display`, refdistro/emulator image); `--project` adds `project_lock` compatibility |

**Template/profile matrix:** device = all nine templates (`gl-wsi`, `raylib-game`,
`raylib-2d-starter`, `raylib-recipe`, `cpp-game`, `sdl3-game`, `vulkan-wsi`,
`rust-game`, `zig-game`);
desktop = all except the external-toolchain Rust/Zig starters (`gl-wsi`, `raylib-game`,
`raylib-2d-starter`, `cpp-game`, `vulkan-wsi` via CMake; `sdl3-game` via Meson with the
host SDL3 desktop framework); session = the same set as desktop against the host session
runtime payload (`sdk/session`: real compositor/shell/overlay + host libplayos/raylib),
`gl-wsi`/`vulkan-wsi` using host WSI pkg-config, `sdl3-game` using the host SDL3 desktop
framework; `raylib-recipe` is a data-driven C99 runtime over `game-recipe-v1`
(`data/recipe.json`) with three bundled recipe packs and shared assets; emulator build =
all CMake/Meson templates (device build),
emulator run needs `PLAYOS_EMULATOR_IMAGE`, a `PLAYOS_REFDISTRO` checkout, or a cached
payload from `playos sdk fetch-emulator`. `rust-game`/`zig-game` build with external
`cargo`/`zig`; `playos build`/`test` report `unsupported_build_system` for them, and
`--profile session` reports `unsupported_profile` for them.

**Variants:** `--variant` maps to CMake arguments validated against the project's
`CMakeLists.txt` — `es3`/`gl43` → `-DPLAYOS_RAYLIB_VARIANT=…` (raylib-game,
raylib-2d-starter and cpp-game), `gles3`/`gl46` → `-DPLAYOS_GL_API=…` (gl-wsi);
`vulkan-wsi` and `sdl3-game` have no variant.
Unsupported variants/profiles exit 2.

**Machine contract:** every command accepts `--json`; when passed, exactly one JSON object
is written to stdout for success **and** failure (`{"ok": true, ...}` or
`{"ok": false, "error": {"code", "message", "hint?"}, "errors": [...]}`); diagnostics and
delegated build/runner logs go to stderr (or a bounded `log_tail` field). Exit codes:
`0` success; `2` usage/invalid arguments/unknown template/unsupported profile or variant;
`1` validation/build/runtime/environment/doctor failure. Packaging/store commands use
additional command-specific codes per the spec: `pkg package` `2` invalid manifest, `3`
packaging error, `4` signing error; `pkg verify` `1` verification failure; `store *`/`publish`
`1` verification/runtime failure and `2` usage/unsupported (`--token`/store URL).

`playos dev` watch mode is long-running: human progress goes to stderr and `--json` emits one final object at exit; `playos profile`/`bench`/`crash` add `ok`/`command` to the verbatim devd result and never print the devd token.

`playos_cli/manifest.py` is the single manifest validator implementation; it bundles
`sdk/py/playos_cli/schemas/game-manifest-v1.json` (pinned SHA-256, tested against the spec
copy when present). `sdk/scripts/validate-manifest.py` is a compatible wrapper used by
`validate-templates.sh`/`smoke.sh`.

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
"$PLAYOS_SDK/bin/playos" new raylib-2d-starter ~/playos-games/my-game
"$PLAYOS_SDK/bin/playos" validate ~/playos-games/my-game --json
"$PLAYOS_SDK/bin/playos" build ~/playos-games/my-game --profile device --json
"$PLAYOS_SDK/bin/playos" build ~/playos-games/my-game --profile device --variant gl43
"$PLAYOS_SDK/bin/playos" test ~/playos-games/my-game
```

## Contract checks, test reports and CI generation (Sprint 122)

`playos check` is read-only and confirms a project is shippable before a build or device
run. It emits every fixed check ID in this order:

| Check ID | Severity | Checks |
|---|---|---|
| `manifest.valid` | error | bundled `game-manifest-v1` schema and `api_version` compatibility |
| `manifest.assets` | error | icon declared, safe relative path, file present |
| `manifest.executable` | error | missing executable with no build system; `warning` (`executable_not_staged`) for a CMake/Meson source project whose `bin/game` is not staged |
| `paths.safe` | error | package-collection symlink/path rules |
| `package.hygiene` | warning | build directories, stray `.gpk` files, files over 64 MiB |
| `security.secrets` | error | `.env`, private keys and credential-like filenames |
| `source.forbidden_runtime` | error | hard markers (`/run/playos`, `control.sock`, `compositor.sock`, `/dev/dri`, `drmOpen`, `DRM_IOCTL_`, private `playos_*_v1` protocol interfaces) in comment-stripped C/C++/Rust/Zig sources; raw `/dev/input` is a warning |
| `sdk.api_compatibility` | error | `api_version`/minor against SDK headers or bundle manifest; records `sdk.exported` |
| `recipe.valid` | error | `data/recipe.json` (when present) is a valid bounded `game-recipe-v1` document with safe existing `.png`/`.wav` refs; absent recipes report `skip`; see [`recipes.md`](recipes.md) |

Check status is `pass`, `fail`, `warn`, `parked` or `skip` (dependent checks are skipped
when an earlier required check fails). `ok` is true iff no `error`-severity check failed;
warnings do not fail the command. `--report FILE` writes the same versioned JSON.

`playos test` runs the static checks first (a static failure skips builds), then builds
the requested profiles (`--profile` is repeatable; default device + desktop) and assembles a deterministic `playos-test-report-v1` report:

- top level: `schema`, `ok`, `command`, `project` (`id`, `name`, `version`, `root`,
  `build_system`), `sdk` (`version`, `libplayos_version`, `api_version`, `api_minor`,
  `exported`), `tiers` (`static`, `build`, `host`, `device`), `checks`, `profiles`,
  `warnings`, `parked`; no timestamps.
- legacy fields `manifest`, `profiles_tested`, `results` remain for existing consumers.
- `--runtime [--runtime-timeout S]` adds an opt-in bounded desktop startup probe
  (`host.runtime`, default 3 s) using the current display or `xvfb-run -a`; a timeout
  without a crash is a pass, a nonzero exit or signal is a fail, and a missing
  display/`xvfb-run` is `parked`. `device.lifecycle` is always `parked` — device checks
  use explicit `playos deploy`/`playos run --profile device`/`playos logs`.

`playos ci init` writes `.github/workflows/playos-ci.yml` with a generated marker and a
`workflow_dispatch`-overridable `SDK_VERSION` (default current SDK manifest version, or
`0.3.51` when no bundle is present). The workflow downloads and verifies the standalone
SDK bundle, then runs `doctor --verify-checksums`, `sdk info`, `validate`, `check`,
`test --report`, a clean staged `pkg package` and `pkg verify`. Re-running is idempotent
(`unchanged`); an existing non-generated workflow is refused (`workflow_exists`, exit 1)
unless `--force` is passed. Generated files contain no secrets and never run device jobs.

The report schema and check IDs are specified in `playos-spec/src/testing.md`.

## Standalone SDK bundle (Sprint 92)

Release CI (and `playos-refdistro/scripts/export-sdk-bundle.sh`) publishes a
self-contained archive `playos-sdk-<version>-linux-x86_64.tar.xz` with a `.sha256`
sidecar. Extracting it to an unrelated directory and setting `PLAYOS_SDK=<bundle>/sdk`
gives a complete SDK without a PlayOS workspace or Buildroot checkout — see
[`quickstart.md`](quickstart.md) for the download/extract/build walkthrough.

Bundle contents: `sdk/` (sanitized toolchain, core libs/headers/pc, raylib + SDL3
frameworks, desktop shim, `playos` CLI, scripts, templates support), `templates/`, `docs/`
(all SDK docs + quickstart + `licenses/` + `THIRD_PARTY_NOTICES.md`),
`samples/{sdk-reference,gl-wsi-demo,vulkan-wsi-demo}`, a single canonical root
`sdk-manifest.json`, and `checksums.sha256`.

`sdk-manifest.json` follows `playos-spec/schemas/sdk-manifest-v1.json`: `schema_version 1`,
`sdk_version == image_version` (concrete, no leading `v`), `image_channel` (`dev`/`prod`),
`playos_api_version`/`_minor`, `libplayos_version`, `platform`
(`linux-x86_64`), `architecture` (`x86_64`), `kernel_version`, `mesa_version`,
`raylib_version`, `sdl3_version`, `cglm_version`, `frameworks`, `templates`,
`source_commits` (full SHAs for buildroot/spec/platform_api/runtime/init/compositor/shell/
samples/reference_devices/cloud/raylib/playos_tools/refdistro), and `inventory`
(`file_count`, `total_bytes`, `checksums_file: "checksums.sha256"`). It contains no
timestamps/host paths; `checksums.sha256` lists every regular bundle file except itself.

```sh
"$PLAYOS_SDK/bin/playos" sdk info --json          # includes manifest/manifest_path/manifest_valid
"$PLAYOS_SDK/bin/playos" doctor --verify-checksums # manifest cross-checks + checksums.sha256
```

`doctor` validates a present manifest against the exported SDK and bundle inventory
(API/libplayos/platform/templates/frameworks/file counts/checksums), reports a missing
manifest as an informational non-required check for workspace exports, and fails on
corruption/mismatch. Emulator runs still require a separate `PLAYOS_REFDISTRO`/emulator
image; the bundle is built by `playos-refdistro/scripts/export-sdk-bundle.sh` (GNU tar +
`xz -T1 -6`, pinned playos-tools commit, sanitized toolchain payload, extraction
verification).

## Packaging and static stores (Sprint 93)

Deterministic `.gpk` packages and v1 static stores are implemented by `playos pkg`,
`playos store` and `playos publish` (full guide:
[`packaging.md`](packaging.md)). On-device installation is implemented by the S24 store worker + `playos_store.h` and the S119 Shell Store screens; S121 adds the cached catalog icon API/render.

```sh
P="$PLAYOS_SDK/bin/playos"
"$P" pkg package my-game my-game.gpk --json     # manifest.executable must be in the project
"$P" pkg verify my-game.gpk                     # structure → header → compat → signature → sha256 → merkle
"$P" pkg inspect my-game.gpk --files
"$P" store init my-store --store-id community
"$P" store add my-store my-game.gpk --base-url https://store.example/
"$P" store verify my-store
"$P" store serve my-store --host 0.0.0.0 --port 8080
"$P" publish --store my-store my-game.gpk --base-url https://store.example/
"$P" publish --store https://store.playos.dev --token "$TOKEN" my-game.gpk --json
```

- **Format:** `GPK1` container, canonical JSON (sorted keys, compact separators, UTF-8, no
  trailing newline), files sorted byte-wise, `manifest.json` blob canonicalized from
  `installed_manifest`, Merkle leaves `SHA256(path || 0x00 || blob)`, raw 64-byte Ed25519
  signature over the bytes before `sig_len`. No timestamps/modes/compression → identical
  inputs produce byte-identical packages.
- **Ed25519 is stdlib-only** (vendored RFC 8032 implementation) and streams large packages;
  no `cryptography` dependency.
- **Keys:** secret files are 64-hex seeds (`0600`); public files are raw 32 bytes (hex/base64
  accepted). `pkg package` uses `--key` > `PLAYOS_DEV_KEY` > `~/.playos/dev-key.sec`
  (created on first use with sibling `dev-key.pub`); `pkg verify` defaults to the bundled dev
  key (byte-equal to `playos-init/src/security/game_key.h`); `--key` overrides both.
- **Verify error codes:** `unsupported_format`, `invalid_structure`, `invalid_header`,
  `invalid_manifest`, `manifest_missing`, `manifest_mismatch`, `unsafe_path`,
  `duplicate_path`, `unsupported_type`, `api_too_new`, `arch_mismatch`, `invalid_signature`,
  `size_mismatch`, `hash_mismatch`, `bad_merkle`.
- **Static store v1:** `catalog.json` per `catalog-v1.json` (including `min_api`), item
  `sha256` is the `.gpk` file digest, signature is base64 Ed25519 over canonical JSON with
  `signature` omitted, `generated_at` overridable via `--generated-at`/`SOURCE_DATE_EPOCH`.
  `publish` accepts a local store directory (v1) or an `http(s)` hosted API-first store
  with `--token` (Sprint 117; uploads to `/api/v1/marketplace/packages`, `--no-publish`
  leaves the package as a draft; see `docs/packaging.md` and
  `playos-marketplace/docs/selfhost.md`).
- **Exit codes:** `pkg package` 0/2/3/4 (ok/invalid manifest/packaging/signing),
  `pkg verify` 0/1/2, `store *` 0/1/2, `publish` 0/1/2. See `docs/packaging.md`.

### SDK/image compatibility

| Component | Current | Notes |
|---|---|---|
| `playos` CLI | `0.2.0` (Sprint 91/S94/S122/S123/S128/S129) | `sdk/bin/playos` + `sdk/py/playos_cli`; stdlib Python 3.8+; `check`/`test --report`/`ci init` (S122), `dev`/`profile`/`bench`/`crash`/`sdk fetch-emulator` (123), `lock`/`sdk install/use/update/list` (128), template/desktop updates (129) |
| `.gpk` packaging / store v1 | Sprint 93 / S24 | `playos pkg`/`store`/`publish`; GPK1 + signed `catalog.json`; on-device Store client/worker + S119 Store screens implemented; S121 adds cached Store icons |
| Marketplace publishing API | Sprint 117 | `marketplaced` (playos-marketplace): publisher upload/verify/store + store-key-signed catalog; `playos publish --store <url> --token`; hosted VPS deploy is Sprint 118 (`store.playos.dev`; `playos-marketplace/docs/vps-deploy.md`) |
| Device deploy/run/log | Sprint 94 | `playos deploy`/`run --profile device`/`logs`; devd `game_tar` + `games_deploy` (dev images only); atomic swap, `.gpk` verify+extract |
| Developer workbench / MCP parity | Sprint 123 | `playos dev` watch loop, `profile`/`bench`/`crash` queries, `sdk fetch-emulator` verified cache, MCP `dev_select` + parity fields |
| Lockfile / SDK manager / host matrix | Sprint 128 | `playos.lock.json` v1, compatibility checks in validate/build/test/doctor, `sdk install/use/update/list`, Linux/WSL2 host matrix, ADR-0026 |
| Raylib and SDL3 starter expansion | Sprint 129 | nine templates incl. `cpp-game`, `rust-game`, `zig-game`; host SDL3 desktop framework + desktop `playos.pc`; Meson desktop profile; `doctor` `sdl3_desktop`; `sdk/scripts/check-ffi-starters.sh` |
| Generated-game acceptance | Sprint 139 | `playos test --acceptance` (`playos-acceptance-v1`), private headless Weston, screenshot/package validation, fixtures, MCP `sdk_test` acceptance options; 18 tools; see [`ci.md`](ci.md) |
| Recipes and procedural content | Sprint 138 | `game-recipe-v1` schema + `recipe.valid` check, `templates/raylib-recipe` (3 bundled packs), `playos new --recipe`, deterministic `playos asset generate` (palette/icon/sprite/sfx/music/level), 9 templates, 18 MCP tools; see [`recipes.md`](recipes.md) |
| Standalone SDK bundle | Sprint 92 | `playos-sdk-<version>-linux-x86_64.tar.xz` + `.sha256`; root `sdk-manifest.json` (schema v1), `checksums.sha256`; `PLAYOS_SDK=<bundle>/sdk` |
| SDK export source | `scripts/export-sdk.sh output/<target>` from the current image tree | generated payload is per-build; do not hand-edit or commit it |
| `PLAYOS_API_VERSION` | `1` (ABI frozen) | minor feature level `PLAYOS_API_VERSION_MINOR 13` (S140 adds `playos_storage_get_removable_path()`; S127 adds versioned cloud save slots `playos_cloud_save_*`; S124 adds `PlayOSControllerInfo` and bounded haptics; S125 adds `PlayOSGameQuality` and `playos_power_get_quality_recommendation`) |
| `libplayos` | `0.13.0` (`libplayos.so.0`) | removable SD card path (S140), cloud save slots (S127), controller info/hotplug/haptics (S124), power/thermal/display quality recommendation (S125), cloud services (S112), store client (S24) and icon path (S121) |
| raylib framework | `6.0` — ES3 (default) and desktop GL 4.3 variants | upstream raylib pinned by `playos-refdistro/versions.lock` (`dbc56a8`) |
| SDL3 framework | `3.4.20`, cglm `0.9.7`, static `playos_sdl` bridge | dependency closure under `frameworks/sdl3` |
| Device stack (S84) | kernel `7.4`, Mesa `26.3.2`, wlroots `0.20.2`, wayland-protocols `1.50` | Vulkan loader `1.4.317`, RADV `1.4.363` |
| Toolchain | Buildroot musl cross GCC from the same image | `ld-musl-x86_64.so.1`; device binaries must be musl |

## Device deploy, run and log loop (Sprint 94)

Dev images only (`playos-devd`); production images have no devd. The CLI talks to devd
through an SSH tunnel with the per-boot token (or `--direct --port` for a pre-tunnelled or
test target), installs atomically to `/data/games/<id>` and never touches saves/cache.

```sh
P="$PLAYOS_SDK/bin/playos"
"$P" deploy my-game --host 192.168.0.115 --json           # build device profile + deploy
"$P" deploy my-game --no-build --host 192.168.0.115       # reuse build-device/
"$P" deploy my-game.gpk --key ~/.playos/dev-key.pub --host 192.168.0.115
"$P" run my-game --profile device --host 192.168.0.115 --timeout 10 --json
"$P" logs com.example.game --profile device --host 192.168.0.115 --follow
"$P" deploy my-game --host 192.168.0.115 --replace-running
```

- **Inputs:** a project directory (device build via `--variant`/`--build-dir`, or
  `--no-build` to reuse the existing artifact) or a `.gpk` package. `.gpk` inputs are
  verified with the S93 verifier (default dev key or `--key`) and extracted by
  `package.extract_package` (manifest executable `0755`, other files `0644`); unverified or
  tampered packages are rejected before any upload.
- **Wire:** an uncompressed ustar (`manifest.json`, manifest executable, `assets/`,
  `resources/`) is pushed as upload kind `game_tar` (`name=game.tar`, ≤ 256 MiB, single
  file ≤ 64 MiB, path ≤ 255 bytes) and installed with devd `games_deploy`: manifest, id,
  executable/icon, architecture and API validation; running-game policy (`game_running`, or
  terminate + wait ≤ 5 s with `--replace-running`); executable `0755`; atomic
  `<id>.new`/`<id>.old` swap with rollback. Result JSON:
  `{"ok":true,"input","kind":"project|gpk","id","name","version","path","files","bytes",
  "replaced","previous_version","archive_sha256","device"}`.
- **run --profile device:** builds (unless `--no-build`), deploys, calls `games_launch`,
  then follows `game:<id>` logs for `--timeout` seconds (`0` returns after launch; default
  10; `--lines` caps the tail). JSON:
  `{"ok":true,"profile":"device","id","deployed","launch","log_tail","timed_out"}`; log
  lines go to stderr in `--json` mode.
- **logs --profile device:** devd `logs` tail (`{"ok":true,"lines":[...]}`) or `--follow`
  stream until Ctrl-C (JSON mode returns the collected lines on exit).
- **Exit codes:** 0 ok, 1 validation/device/deploy failure, 2 usage. Stable error codes
  include `invalid_manifest`, `missing_executable`, `unsafe_path`, `invalid_signature`,
  `arch_mismatch`, `api_too_new`, `game_running`, `not_a_dev_device` (devd lacks
  `games_deploy`), `device_unreachable`, `device_unauthorized`, `deploy_failed`,
  `run_failed`.
- **playos-dev equivalent:** `playos-dev games deploy <payload-dir|payload.tar> --host
  <ally> [--replace-running] [--game-id ID] [--json]` (the existing `playos-dev deploy`
  remains the shell hot-swap) and the MCP `dev_games` tool `action: "deploy"`.

## Developer workbench, MCP parity and emulator payload (Sprint 123)

**Watch/rebuild/redeploy:** `playos dev <project> --profile desktop|device` runs one
validate/build/run cycle, then polls project files and rebuilds after a debounce quiet
period (default 300 ms, single build queue). It reuses the S94 deploy/build paths:
desktop stops/relaunches the child; device builds, stages and deploys via devd, then
launches (`--replace-running` must be explicit). Ignored paths are `.git`, `build*`,
`build-*`, `dist`, `out`, `cmake-build*`, `__pycache__`, `*.pyc`, `*.gpk` and `.playos-*`.
`--once` runs one cycle, `--max-builds N` stops after N cycles (initial included), and
Ctrl-C/SIGINT stops cleanly. Later build/deploy errors are recorded per iteration and the
watch continues. Human progress goes to stderr; `--json` emits one final object at exit
(`ok`, `command: "dev"`, `profile`, `project`, `builds`, `iterations[]`, `stopped`).

```sh
playos dev my-game --profile desktop --debounce-ms 300
playos dev my-game --profile device --host 192.168.0.115 --replace-running
playos dev my-game --profile device --host 192.168.0.115 --once --json
```

**Structured dev-device queries:** thin wrappers over existing devd ops (no new wire
ops). They require the matching devd capability (`not_a_dev_device` otherwise), extend
the request timeout to the capture duration + 20 s, and return all devd fields verbatim
plus additive `ok: true` and `command`:

- `playos profile [--seconds S] [--target shell|game|overlay|game:<id>]... [--label L]
  [--out FILE] [--csv FILE] --host HOST --json` — devd `profile`; downloads report files
  with `downloaded_json`/`downloaded_csv`.
- `playos bench [--duration-ms N] [--target T] --host HOST --json` — devd `bench`
  (100–300000 ms, default 2000; target default shell).
- `playos crash [--lines N] --host HOST --json` — devd `crashes` (lines 10–500, default
  200).

Tokens never appear in stdout/stderr; all remote operations stay dev-image only.

**Emulator payload discovery:**

```sh
playos sdk fetch-emulator playos-emulator-0.3.52-linux-x86_64.tar.xz \
  --sha256 <64-hex> --version 0.3.52 --json
playos run my-game --profile emulator --no-build
```

`fetch-emulator` accepts `https://`, `file://`, an existing local archive path, or
loopback `http://127.0.0.1`/`localhost`; other schemes fail with `invalid_url` (exit 2).
Downloads are capped at 2 GiB, verified against `--sha256` before extraction
(`checksum_mismatch`, exit 1), and extracted with member/size bounds plus rejection of
absolute paths, `..`, symlinks/hardlinks and special files (`unsafe_path` /
`invalid_emulator_bundle`, exit 1). The archive payload root must contain
`scripts/emulator-run.sh` and `output/emulator/images/{bzImage,rootfs.cpio}`. The cache
lives at `$PLAYOS_EMULATOR_CACHE`, `$XDG_CACHE_HOME/playos/emulator`, or
`~/.cache/playos/emulator` as `<version-or-sha12>/` with `meta.json` and a `current`
pointer; a valid cached entry is reused unless `--force`. JSON result: `{"ok": true,
"command": "sdk fetch-emulator", "version", "sha256", "cached", "cache_dir", "runner",
"images_dir"}`.

`playos run --profile emulator` resolves the runner root in this order:
`PLAYOS_EMULATOR_IMAGE` (extracted payload directory) → `PLAYOS_REFDISTRO` checkout →
cached `current` payload → sibling refdistro checkout; it runs `scripts/emulator-run.sh`
with `PLAYOS_REFDISTRO` set to that root and reports `emulator_root`. The refdistro
helper `scripts/export-emulator-bundle.sh` builds a deterministic fetch-compatible
`playos-emulator-<version>-linux-x86_64.tar.xz` + `.sha256` from `output/emulator`
(`--output-root`, `--version`, `--out`). Release-workflow attachment is parked because the
dev/prod release jobs build Ally images and do not build the emulator target; use the
manual command until a release job builds it.

**MCP parity (`playos-dev mcp`, stdio):** 29 tools, preserving all 28 existing names and
schemas with additive fields. `dev_select` (`{"target": "id|host|last"}`) resolves a
registered target or explicit host, remembers it in-process for subsequent calls, and
returns `{"ok": true, "command": "select", "target": {...}}`. CLI ↔ MCP mapping:
`playos profile` ↔ `dev_profile` (adds inline `report` when the host downloads it),
`playos bench` ↔ `dev_bench`, `playos crash` ↔ `dev_crashes` (new optional `lines`),
`playos logs` ↔ `dev_logs`, `playos deploy` ↔ `dev_games` `action: deploy` (adds
`ok`/`command`). Both sides use the same devd protocol and JSON result fields; MCP
remains stdio-only and dev-target only. Tests: `sdk/tests/test_playos_workbench.py`
(dev watch, device queries, emulator fetch/cache/run) and
`tools/playos-dev/tests/test_workbench.py` (tool catalog, select, parity).

## Lockfile, SDK manager and host support (Sprint 128)

**Lockfile:** `playos new` writes `playos.lock.json` (schema
`schemas/playos-lock-v1.json`, pinned SHA-256) recording `game_id`, canonical
`manifest_sha256`, `sdk_version`/`image_version` (`"workspace"` for a workspace export without
`sdk-manifest.json`), API major/minor, `libplayos_version`, platform/architecture and optional
`sdk_sha256`/`sdk_source`/`target_channel`. No timestamps, secrets or host paths; unknown keys
are preserved. `playos lock update` is the only writer after `new` (atomic; `changed` flag).

`validate`, `build`/`run`/`dev` (via `run_build`), `test` and `doctor --project DIR` compare
the lock against the active SDK/manifest. Missing lock is a `lock_missing` warning for legacy
projects; incompatibilities return structured errors/hints: `lock_invalid`,
`lock_game_mismatch`, `lock_manifest_mismatch`, `lock_platform_mismatch`, `lock_api_mismatch`
(major mismatch or lock minor > SDK minor), `lock_sdk_mismatch` (concrete
version/image/libplayos mismatch) and warning `lock_sdk_newer_minor`. Build reports include an
`sdk` snapshot (`sdk_version`, `image_version`, API, libplayos, platform/arch,
`manifest_present`, `manifest_sha256`, `source`) and a `lock` summary (`path`, `status`,
`present`).

```sh
playos lock update my-game
playos sdk install 0.3.52                       # dev-latest URL + .sha256 sidecar
playos sdk install playos-sdk-0.3.52-linux-x86_64.tar.xz --sha256 <hex>
playos sdk use 0.3.52
playos sdk list
playos sdk update                               # refresh from cwd lockfile/active (force)
```

**SDK manager:** cache `$XDG_CACHE_HOME/playos/sdk` (fallback `~/.cache/playos/sdk`) with
`<version>/` extracted bundle, `meta/<version>.json` and `current` pointer. Resolution order
is `PLAYOS_SDK` > active cache (`sdk_root_source: sdk_manager`) > launcher checkout. Default
version URLs: `--channel dev` (default)
`https://github.com/PlayOS-Foundation/playos-refdistro/releases/download/dev-latest/playos-sdk-<version>-linux-x86_64.tar.xz`,
`--channel prod` `.../releases/download/v<version>/...`; override with `--url`,
`PLAYOS_SDK_BASE_URL`, a local archive or `file://`. Install requires SHA-256 (`--sha256` or
`.sha256` sidecar), checks it before extraction, bounds download/extract (2 GiB / 4 GiB /
30000 entries), rejects absolute/`..`/link/special tar entries, verifies bundle manifest
schema, cross-check and `checksums.sha256`, rejects `dev`/mismatched/unsupported-platform
bundles, refuses a version conflict unless `--force`, and never runs bundle scripts during
install.

**Host support matrix:** **Linux x86_64** is the primary supported host; **WSL2 Ubuntu x86_64**
is documented and supported (WSLg for desktop windows, Linux filesystem paths, LAN SSH to a
dev Ally for device work). Native Windows/macOS host builds are out of scope (ADR-0026):
`doctor` reports a required `host_platform` check plus `host_python`, and host-dependent
actions (`build`, `sdk install`) fail with `unsupported_host` and guidance to use WSL2 or a
Linux x86_64 VM. No native Windows/macOS SDK bundle is claimed. Spec details:
`playos-spec/src/sdk-lockfile.md` and `ADR-0026`.

## Layout

```text
sdk/                                   # <- PLAYOS_SDK points here
  toolchain/                           # generated: x86_64-buildroot-linux-musl toolchain
  include/playos/*.h                   # core: libplayos public headers
  include/playos_perf.h                # committed helper: optional frame telemetry (Sprint 62)
  include/{EGL,GLES2,GLES3,KHR,GL,alsa,vulkan}/  # core: graphics/audio headers
  include/wayland-*.h                  # core: Wayland client/EGL headers
  lib/                                 # core: libplayos + graphics/audio link inputs
  pkgconfig/
    playos.pc                          # committed: platform-only (no raylib requires)
    egl.pc glesv2.pc gl.pc vulkan.pc   # generated from the Buildroot staging pcs
    wayland-client.pc wayland-egl.pc
    alsa.pc wayland-protocols.pc
  share/wayland-protocols/             # generated: protocol XML (xdg-shell etc.)
  cmake/playos-toolchain.cmake         # committed: cross-compilation toolchain file
  cmake/PlayOSShaders.cmake            # committed: host GLSL -> SPIR-V helper
  meson/playos-cross.ini.in            # committed: Meson cross-file template (S105)
  frameworks-src/cglm/                 # committed: pinned cglm v0.9.7 headers + LICENSE
  scripts/build-device.sh              # committed: musl device build (CMake or Meson)
  scripts/build-desktop.sh             # committed: host desktop build (CMake)
  scripts/build-emulator.sh            # committed: device build + QEMU run
  scripts/lib-meson-device.sh          # committed: shared Meson device build helper
  scripts/smoke.sh                     # committed: post-export verification
  desktop/install/{include,lib}/       # generated: host libplayos shim (desktop profile)
  frameworks/raylib/                   # generated: optional raylib framework
    include/{raylib,raymath,rlgl}.h    #   shared headers
    lib/libraylib.so.600               #   device PLATFORM_PLAYOS ES3 library (default)
    lib/libraylib-gl43.so.600          #   device PLATFORM_PLAYOS desktop GL 4.3 core library
    pkgconfig/raylib-playos.pc         #   ES3: -lraylib
    pkgconfig/raylib-playos-gl43.pc    #   GL43: -lraylib-gl43, -DGRAPHICS_API_OPENGL_43
    desktop/{include,lib}/             #   host raylib for the desktop profile
  frameworks/sdl3/                     # generated: optional SDL3 3.4.20 framework (S105/S106)
    include/SDL3/, freetype2/, libpng16/, webp/, opus/, ogg/, cglm/, playos_sdl/, *.h
    lib/libSDL3.so.0 + closure libs    #   shared libs matching the image sonames
    lib/libplayos_sdl.a                #   static PlayOS-SDL3 bridge (input/lifecycle/hints)
    pkgconfig/{sdl3,freetype2,libpng16,libpng,libwebp,libsharpyuv,
               libzstd,opus,opusfile,ogg,libunibreak,zlib,cglm,playos-sdl}.pc
    licenses/cglm/LICENSE
```

Generated paths (`toolchain/`, `include/`, `lib/`, `desktop/`, `frameworks/`, `share/` and
the generated core `.pc` files) are gitignored and recreated by `export-sdk.sh`; do not
hand-edit them. Committed scaffolding (`cmake/`, `meson/`, `frameworks-src/`, `scripts/`,
`pkgconfig/playos.pc`, `docs/`) survives every export.

## Build profiles

| Profile | Toolchain | libplayos | Graphics | Use |
|---|---|---|---|---|
| `device` | musl cross | real evdev | Core system libs, raylib framework (ES3 default, or GL43) or SDL3 framework | shippable `bin/game` |
| `desktop` | host gcc | host shim | host system libs or desktop raylib framework | fast iteration in a window |
| `emulator` | musl cross | real evdev | same as device | run the device build in QEMU |

The profile names are unchanged from Sprint 15. The graphics API and framework are chosen
per project; a project without `raylib.h`/`-lraylib` builds and runs without the raylib
framework.

## Generate the SDK

From `playos-refdistro` (after `make ally-build`):

```sh
scripts/export-sdk.sh output/ally  # populate playos-tools/sdk/ from the build
```

The exported `sdk/` payload (`toolchain/`, `include/`, `lib/`, `desktop/`,
`frameworks/`, `share/` and generated core `.pc` files) is gitignored and may be stale
between exports; re-run `export-sdk.sh` before trusting build/smoke results.

The export copies the musl toolchain, `libplayos`, the system graphics/audio headers,
link inputs and pkg-config files, the `wayland-protocols` XML, the device raylib framework,
and the SDL3 framework (`frameworks/sdl3`: SDL3 3.4.20 plus its dependency closure and
cglm v0.9.7 from `frameworks-src/cglm`), and builds the host profile (host raylib framework
from the same vendored source, plus the `PLAYOS_BACKEND=stub` libplayos shim). Set
`PLAYOS_SDK` to the `sdk/` directory itself.

Hardware/software prerequisites on the build host:

- `pkg-config`
- `meson` (>= 1.0 for the shipped Meson starter; real games such as Taisei need >= 1.10 —
  `pipx install meson`, or use the Buildroot host-meson 1.12.1 by putting
  `playos-refdistro/output/<target>/host/bin` **first** on `PATH`: its `env python3`
  shebang otherwise loads the system Meson 1.3.2) and `ninja`
- `wayland-scanner` (Debian/Ubuntu package `libwayland-bin`) and `wayland-protocols`;
  host `wayland-scanner` 1.22 may not parse wayland-protocols 1.50 — use the Buildroot host
  scanner (`output/<target>/host/bin/wayland-scanner`, 1.24.0). SDL3 itself needs no scanner.
- host desktop development packages: Mesa EGL/GLES/desktop GL (`libegl1-mesa-dev`,
  `libgles2-mesa-dev`, `libgl-dev`, `libglvnd-dev`), Vulkan (`libvulkan-dev`),
  Wayland (`libwayland-dev`), ALSA (`libasound2-dev`)
- for the desktop raylib Wayland backend: `libdecor-0-dev`, `libxkbcommon-dev`,
  `wayland-protocols`
- `glslang-tools` (host `glslangValidator`) for the SPIR-V shader helper
  (`sdk/cmake/PlayOSShaders.cmake`); no shader compiler is needed on the device

`playos-refdistro/scripts/setup-ubuntu.sh` installs these. Graphics API ceilings, the
capability matrix, template inventory and framework-porting guidance are in
[graphics.md](graphics.md).

### Verify the SDK

```sh
PLAYOS_SDK=/path/to/playos-tools/sdk sdk/scripts/smoke.sh
```

`smoke.sh` checks:

1. isolated core pkg-config resolution (`playos`, `egl`, `glesv2`, `gl`, `vulkan`,
   `wayland-client`, `wayland-egl`, `alsa`, `wayland-protocols`), SDK-relative prefixes,
   `wayland-protocols` `pkgdatadir` containing `stable/xdg-shell/xdg-shell.xml`, and that
   `playos.pc` pulls in no raylib/SDL; the framework `raylib-playos` (ES3, `-lraylib`) and
   `raylib-playos-gl43` (`-lraylib-gl43`, `-DGRAPHICS_API_OPENGL_43`) libs and pcs exist;
   the SDL3 closure pcs (`sdl3`, `freetype2`, `libpng16`/`libpng`, `libwebp`, `libsharpyuv`,
   `libzstd`, `opus`, `opusfile`, `ogg`, `libunibreak`, `zlib`, `cglm`) plus the static
   `playos-sdl` bridge (`libplayos_sdl.a`, header, `playos-sdl.pc`) resolve with a
   framework-relative prefix, and a header compile/link smoke succeeds; the S106 pure-logic
   bridge host tests run (no SDL3/libplayos link); the host SDL3 desktop framework
   (`frameworks/sdl3/desktop`, `desktop/install/pkgconfig/playos.pc`) resolves
   `sdl3`, `playos-sdl` and `playos`;
2. `playos-samples/sdk-reference` for device (musl) and desktop (host) profiles;
3. the Sprint 56 raw WSI samples: `gl-wsi-demo` and `vulkan-wsi-demo` device builds (musl,
   expected NEEDED libraries, no `libraylib`), plus a `gl-wsi-demo` desktop build using
   host graphics libraries;
4. the starter templates via `sdk/scripts/validate-templates.sh` (`gl-wsi` gles3/gl46/desktop,
   `vulkan-wsi` device + generated SPIR-V, `raylib-game` es3/gl43/desktop,
   `raylib-2d-starter` es3/gl43/desktop, `raylib-recipe` es3/gl43/desktop/session,
   `cpp-game` es3/gl43/desktop, `sdl3-game` device + desktop via Meson), then
   `sdk/scripts/check-ffi-starters.sh` compiles the
   Rust/Zig starters when `cargo`/`zig` exist and reports `PARKED` otherwise.

Override the sample root with `PLAYOS_SAMPLES_DIR=/path/to/playos-samples` and the templates
root with `PLAYOS_TEMPLATES_DIR=/path/to/playos-tools/templates`.

### Starter templates and shader helper

Copyable starters live in `playos-tools/templates/{gl-wsi,vulkan-wsi,raylib-game,raylib-2d-starter,raylib-recipe,cpp-game,sdl3-game,rust-game,zig-game}`:
`gl-wsi` (raw GLES3/GL46), `vulkan-wsi` (raw Vulkan + host SPIR-V), `raylib-game`
(ES3 default / GL43), `raylib-2d-starter` (richer lifecycle/input/saves/audio/assets/perf
starter), `raylib-recipe` (data-driven `game-recipe-v1` runtime with bundled recipe packs,
see [`recipes.md`](recipes.md)), `cpp-game` (C++17 + Raylib 6.0 CMake, ES3/GL43),
`sdl3-game` (SDL3 + `playos_sdl` + Meson, device/desktop/emulator/session), `rust-game`
(Cargo FFI starter) and `zig-game` (Zig `build.zig` FFI starter).
Build them with the SDK scripts as above (`-DPLAYOS_GL_API=gl46`,
`-DPLAYOS_RAYLIB_VARIANT=gl43`); `sdl3-game` is the Meson starter (no CMakeLists.txt) and
`rust-game`/`zig-game` use external `cargo`/`zig` toolchains.
If you use the AI-agent skill, the consolidated `playos` skill
(`github.com/PlayOS-Foundation/playos-skills`) routes across all nine templates, raw
GL/Vulkan, raylib and SDL3/Meson through its `references/` files; `raylib.md` is the
raylib-specific recipe.
Compile Vulkan GLSL through `sdk/cmake/PlayOSShaders.cmake` on the host, and validate all
templates with:

```sh
"$PLAYOS_SDK/scripts/validate-templates.sh"
```

See [graphics.md](graphics.md) for the full capability matrix, template table and
framework-porting guide (Raylib/SDL3/GLFW/custom engines).

## Raylib and SDL3 starter expansion (Sprint 129)

Sprint 129 completes the Raylib and SDL3 starter matrix; no engine kits or bundled engine
runtimes are part of the SDK.

- **SDL3 desktop profile:** `export-sdk.sh` builds the pinned host SDL3 3.4.20 into
  `sdk/frameworks/sdl3/desktop/{include,lib,pkgconfig}` alongside the static
  `playos_sdl` bridge, and copies the core `playos.pc` to
  `sdk/desktop/install/pkgconfig/playos.pc`. `build-desktop.sh` detects a Meson project
  (`meson.build` with no `CMakeLists.txt`) and runs native `meson setup`/`meson compile`
  with `PKG_CONFIG_PATH` pointing at the host SDL3 desktop framework and the desktop
  `playos.pc`; `playos build`/`test`/`run --profile desktop` work for `sdl3-game`. When
  the SDK host framework is absent, `pkg-config` falls back to a host `sdl3` +
  `playos-sdl` installation.
- **`playos doctor`** reports `sdl3_desktop` (SDK host SDL3 framework + host bridge +
  desktop `playos.pc`, or host fallback pkg-config).
- **C++ starter:** `templates/cpp-game` is a C++17 CMake project using Raylib 6.0
  (`-DPLAYOS_RAYLIB_VARIANT=es3|gl43`) with device/desktop/emulator/session profiles.
- **Rust/Zig FFI starters:** `templates/rust-game` (Cargo + `build.rs`) and
  `templates/zig-game` (`build.zig`) wrap the C ABI through external toolchains; the SDK
  does not bundle `cargo` or `zig`. `sdk/scripts/check-ffi-starters.sh` compile-checks
  them when the toolchains are present and prints `PARKED` otherwise (run by `smoke.sh`
  and CI).
- **Validation:** `validate-templates.sh` validates all nine template manifests and
  builds the template matrix, including `cpp-game` es3/gl43/desktop, `raylib-recipe`
  es3/gl43/desktop/session and `sdl3-game` device/desktop.

## Build a game

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk

# Device (musl) — shippable artifact
"$PLAYOS_SDK/scripts/build-device.sh" my-game

# Device build with extra CMake options (e.g. the raw GL demo's GL 4.6 mode)
"$PLAYOS_SDK/scripts/build-device.sh" gl-wsi-demo build-gl46 -DPLAYOS_GL_API=gl46

# Desktop (native window)
"$PLAYOS_SDK/scripts/build-desktop.sh" my-game

# Emulator (build the device profile, then boot it in QEMU)
"$PLAYOS_SDK/scripts/build-emulator.sh" my-game
```

`build-device.sh` and `build-desktop.sh` accept `<source-dir> [build-dir] [build-args...]`.
Device builds automatically isolate `pkg-config` to the SDK
(`PKG_CONFIG_LIBDIR=$SDK/pkgconfig`, framework pcs on `PKG_CONFIG_PATH`, no host leakage).
CMake projects are built when `<source-dir>/CMakeLists.txt` exists, and get
`WAYLAND_PROTOCOLS_DIR` plus `RAYLIB_DIR` when the raylib framework is present.

### Meson projects

If there is no `CMakeLists.txt` and `<source-dir>/meson.build` exists, the device scripts
build with Meson (`build-device.sh` and `build-emulator.sh` share
`scripts/lib-meson-device.sh`). They resolve `$SDK/meson/playos-cross.ini.in` into
`<build>/.playos-cross.ini` with absolute SDK paths — pointing `c`/`cpp`/`ar`/`ranlib`/`strip`
at the SDK musl toolchain and `pkgconfig` at `pkg-config` — and run `meson setup` +
`meson compile`. The cross file deliberately has **no** `[properties] sys_root`: Meson would
export `PKG_CONFIG_SYSROOT_DIR`, prefixing the SDK-relative `.pc` paths; the SDK toolchain
wrapper already carries the sysroot. CMake-only options are never passed to Meson. Host
requirements: Meson >= 1.0 + ninja (>= 1.10 for Taisei; see the prerequisites above).

Desktop builds never link musl SDK libraries; they use the host shim plus host graphics
development libraries, the host raylib framework when present, and the host SDL3 desktop
framework (`sdk/frameworks/sdl3/desktop`) for Meson/SDL3 projects.

`build-device.sh` reports the binary's ABI; device binaries must show the musl interpreter
(`ld-musl-x86_64.so.1`).

### Link-time optimization

The exported toolchain supports LTO: `toolchain/lib/bfd-plugins/liblto_plugin.so` is linked
(relative to the SDK root) to the GCC plugin, so `x86_64-buildroot-linux-musl-ar` archives
`-flto` objects with their symbol table and the linker resolves them. `sdk/scripts/smoke.sh`
asserts an LTO compile/archive/link; without that bfd-plugins entry `ar` prints
`plugin needed to handle lto object` and LTO symbols go missing at link time.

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

Core packages: `playos`, `egl`, `glesv2`, `gl`, `vulkan`, `wayland-client`,
`wayland-egl`, `alsa`, `wayland-protocols`.

Use an isolated search path for device builds so host pcs cannot leak:

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
PKG_CONFIG_LIBDIR="$PLAYOS_SDK/pkgconfig" PKG_CONFIG_PATH= \
  pkg-config --cflags --libs playos egl glesv2
```

All core `.pc` files use `prefix=${pcfiledir}/..` so the SDK is relocatable. `playos.pc`
is platform-only and has no raylib requirement.

The SDL3 framework has its own `pkg-config` directory (`frameworks/sdl3/pkgconfig`) with the
SDL3 package and its dependency closure plus header-only cglm:

```sh
PKG_CONFIG_LIBDIR="$PLAYOS_SDK/pkgconfig" \
PKG_CONFIG_PATH="$PLAYOS_SDK/frameworks/sdl3/pkgconfig" \
PKG_CONFIG_SYSROOT_DIR= \
  pkg-config --cflags --libs sdl3
# adds -I$SDK/frameworks/sdl3/include -L$SDK/frameworks/sdl3/lib -lSDL3
```

Packages: `sdl3`, `freetype2`, `libpng16` (+ `libpng`), `libwebp`, `libsharpyuv`, `libzstd`,
`opus`, `opusfile`, `ogg`, `libunibreak`, `zlib`, `cglm`, `playos-sdl`. Framework pcs use
`prefix=${pcfiledir}/..` (resolving to `sdk/frameworks/sdl3`); `Requires.private` is stripped
and all library paths are SDK-relative. SDL3 is built for PlayOS (Wayland + EGL desktop
GL/GLES + ALSA; X11/KMSDRM/PulseAudio/PipeWire/libdecor/libudev/Vulkan off, virtual joystick
on).

### PlayOS-SDL3 bridge (`playos_sdl`, Sprint 106)

`playos-sdl` is an optional **static** helper (`lib/libplayos_sdl.a`,
`include/playos_sdl/playos_sdl.h`, `pkgconfig/playos-sdl.pc` with `Requires: sdl3 playos`);
`pkg-config --libs playos-sdl` yields `-lplayos_sdl -lSDL3 -lplayos` and the archive is
linked into the game binary (not a NEEDED entry). It does not change `libplayos` or
`PLAYOS_API_VERSION`.

```c
#include <playos_sdl/playos_sdl.h>

playos_sdl_preinit("com.example.my-game");           /* before SDL_Init */
SDL_Init(SDL_INIT_VIDEO | SDL_INIT_GAMEPAD);         /* GAMEPAD implies JOYSTICK */
playos_sdl_init();                                   /* attach virtual pad + signals */
playos_sdl_set_lifecycle_callback(cb, userdata);
while (running) {
    while (SDL_PollEvent(&ev)) { /* ... */ }
    playos_sdl_update();                             /* poll lifecycle + push input */
    if (playos_sdl_terminate_requested()) break;
    /* render; pause audio while playos_sdl_is_backgrounded() */
}
playos_sdl_shutdown();
```

- `playos_sdl_preinit` sets `SDL_HINT_VIDEO_DRIVER=wayland`, `SDL_HINT_AUDIO_DRIVER=alsa`,
  `SDL_HINT_APP_ID`, `SDL_HINT_VIDEO_WAYLAND_ALLOW_LIBDECOR=0`,
  `SDL_HINT_JOYSTICK_LINUX_CLASSIC=1` (scan `/dev/input/js*` only; PlayOS kernels have
  `CONFIG_INPUT_JOYDEV` unset), `SDL_HINT_JOYSTICK_HIDAPI=0`, `SDL_HINT_HIDAPI_UDEV=0`,
  and `SDL_HINT_JOYSTICK_ALLOW_BACKGROUND_EVENTS=1` (PlayOS games do not receive Wayland
  keyboard focus; without this SDL ignores joystick events). It sets `XDG_DATA_HOME`,
  `XDG_CONFIG_HOME`, `XDG_CACHE_HOME` and a `HOME` fallback from the per-profile save/cache
  paths and creates `<XDG_CONFIG_HOME>/xkb` so libxkbcommon builds a context on images
  without `/usr/share/X11/xkb`.
- `SDL_Init` must include `SDL_INIT_GAMEPAD` (or at least `SDL_INIT_JOYSTICK` for raw
  joystick use); without the joystick subsystem `SDL_UpdateJoysticks()` is a no-op, and
  `SDL_Gamepad` state/events require `SDL_INIT_GAMEPAD` (gamepad event watcher).
- The virtual pad is `SDL_JOYSTICK_TYPE_GAMEPAD` with 14 buttons (GUIDE/reserved omitted)
  and 6 axes; sticks −1..1 map to −32768..32767 and triggers 0..1 map to **−32768..32767**
  (rest `SDL_JOYSTICK_AXIS_MIN`; the built-in mapping rescales triggers to gamepad
  0..32767). `SDL_Gamepad` works through the built-in mapping; `SDL_GetGamepadButton()` /
  `SDL_EVENT_GAMEPAD_*` report state after `playos_sdl_update()`.
- Lifecycle: `playos_sdl_update()` polls `playos_lifecycle_poll()` (and SIGTERM/SIGINT),
  calls the optional callback, queues events for `playos_sdl_lifecycle_poll()`, and pushes
  `SDL_EVENT_QUIT` on TERMINATE. Missing lifecycle fd is foreground-only.
- For `gl33`, set `SDL_GL_*` attributes to 3.3 core and create the context directly
  (`SDL_GL_CreateContext`). Do not combine a 3.3 context request with
  `SDL_CreateRenderer("opengl")`: SDL's GL renderer requests 2.1 and recreates the window
  (dropping the original xdg_toplevel and game foreground).

The raylib framework has its own `pkg-config` directory with two variants:

| Variant | pkg-config | Library | GL context | Shaders |
|---|---|---|---|---|
| ES3 (default) | `raylib-playos` | `libraylib.so.600` | EGL + OpenGL ES 3.0 | `#version 300 es` native; `#version 330` translated (S54) |
| Desktop GL 4.3 | `raylib-playos-gl43` | `libraylib-gl43.so.600` | EGL + desktop OpenGL 4.3 core | native desktop GLSL (e.g. `#version 330`) |

```sh
PKG_CONFIG_PATH="$PLAYOS_SDK/frameworks/raylib/pkgconfig" \
  pkg-config --cflags --libs raylib-playos
# adds -I$SDK/frameworks/raylib/include -L$SDK/frameworks/raylib/lib -lraylib -lm

PKG_CONFIG_PATH="$PLAYOS_SDK/frameworks/raylib/pkgconfig" \
  pkg-config --cflags --libs raylib-playos-gl43
# adds -I$SDK/frameworks/raylib/include -L$SDK/frameworks/raylib/lib \
#       -lraylib-gl43 -lm -DGRAPHICS_API_OPENGL_43
```

The default build scripts/samples still link ES3 via `RAYLIB_DIR` + `-lraylib`; a GL43
project selects the variant with `raylib-playos-gl43.pc` (or CMake
`find_library(RAYLIB_LIB raylib-gl43 HINTS "$PLAYOS_SDK/frameworks/raylib/lib")`). Both
libraries are installed in the device image `/usr/lib`; the GL43 variant uses the PlayOS
Wayland/EGL backend with `eglBindAPI(EGL_OPENGL_API)`, requests a 4.3 core context and loads
GL through GLAD via `eglGetProcAddress` (it has no `libGL`/`libGLESv2` link dependency).
Raylib's framework ceiling is OpenGL **4.3 core**; GL 4.6 and Vulkan remain available to
raw graphics projects through the Core system stack.

### Raw graphics (no framework)

Projects can use the system graphics stack directly using the SDK headers, `pkg-config`
entries, and the core link inputs:

- EGL + OpenGL ES 3 (`egl`, `glesv2`) or desktop GL 4.6 (`egl`, `gl` through GLVND)
- Vulkan (`vulkan`)
- Wayland client/EGL (`wayland-client`, `wayland-egl`)
- ALSA (`alsa`) for audio

Wayland protocol bindings are generated from the exported XML: use host `wayland-scanner`
with `$PLAYOS_SDK/share/wayland-protocols/stable/xdg-shell/xdg-shell.xml`. `pkg-config
--variable=pkgdatadir wayland-protocols` resolves to the SDK copy. `build-device.sh`
passes `-DWAYLAND_PROTOCOLS_DIR=$PLAYOS_SDK/share/wayland-protocols` to projects that
accept that cache variable.

`libplayos` remains the only mandatory platform ABI; games present fullscreen Wayland
`xdg_toplevel` surfaces per the game-window contract.

## Migration from the pre-Sprint-57 SDK layout

| Old location | New location |
|---|---|
| `sdk/include/raylib.h`, `raymath.h`, `rlgl.h` | `sdk/frameworks/raylib/include/` |
| `sdk/lib/libraylib.so*`, `libraylib.a` | `sdk/frameworks/raylib/lib/` |
| `sdk/pkgconfig/raylib-playos.pc` | `sdk/frameworks/raylib/pkgconfig/raylib-playos.pc` |
| `sdk/desktop/raylib/` | `sdk/frameworks/raylib/desktop/` |
| `playos.pc` with `Requires.private: raylib-playos` | platform-only `playos.pc`, no raylib requirement |
| `prefix=${pcfiledir}/../..` | `prefix=${pcfiledir}/..` |

Custom build systems that hardcoded `sdk/include/raylib.h` or `-L$SDK/lib -lraylib`
should point at the framework root (`sdk/frameworks/raylib`) or use
`raylib-playos.pc`; `build-device.sh`/`build-desktop.sh` do this automatically.

## Shader compatibility

PlayOS games built with the raylib ES3 framework run on the `PLATFORM_PLAYOS` backend,
which uses EGL + OpenGL ES 3.0. Desktop GLSL 330 shader source is accepted on that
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
- The compatibility layer only affects the PlayOS ES3 raylib build (`libraylib.so.600`).
  The `raylib-playos-gl43` variant (`libraylib-gl43.so.600`) uses desktop GL and compiles
  native desktop GLSL 330 directly (no translation). Desktop profile builds use the host's
  native desktop GL context and compile desktop GLSL 330 directly. Existing games keep
  `#define GLSL_VERSION 330` and their upstream `glsl330/` shader files; manifests remain
  `graphics: "gles3"`. There is no new public API or manifest field.
- Raw OpenGL GL46/Vulkan projects (no raylib) are unaffected: they compile their own
  native GLSL/SPIR-V against the API they select.

## Optional frame telemetry (`playos_perf.h`)

The exported SDK includes a standalone header-only helper, `$SDK/include/playos_perf.h`, for
opt-in frame-time telemetry (it has no `libplayos` dependency and does not change the Platform
API/ABI). Define `PLAYOS_PERF_IMPLEMENTATION` in exactly one translation unit:

```c
#define PLAYOS_PERF_IMPLEMENTATION
#include <playos_perf.h>

/* Per rendered frame: */
playos_perf_frame(frame_ms);
/* Optional one-off marks included in the next record: */
playos_perf_mark("shader_compile", shader_ms);
```

It is a no-op unless the environment variable `PLAYOS_METRICS=1` is set (dev images set it for
game processes; developers can set it for desktop runs). When enabled it writes one
`PERF {json}` line to stderr per 5 s window with fps, p50/p95/p99/max frame time and 1%/0.1%
lows; init captures it into `/data/log/game-<id>-stderr.log`. The schema, formulas and golden
vectors are specified in `playos-spec/src/performance-metrics.md`; `playos-samples/sdk-reference`
shows the optional integration.

- Device builds: add `-I${PLAYOS_SDK}/include` (the sample CMake does this automatically when
  the helper is present).
- Desktop builds: add the same `-I${PLAYOS_SDK}/include` explicitly (`PLAYOS_INCLUDE_DIR` points
  at `$SDK/desktop/install/include`).
- The header needs `clock_gettime(CLOCK_MONOTONIC)`; include it first or compile with
  `-D_POSIX_C_SOURCE=199309L`.

## Ports (`playos-tools/ports/`)

Ported upstream games built entirely with the SDK live under `ports/<game>/`.
Each port keeps pins and packaging in git, fetches upstream into
`~/.cache/playos-taisei` (or its own cache), and emits a bundle under the
gitignored `ports/<game>/out/`. The first port is `ports/taisei/` (Taisei
Project v1.4.6, SDL3 `gl33`, relocatable + packaged assets, `playos_sdl`
input/lifecycle integration, static-musl `bin/game` wrapper); see its `README.md`
for build usage and validation. The generic procedure — build/pin, bridge
wiring, fullscreen PlayOS quirk, storage mapping, sandbox audit and verification —
is in [sdl3-porting.md](sdl3-porting.md), using Taisei as the worked example.

## Troubleshooting (quick)

See [`troubleshooting.md`](troubleshooting.md) for the long-form failure guide.

| Symptom | Cause | Fix |
|---|---|---|
| `error: PLAYOS_SDK must point…` | env not exported | `export PLAYOS_SDK=/path/to/playos-tools/sdk` |
| `templates directory not found` (CLI) | SDK/templates checkout missing | run `export-sdk.sh` or set `PLAYOS_TEMPLATES_DIR` |
| `no display available for the desktop profile` | `DISPLAY`/`WAYLAND_DISPLAY` unset | run `playos run --profile desktop` in a graphical session, or use build/test/emulator |
| `unsupported_build_system` (Cargo/Zig) | `playos build` supports CMake/Meson projects; `rust-game`/`zig-game` use external toolchains | use `cargo`/`zig` directly and run `sdk/scripts/check-ffi-starters.sh` |
| `sdl3_desktop` WARN/FAIL in `doctor` | SDK was exported before S129 or host SDL3 missing | re-run `export-sdk.sh` or install host `sdl3` + `playos-sdl` development packages |
| `not_a_dev_device` | devd is older than Sprint 94 (no `games_deploy` capability) | update the dev image so `playos-devd` advertises `games_deploy` |
| `device_unreachable` / `device_unauthorized` | SSH tunnel or per-boot token failed | check the Ally runs a dev image and SSH works; omit `--token` to fetch the fresh token over SSH |
| `game_running` (deploy) | same-id game is running | close it or pass `--replace-running` |
| `api_version N is greater than SDK PLAYOS_API_VERSION` | manifest targets a newer API | set `api_version` ≤ the SDK's `PLAYOS_API_VERSION` (currently 1) |
| `manifest executable not found in project files` (pkg package) | `bin/game` not staged in the project | build/stage the executable before `playos pkg package` |
| `invalid_signature` (pkg verify) | package signed with a non-dev key or tampered | pass `--key <pub>` (e.g. `~/.playos/dev-key.pub`) or sign with the repo dev key |
| `store_not_initialized` | no `catalog.json`/keys in the store dir | run `playos store init <dir>` |
| `unsupported_store_url` | non-http(s) `--store` URL | use an `https://` marketplace URL or a local store directory |
| `unauthorized` / `forbidden_publisher` (publish) | missing/expired token or no `publisher`/`admin` role | pass a fresh Keycloak access token for a publisher client |
| `package_conflict` (publish) | same `app_id`/`version` already exists with a different `sha256` | bump the manifest version before republishing |
| `payload_too_large` (publish) | upload exceeds the store's configured limit | reduce the package or ask the store operator to raise `PLAYOS_MARKETPLACE_MAX_UPLOAD_BYTES` |
| `store_error` (publish) | hosted store unreachable/5xx | check the store URL/network and retry; details report the HTTP status |
| `sdk_manifest` FAIL in `doctor` | manifest invalid or values mismatch the SDK/bundle | unpack a fresh bundle or fix the manifest; see `docs/quickstart.md` |
| `sdk_manifest_checksums` FAIL | `checksums.sha256` missing/mismatched/extra files | re-extract the archive; verify the `.sha256` sidecar first |
| `glslangValidator not found` | missing host shader compiler | `apt install glslang-tools` (or set `PLAYOS_SPIRV_COMPILER`) |
| `cglm/types.h: No such file` / doubled SDK paths | Buildroot `host/bin/pkg-config` injects a sysroot | use host `pkg-config` / the generated cross file; do not add Buildroot `host/bin` before `/usr/bin` for port builds |
| Meson configure fails in a port | system Meson too old (`1.3.2`) | put `output/<target>/host/bin` first on `PATH` (Meson 1.12.1) or `pipx install meson`; needs >= 1.10 for Taisei |
| `wayland-scanner` fails parsing a protocol XML | host scanner 1.22 vs wayland-protocols 1.50 | use `output/<target>/host/bin/wayland-scanner` (1.24) |
| SDK `ar` prints `plugin needed to handle lto object` | old export without LTO plugin | re-run `export-sdk.sh` (asserted by `smoke.sh`) |
| `libplayos` mismatch / multiple `.so.0.x` in `sdk/lib` | stale exported payload | re-run `scripts/export-sdk.sh output/<target>` |
| Device binary fails with `not found` | built with host glibc compiler | rebuild with `build-device.sh`; `file` must show `ld-musl-x86_64.so.1` |
| `libSDL3.so.0` links to a host SDL3 | host pkg-config leaked into device build | device scripts isolate `PKG_CONFIG_LIBDIR=$SDK/pkgconfig`, `PKG_CONFIG_PATH` frameworks only |

## Assets, audio, shaders and localization (Sprint 130)

`playos asset check` validates project content read-only with stdlib-only header parsing:
the manifest icon must be a square PNG (32..1024 px), images/audio/shader/SPIR-V headers
are checked, and locales follow the `assets/locales/<locale>.json` convention (`en.json`
baseline, flat string objects, duplicate/parity checks). Findings are deterministic
`playos-asset-check-v1` entries (`asset.manifest`, `asset.path`, `asset.icon`,
`asset.image`, `asset.audio`, `asset.shader`, `asset.locale`, `asset.size`); see
[`assets.md`](assets.md) for caps, rules and the parked `playos asset optimize` /
glslang compile scope. No manifest schema change is introduced.

## Rules

- Device binaries **must** be musl-linked — never use a glibc host compiler
  for the device profile.
- The same `game.c` must build for all four profiles (device, desktop, emulator, session); do not fork source.
- Tooling stays engine-agnostic: core pkg-config and scripts never assume raylib.
- The public ABI is frozen at `PLAYOS_API_VERSION 1` — do not change headers.
- Games use `libplayos` for platform services; do not touch `/run/playos`, DRM/KMS,
  reserved buttons or raw evdev directly. Audio goes through ALSA / platform API.


## Delta and patch-based app updates (Sprint 132)

The PlayOS Store supports signed delta updates (`.gpd`, `gpd-1`) while keeping
`gpk-1` packages and `catalog-v1` unchanged. Deltas are advertised in a separate
store-signed `deltas.json` (`store-deltas-v1`) sibling of `catalog.json`; older
clients never fetch it and continue downloading full packages.

- `playos pkg delta --from old.gpk --to new.gpk -o app-<from>-to-<to>.gpd [--key KEY]`
  builds a deterministic Ed25519-signed delta using content-defined chunking
  (`cdc-gear64`, min 16 KiB / average 64 KiB / max 256 KiB) and copy/insert
  recipes; unchanged files are copied from the installed base, changed files
  reuse base byte ranges and insert only new bytes. No compression is used in
  v1; the delta generator verifies both input `.gpk` packages first.
- `playos pkg verify-delta <file.gpd> [--key PUB] [--base-dir DIR]` verifies
  container structure/header/compatibility/signature/insert blobs; with
  `--base-dir` it validates the installed base files, replays recipes into a
  temporary target and verifies target file hashes, target Merkle root and
  canonical manifest. Delta errors use `base_mismatch`/`catalog_mismatch` plus
  the canonical package error names.
- `playos publish --store <url|dir> new.gpk` automatically selects previous
  version(s) (hosted catalog lookup or local prior `.gpk` files) and uploads
  signed deltas after the full package; `--delta-from old.gpk` (repeatable)
  supplies explicit bases, `--no-delta` disables deltas, `--delta-key` selects
  the delta signing seed (hosted `--key` may also be used), and
  `--no-publish` skips delta upload for drafts. Auto mode skips deltas larger
  than 90% of the target package. Delta failures never block full publish and
  report `delta_skipped`. Hosted JSON adds a `deltas` list; local static stores
  write `deltas.json` and `deltas/<app_id>/<from>-to-<to>.gpd` and
  `playos store verify` validates them when present.
- On device, `playos-store-worker update` fetches the optional sibling
  `deltas.json`, matches the installed version and entitlement package sha,
  downloads/applies the `.gpd` into `.new`, verifies target hashes/Merkle/
  manifest and atomically swaps; any missing/mismatched base or delta failure
  transparently falls back to the full `.gpk` path. Shell Store UI/events and
  `PLAYOS_API_VERSION` are unchanged.

## Licenses and manifest metadata (Sprint 154)

PlayOS SDK tooling and templates are MIT-licensed (see `LICENSE`, `NOTICE`,
`docs/THIRD_PARTY_NOTICES.md`); games you build keep whatever license you choose. Add an
optional `"license": "MIT"` (or another SPDX identifier) to `manifest.json`; `playos
publish` carries it into Store app metadata when not already set. See
https://playos.dev/licenses.html for the PlayOS license stack and third-party notices.
