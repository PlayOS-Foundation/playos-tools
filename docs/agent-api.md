# Agent-Native SDK Surface (Sprint 137)

The PlayOS SDK is built to be driven by AI agents and automation as well as people. Five
additions make the project lifecycle machine-readable and bounded while keeping the CLI the
single implementation: `playos context`, `playos explain`, a project `AGENTS.md` written by
`playos new`, the stdlib-only `playos mcp` stdio server, and `playos session --screenshot`.
Sprint 138 extends the surface with recipes and procedural generators (`sdk_asset_generate`,
`recipe.valid`, `playos asset generate`, template `recipes` metadata, `recipe` on
`sdk_project_new`); see [`recipes.md`](recipes.md). Spec:
`playos-spec/src/sdk-agent-surface.md`.

## `playos context`

Returns one compact, deterministic payload describing the SDK so an agent can orient itself
without reading long docs.

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
"$PLAYOS_SDK/bin/playos" context --json
"$PLAYOS_SDK/bin/playos" context --format markdown
"$PLAYOS_SDK/bin/playos" context --template raylib-game --json
```

| Option | Meaning |
|---|---|
| `--json` / `--format json` | emit one JSON object on stdout (`playos-sdk-context-v1`) |
| `--format markdown` | human/agent-readable markdown (default) |
| `--template ID` | scope the payload to one canonical template, adding a `template` object with `required_files`; unknown id exits 2 with `unknown_template` |

JSON fields (stable order): `schema` (`playos-sdk-context-v1`), `cli_version`, `api`
(`version`, `minor`, `libplayos`, `exported`, `headers`, `symbols`), `profiles`, `templates`,
`manifest_schema`, `commands` (sorted CLI subcommands), `error_codes` (compact
`{code, kind, summary, doc}` catalogue entries), `limits`, `docs`, and, with `--template`,
`template`.

- The payload is deterministic: no timestamps, and no host paths beyond the SDK root. It is
  bounded to 96 KiB (`MAX_CONTEXT_JSON_BYTES`).
- `api` is derived from the exported SDK (`include/playos/*.h` parsed with a tolerant
  regex, `libplayos` version, `PLAYOS_API_VERSION`). In a checkout without an exported SDK,
  `api.exported` is `false`, `headers`/`symbols` are empty and the version falls back to
  the bundled header/schema constants.
- `templates` comes from the canonical templates directory (9 templates; each entry
  includes `recipes` metadata `[{id,title,genre}]`, empty for templates without packs). If
  it is missing, the list is empty; `--template` fails with `templates_missing` (exit 2).

## `playos explain`

Answers "what does this code mean and how do I fix it?" for any stable code in the SDK
catalogue.

```sh
"$PLAYOS_SDK/bin/playos" explain asset.icon --json
"$PLAYOS_SDK/bin/playos" explain manifest.valid
"$PLAYOS_SDK/bin/playos" explain build_failed --json
```

The payload is `playos-explain-v1`: `schema`, `ok`, `code`, `kind`, `summary`, `doc`
(repo-relative doc path), `cli_commands` and optional `hint`. Kinds:

| Kind | Count | Source |
|---|---|---|
| `error` | 114 | every literal `CliError` code in `sdk/py/playos_cli/*.py` plus `error` (includes `unknown_recipe`, `recipe_invalid`, `unknown_asset_kind`, `asset_write_failed`) |
| `check` | 9 | `playos check` check IDs (`check.CHECK_IDS`; includes `recipe.valid`) |
| `asset-finding` | 8 | `playos asset check` finding IDs (`asset.FINDING_IDS`) |

Total: 131 catalogue entries.

The catalogue lives in `sdk/py/playos_cli/codes.py` (`ERROR_CODES`, `CHECK_CODES`,
`ASSET_FINDING_CODES`, `CATALOGUE`, `lookup`, `explain`). Host tests assert two-way drift
coverage: every CLI `CliError` code, check ID and asset finding ID has an entry, and every
entry points to an existing doc. Adding a code/check/finding requires an entry in
`codes.py`. An unknown code exits 2 with the structured error `unknown_code`; the catalogue
can be listed from `playos context --json` under `error_codes`.

## Project `AGENTS.md`

`playos new <template> <dir>` (optionally `--recipe PACK` for `raylib-recipe`) writes
`<dir>/AGENTS.md` in addition to manifest, README, lockfile and recipe data. The file is
deterministic (derived from template, manifest, CLI/API versions, build system and recipe)
and covers:

- project identity (id, version, template, build system, variants, CLI and API versions),
- the command loop (`context --json`, `validate`, `asset check`, `check`, `build` per
  profile, `session`, `run`, `test`, `explain`, `lock update`, `pkg package/verify`),
- the hard rules (use `libplayos` only; audio/foreground lifecycle; manifest constraints;
  locale files; validate/check/explain),
- the recipe id/`data/recipe.json` and generator hint when the project is a recipe project,
- pointers to the committed docs (including `docs/recipes.md` for recipes).

Rewriting preserves an existing `AGENTS.md` unless `--force` is passed; identical content
is a no-op. `playos new --json` reports `agents_md`, `agents_md_written`, `lock_path` and
`lock`. `project_agents.write_agents_md` can regenerate it for existing projects.

## `playos mcp`

`playos mcp` runs a stdio MCP server: line-delimited JSON-RPC 2.0 on stdin/stdout (logs
only on stderr), protocol version `2024-11-05`, `serverInfo.name` `playos-sdk`. It is
stdlib-only (no `mcp` package) and mirrors `tools/playos-dev/playos_dev_mcp.py`.

Methods: `initialize` (returns `protocolVersion`, `capabilities.tools`, `serverInfo`),
`notifications/initialized` (no response), `tools/list`, `tools/call`. Unknown methods
return JSON-RPC `-32601`; malformed JSON `-32700`; non-object requests `-32600`. Tool results
are one `content` item with `type: "text"` whose `text` is the JSON payload; failures return
`isError: true` with the structured `{"ok": false, "error": {...}}` payload (never a
process crash).

| Tool | Arguments | Runs |
|---|---|---|
| `sdk_context` | `format?` (`json\|markdown`), `template?` | in-process |
| `sdk_explain` | `code` (required) | in-process |
| `sdk_templates_list` | — | in-process |
| `sdk_project_new` | `template`, `dir` (required), `id?`, `name?`, `version?`, `description?`, `recipe?`, `force?` | in-process |
| `sdk_validate` | `dir?` (default `.`) | in-process |
| `sdk_check` | `dir?`, `report?` | in-process |
| `sdk_asset_check` | `dir?` | in-process |
| `sdk_asset_generate` | `kind`, `seed`, `out` (required) — `playos-asset-generate-v1` | in-process |
| `sdk_logs_local` | `session_root?`, `lines?` (default 50, max 500) | in-process |
| `sdk_doctor` | — | in-process |
| `sdk_lock_update` | `dir?` | in-process |
| `sdk_pkg_package` | `out` (required), `dir?` | in-process |
| `sdk_pkg_verify` | `file` (required) | in-process |
| `sdk_build` | `profile` (required), `dir?`, `variant?`, `build_dir?`, `timeout_s?` | child CLI |
| `sdk_run_desktop` | `dir?`, `build?` (default true), `timeout_s?` | child CLI |
| `sdk_session_run` | `dir?`, `build?`, `no_build?`, `size?`, `no_overlay?`, `launch?`, `screenshot?`, `timeout_s?` | child CLI |
| `sdk_session_screenshot` | `dir?`, `launch?`, `size?`, `no_overlay?`, `timeout_s?` | child CLI |
| `sdk_test` | `dir?`, `profiles?`, `report?`, `runtime?`, `acceptance?`, `acceptance_timeout?`, `screenshot?`, `screenshot_dir?`, `require_session?`, `keep?`, `timeout_s?` | child CLI |

The tool list has **18** tools (17 from S137 + `sdk_asset_generate`); `sdk_templates_list`
returns each template's `recipes` metadata, and `sdk_project_new` accepts `recipe` for
`raylib-recipe`. `sdk_test` also exposes the Sprint 139 acceptance tier
(`acceptance`, `acceptance_timeout`, `screenshot`, `screenshot_dir`, `require_session`,
`keep`) and returns the same `playos-test-report-v1` + `playos-acceptance-v1` payload as
`playos test --acceptance --json`.

- Timeouts: default 900 s for `sdk_build`/`sdk_test`, 30 s for `run_desktop` and session
  tools; capped at 3600 s (`MAX_TIMEOUT`). A negative or non-numeric timeout is a `usage`
  error.
- Long-running tools spawn `sdk/bin/playos <args> --json` in a child process group and kill
  the group on timeout (`signal.SIGKILL`); the structured error code is `timeout`.
- Schemas are strict (`additionalProperties: false`); unknown arguments and unknown tool
  names return `usage` / `unknown_tool` errors as data.
- Outward-facing actions (deploy, publish, store, device, auth) are intentionally absent
  from the tool list; nothing can flash, publish or spend credentials. `playos mcp` does not
  read stdin outside JSON-RPC lines.

## `playos session --screenshot`

`playos session --screenshot FILE [--screenshot-timeout S]` (and `playos run --profile
session --screenshot FILE`) starts the hosted session, waits for the shell, requests a
screenshot through the shell's `SIGUSR1` handler (compositor screencopy path), copies the
PNG to `FILE` and stops the session.

| Option | Meaning |
|---|---|
| `--screenshot FILE` | output PNG path (relative paths resolve from the current directory); capture replaces the normal monitoring loop and the session is torn down after capture |
| `--screenshot-timeout S` | seconds to wait for shell readiness, optional `--launch` game start and the PNG (default 10.0) |

With `--launch`, the command first waits for the game to start (`async: game started` in
`shell.log`, `GameSurfaceReady` in `session.log` or `GAME_FOREGROUND` in `compositor.log`)
before signalling `SIGUSR1`. `--json` adds a `screenshot` object:

```json
{
  "path": "/abs/out.png",
  "source_path": "/session/data/profiles/default/screenshots/playos-123.png",
  "width": 1280,
  "height": 720,
  "bytes": 41234,
  "sha256": "…",
  "captured_by": "shell"
}
```

The PNG signature and IHDR dimensions are validated before returning. Failure codes:
`shell_not_ready` (shell not running), `game_start_timeout` (`--launch` game did not start
in time), `screenshot_timeout` (PNG not written before the deadline), `screenshot_failed`
(shell exited, shell logged `(ok=0)`, or an invalid PNG). All are exit 1 with structured
`--json` errors, and the session is always torn down.

## Agent workflow example

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
# 1. orient
"$PLAYOS_SDK/bin/playos" context --json > /tmp/playos-context.json
# 2. scaffold (writes manifest, README, lockfile and AGENTS.md)
"$PLAYOS_SDK/bin/playos" new raylib-2d-starter my-game
# 3. validate content and contract
"$PLAYOS_SDK/bin/playos" asset check my-game --json
"$PLAYOS_SDK/bin/playos" check my-game --json
# 4. build and preview on the host
"$PLAYOS_SDK/bin/playos" build my-game --profile session
"$PLAYOS_SDK/bin/playos" session my-game --no-build --launch --screenshot preview.png --json
# 5. full project test and packaging
"$PLAYOS_SDK/bin/playos" test my-game --json
"$PLAYOS_SDK/bin/playos" pkg package my-game my-game.gpk
```

An MCP client starts `$PLAYOS_SDK/bin/playos mcp` over stdio and calls `sdk_context`,
`sdk_project_new`, `sdk_asset_check`, `sdk_check`, `sdk_build`, `sdk_session_screenshot`,
`sdk_test` instead of shelling out; errors come back as `isError: true` payloads with the
same codes `playos explain` documents.

## Limits and safety

- The context payload is capped at 96 KiB and the code catalogue is bounded; `sdk_logs_local`
  returns at most 500 lines per log; recipe files are capped at 64 KiB and generator output
  sizes/dimensions/durations are fixed per kind.
- Long-running MCP tools are bounded by `timeout_s` and kill their child process group; none
  of them wait for interactive input.
- `playos mcp` never exposes deploy/publish/store/device/auth actions and never prints
  tokens; existing `PLAYOS_*` token variables stay environment-only.

## Related docs

- [`sdk.md`](sdk.md) — SDK layout, CLI reference and profiles
- [`session.md`](session.md) — desktop-hosted PlayOS session and screenshot mechanics
- [`assets.md`](assets.md) — asset/audio/shader/localization validation
- [`recipes.md`](recipes.md) — game recipes, recipe.valid and procedural generators
- [`troubleshooting.md`](troubleshooting.md) — common failures and fixes
