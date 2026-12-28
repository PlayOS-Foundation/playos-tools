# Copilot instructions — playos-tools

Developer tooling for PlayOS: the layered SDK, starter templates, engine ports,
`playos-dev` CLI/MCP and SDK documentation. Formats are defined in
[`playos-spec`](https://github.com/PlayOS-Foundation/playos-spec) (Part X + `schemas/`).
Also read `AGENTS.md` and `docs/sdk.md`.

## Implemented surface

- `sdk/` — Platform Core + optional raylib 6.0 (ES3/GL43) and SDL3 3.4.20 frameworks,
  cglm 0.9.7, static `playos_sdl` bridge; CMake/Meson device builds; cloud manifest
  validation (`sdk/scripts/validate-manifest.py`); `smoke.sh`, `validate-templates.sh`,
  `test-playos-sdl.sh`.
- `sdk/bin/playos` + `sdk/py/playos_cli/` — unified CLI (Sprint 91/S94/S122/S123/S128):
  `templates list`, `new`, `validate`, `check`, `build`, `run` (desktop/emulator/device),
  `dev` (watch loop), `deploy`, `logs`, `profile`/`bench`/`crash`, `test` (`--profile`/
  `--report`/`--runtime`), `ci init`, `doctor` (`--project`), `lock update`, `sdk info`/
  `fetch-emulator`/`install`/`use`/`update`/`list`; stdlib only; `--json` one-object
  contract; exit 0/1/2; tests in `sdk/tests/`. `check.py` defines the fixed contract check
  IDs and `playos-test-report-v1`; `ci_init.py` generates `.github/workflows/playos-ci.yml`;
  `workbench.py` implements watch/dev queries; `emulator.py` verifies/caches emulator
  payloads; `lock.py` handles `playos.lock.json`/compatibility; `sdk_manager.py` installs
  verified bundles; `host.py` implements the Linux/WSL2 host matrix.
- `.gpk` packaging and static stores (S93/S117): `playos pkg package|verify|inspect`,
  `playos store keygen|init|add|sign-catalog|verify|serve`, `playos publish` (local static
  store or hosted `--store https://... --token`); vendored stdlib Ed25519; docs
  `docs/packaging.md`; on-device `.gpk` install/worker/Store UI are S24/S119/S121.
- Device deploy/run/log (Sprint 94, dev images only): `playos deploy <project|.gpk>`,
  `playos run --profile device`, `playos logs <id> --profile device`
  (`sdk/py/playos_cli/{device,deploy}.py`); `playos-dev games deploy` + MCP `dev_games`
  deploy action; devd `game_tar` upload + `games_deploy` atomic install; `.gpk` inputs
  verify + extract (`package.extract_package`); fake-devd tests in `sdk/tests/` and
  `tools/playos-dev/tests/`.
- Developer workbench/MCP/emulator (Sprint 123): `playos dev`, `profile`/`bench`/`crash`,
  `sdk fetch-emulator`, `PLAYOS_EMULATOR_IMAGE`/cache resolution; MCP `dev_select` and
  parity fields (29 tools); refdistro `scripts/export-emulator-bundle.sh`.
- SDK lockfile/manager/host matrix (Sprint 128): `playos.lock.json` v1 + schema,
  `playos lock update`, compatibility in validate/build/test/doctor, `sdk install/use/update/
  list`, Linux/WSL2 host matrix + ADR-0026; `sdk/tests/test_playos_lock_sdk.py`.
- Standalone SDK bundle (Sprint 92): root `sdk-manifest.json` (schema v1) + `checksums.sha256`,
  `playos sdk info` manifest fields, `playos doctor --verify-checksums`; built by
  `playos-refdistro/scripts/export-sdk-bundle.sh`; docs `docs/quickstart.md`,
  `docs/THIRD_PARTY_NOTICES.md`.
- Delta and patch-based app updates (Sprint 132): `playos pkg delta` /
  `verify-delta`, `playos publish --delta-from/--no-delta`, signed `.gpd`
  (`gpd-1`) and `deltas.json` (`store-deltas-v1`); `catalog-v1`/GPK1 unchanged,
  worker delta-first with full `.gpk` fallback; schemas/tests in `sdk/`.
- Raylib and SDL3 starter expansion (Sprint 129): host SDL3 desktop framework
  (`sdk/frameworks/sdl3/desktop`) + desktop `playos.pc`, Meson desktop profile in
  `build-desktop.sh`, `doctor` `sdl3_desktop`, `cpp-game`/`rust-game`/`zig-game`
  templates, `sdk/scripts/check-ffi-starters.sh`; no engine kits.
- `templates/` — `gl-wsi`, `raylib-game`, `raylib-2d-starter`, `cpp-game`, `sdl3-game`
  (Meson), `vulkan-wsi`, `rust-game`, `zig-game`.
- `docs/` — `sdk.md`, `quickstart.md`, `cookbook.md`, `api-reference.md`, `porting.md`,
  `ci.md`, `troubleshooting.md`, `graphics.md`, `sdl3-porting.md`, `cloud-services.md`,
  `packaging.md`, `benchmarking.md`, `THIRD_PARTY_NOTICES.md`.
- S95 checks: C++ header compile/link (`sdk/tests/cpp_headers.cpp`), exported-SDK
  `smoke.sh`, API-symbol/doc checks in `tools/check-sdk-docs.sh`.
- `tools/check-sdk-docs.sh` — doc/path/skill/syntax truth check; CLI unit tests, fake devd
  deploy tests, `tools/playos-dev` tests and smoke run in `.github/workflows/sdk-verify.yml`.

## Planned (future SDK sprints, not implemented yet)

S124/S125 hardware runtime APIs, S126 publisher self-service, S127 cloud saves, optional
S130/S131 (see `playos-spec/src/sprints/roadmap.md`). Do not present them as available;
S122 contract checks/CI, S123 developer workbench/MCP/emulator fetch, S128 lockfile/SDK
manager/host matrix, S129 Raylib and SDL3 starter expansion and on-device `.gpk`
install/worker/Store UI are already implemented.

## Rules for changes here

1. **Spec-conformant artifacts** — `.gpk` per Part X (`package-format.md`) and store v1
   catalogs per Part XIII/`catalog-v1.json`; validate against `playos-spec/schemas/`.
2. **Engine-agnostic core** — no assumption of raylib or any single engine.
3. **Cross-platform where practical** — Windows/macOS/Linux; SDK build hosts are Linux.
4. **Spec first** — formats specified before tools depend on them.
5. **Deterministic & scriptable** — CI-friendly commands.
6. **Keep docs/skills truthful** — run `tools/check-sdk-docs.sh` after doc, template or
   skill changes; never reference removed pre-Sprint-57 raylib paths in active docs.
