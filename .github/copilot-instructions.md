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
- `templates/` — `gl-wsi`, `raylib-game`, `sdl3-game` (Meson), `vulkan-wsi`.
- `docs/` — `sdk.md`, `graphics.md`, `sdl3-porting.md`, `cloud-services.md`,
  `benchmarking.md`.
- `tools/check-sdk-docs.sh` — doc/path/skill/syntax truth check (runs in
  `.github/workflows/sdk-verify.yml`).

## Planned (Sprints 91–95, not implemented yet)

Unified `playos` CLI, standalone versioned SDK bundle, `.gpk` packaging/store tooling,
dev device deploy/run/log loop, deeper cookbook/API/agent content. Do not present them as
available.

## Rules for changes here

1. **Spec-conformant artifacts** — `.gpk` per the spec (planned S93); validate against
   `playos-spec/schemas/`.
2. **Engine-agnostic core** — no assumption of raylib or any single engine.
3. **Cross-platform where practical** — Windows/macOS/Linux; SDK build hosts are Linux.
4. **Spec first** — formats specified before tools depend on them.
5. **Deterministic & scriptable** — CI-friendly commands.
6. **Keep docs/skills truthful** — run `tools/check-sdk-docs.sh` after doc, template or
   skill changes; never reference removed pre-Sprint-57 raylib paths in active docs.
