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
- `sdk/bin/playos` + `sdk/py/playos_cli/` — unified CLI (Sprint 91/S94): `templates list`,
  `new`, `validate`, `build`, `run` (desktop/emulator/device), `deploy`, `logs`, `test`,
  `doctor`, `sdk info`; stdlib only; `--json` one-object contract; exit 0/1/2; tests in
  `sdk/tests/`.
- `.gpk` packaging and static stores (Sprint 93): `playos pkg package|verify|inspect`,
  `playos store keygen|init|add|sign-catalog|verify|serve`, `playos publish` v1 (local
  static store only); vendored stdlib Ed25519; docs `docs/packaging.md`; no on-device
  `.gpk` install client yet.
- Device deploy/run/log (Sprint 94, dev images only): `playos deploy <project|.gpk>`,
  `playos run --profile device`, `playos logs <id> --profile device`
  (`sdk/py/playos_cli/{device,deploy}.py`); `playos-dev games deploy` + MCP `dev_games`
  deploy action; devd `game_tar` upload + `games_deploy` atomic install; `.gpk` inputs
  verify + extract (`package.extract_package`); fake-devd tests in `sdk/tests/` and
  `tools/playos-dev/tests/`.
- Standalone SDK bundle (Sprint 92): root `sdk-manifest.json` (schema v1) + `checksums.sha256`,
  `playos sdk info` manifest fields, `playos doctor --verify-checksums`; built by
  `playos-refdistro/scripts/export-sdk-bundle.sh`; docs `docs/quickstart.md`,
  `docs/THIRD_PARTY_NOTICES.md`.
- `templates/` — `gl-wsi`, `raylib-game`, `sdl3-game` (Meson), `vulkan-wsi`.
- `docs/` — `sdk.md`, `quickstart.md`, `graphics.md`, `sdl3-porting.md`,
  `cloud-services.md`, `packaging.md`, `benchmarking.md`, `THIRD_PARTY_NOTICES.md`.
- `tools/check-sdk-docs.sh` — doc/path/skill/syntax truth check; CLI unit tests, fake devd
  deploy tests, `tools/playos-dev` tests and smoke run in `.github/workflows/sdk-verify.yml`.

## Planned (Sprint 95, not implemented yet)

Deeper cookbook/API/agent content and richer starters; on-device `.gpk` store client
(S24+). Do not present them as available.

## Rules for changes here

1. **Spec-conformant artifacts** — `.gpk` per Part X (`package-format.md`) and store v1
   catalogs per Part XIII/`catalog-v1.json`; validate against `playos-spec/schemas/`.
2. **Engine-agnostic core** — no assumption of raylib or any single engine.
3. **Cross-platform where practical** — Windows/macOS/Linux; SDK build hosts are Linux.
4. **Spec first** — formats specified before tools depend on them.
5. **Deterministic & scriptable** — CI-friendly commands.
6. **Keep docs/skills truthful** — run `tools/check-sdk-docs.sh` after doc, template or
   skill changes; never reference removed pre-Sprint-57 raylib paths in active docs.
