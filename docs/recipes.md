# Game Recipes and Procedural Content Kit (Sprint 138)

PlayOS recipes give humans and AI agents a declarative, validated way to generate a small
game: a bounded `game-recipe-v1` JSON document, a data-driven `raylib-recipe` template
runtime with bundled recipe packs, and deterministic stdlib-only asset generators. Recipe
data is content, not scripting — there is no eval/JS/Lua and no executable reference.

- Schema: `playos-spec/schemas/game-recipe-v1.json` (bundled copy in
  `sdk/py/playos_cli/schemas/game-recipe-v1.json`, SHA-256 pinned)
- Validator: `sdk/py/playos_cli/recipe.py` (`validate_recipe`, `load_project_recipe`)
- Runtime template: `templates/raylib-recipe/` (`src/recipe.c` parser + `src/main.c`)
- Generators: `sdk/py/playos_cli/assetgen.py` (`playos asset generate`)

## Quick start

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
"$PLAYOS_SDK/bin/playos" templates list --json           # raylib-recipe recipes metadata
"$PLAYOS_SDK/bin/playos" new raylib-recipe my-game       # default pack: arcade-dodge
"$PLAYOS_SDK/bin/playos" new raylib-recipe my-game --recipe star-shooter
"$PLAYOS_SDK/bin/playos" check my-game --json            # recipe.valid (9th check ID)
"$PLAYOS_SDK/bin/playos" asset check my-game --json
"$PLAYOS_SDK/bin/playos" build my-game --profile session
"$PLAYOS_SDK/bin/playos" session my-game --no-build --launch --screenshot preview.png --json
```

Bundled recipe packs live under `templates/raylib-recipe/recipes/`:

| Pack | Genre | Objective | Notes |
|---|---|---|---|
| `arcade-dodge` (default) | `dodge` | `survive` 30 s | free movement, drifting hazards, static collectibles |
| `star-shooter` | `shooter` | `score` 100 (60 s limit) | horizontal player with bullets, patrol/shoot enemies, drifting stars |
| `brick-breaker` | `breaker` | `clear` (90 s limit) | horizontal paddle, bouncing ball, 8×4 / 8×3 brick grids |

`playos new raylib-recipe <dir> --recipe <pack>` installs the chosen pack to
`data/recipe.json`, removes the template's `recipes/` directory from the scaffold, and
validates the result (`recipe_invalid` exit 1 if a bundled pack is broken). Unknown or
missing pack ids on recipe templates, or `--recipe` on a template without packs, exit 2
with `unknown_recipe`. `--json` adds `recipe` and `recipe_path` (null for non-recipe
templates). `playos templates list --json` / `playos context --json` expose a `recipes`
list (`[{id,title,genre}]`, `[]` for other templates) per template.

## Recipe schema `game-recipe-v1`

Strict objects (`additionalProperties: false`), project-relative asset references, and
explicit bounds. The file is `data/recipe.json` (canonical path; no manifest change) and
is capped at 64 KiB.

| Field | Required | Rules |
|---|---|---|
| `schema` | yes | `"game-recipe-v1"` |
| `id` | yes | slug `[a-z0-9][a-z0-9-]{0,31}` |
| `title` | yes | 1..80 chars |
| `genre` | yes | slug `[a-z0-9][a-z0-9-]{0,23}` |
| `version` | yes | `N.N.N` |
| `palette` | yes | object `{bg, fg, accent, danger?}` — colors `#RRGGBB`; `danger` defaults to `accent` at runtime |
| `player` | yes | `sprite` (safe rel `.png`, exists), `movement` (`free\|horizontal`), `speed` 40..400, `lives` 1..9, `fire` (`none\|bullet`); optional `fire_interval_s` 0.05..3.0 (default 0.25), `size` 8..128 (default 32) |
| `entities` | yes | 1..32 unique ids; see table below |
| `levels` | yes | 1..8 unique ids; each `spawns` 0..32 entries |
| `rules` | yes | `objective` (`survive\|score\|clear`), `duration_s` 5..600 (required for `survive`, optional time limit otherwise), `target_score` 1..1000000 (required for `score`, rejected otherwise) |
| `audio` | no | strict `{shoot?, hit?, pickup?}` — each safe rel `.wav`, exists |

### Entities and behavior matrix

Each entity: `id` (slug), `kind`, `behavior`, `sprite` (safe rel `.png`, exists), `size`
8..128, `speed` 0..600, optional `hits` 1..10 (default 1), `score` 0..10000 (default 0).

| `behavior` | Allowed `kind`s | Runtime behavior |
|---|---|---|
| `static` | `enemy`, `hazard`, `collectible`, `brick` | stays in place |
| `patrol` | `enemy`, `hazard` | moves horizontally, bounces at canvas edges |
| `drift` | `enemy`, `hazard`, `collectible` | moves downward, despawns below the canvas |
| `chase` | `enemy`, `hazard` | moves toward the player at `speed` |
| `shoot` | `enemy` | patrols and fires a projectile at the player every 0.8 s |
| `bounce` | `ball` | ball/puck: bounces off walls, player, and bricks |

### Levels and spawns

Each spawn: `entity` (id ref in `entities`), `pattern` (`top\|sides\|random\|grid`),
`count` 1..64, optional `interval_s` 0.1..10 (default 1.0), `delay_s` 0..300 (default 0).
`pattern: "grid"` requires `cols` 1..16 and `rows` 1..8 with `count == cols*rows` (the
product is bounded by `count`, so ≤ 64); other patterns reject `cols`/`rows`.

Patterns: `top` spreads entities evenly across the width at the top edge — `drift`
entities start above the canvas (`y = -size`) so they enter from the top, while other
behaviors (e.g. `patrol`/`shoot`) start immediately visible at `y = size/2 + 60`;
`sides` alternates left/right; `random` picks bounded positions with the deterministic
runtime PRNG; `grid` spawns all `cols*rows` entities at once in evenly spaced rows after
`delay_s`. `ball` entities spawn at the player position with an upward diagonal velocity
regardless of pattern position.

### Runtime rules (`templates/raylib-recipe`)

The runtime draws on a virtual 1280×720 canvas scaled/letterboxed to the window. Fixed
arrays cap live entities at 256 and projectiles at 128; no dynamic allocation in the hot
loop. Missing/invalid recipe logs a clear error and exits non-zero before opening a window.

- **Input:** left stick/D-pad moves the player (`horizontal` fixes Y near the bottom);
  SOUTH/A fires when `fire: "bullet"`; B (EAST), `TERMINATE`, SIGINT/SIGTERM exit 0.
- **Lives:** contact with an `enemy`/`hazard` or an enemy projectile costs one life (1.0 s
  invulnerability) and removes the contacting entity/projectile; at 0 lives the run is
  lost. Losing the `ball` below the canvas costs one life and respawns it at the player.
- **Scoring:** `collectible` contact and destroyed `enemy`/`brick` add `score`;
  `enemy`/`brick` `hits` are decremented by player projectiles or the ball.
- **Objectives:** `survive` wins at `duration_s`; `score` wins at `target_score` (and
  loses at `duration_s` when present); `clear` advances levels when spawns are exhausted
  and no `brick` remains, and wins after the last level (or loses at `duration_s` when
  present). `survive`/`score` advance levels at `duration_s / levels` (15 s per level when
  no duration). After a win/loss the run auto-restarts after 2.5 s.
- **Saves:** best score lives in the per-profile saves directory as `recipe-best.txt`
  (`playos_storage_get_saves_path` + `playos_storage_atomic_write`). It is saved
  immediately on win/lose and again on clean exit; the runtime logs `best score saved:
  <score> (rc=<rc>)`.
- **Runtime logs (`PLAYOS_LOG_*`):** recipe load, controller
  connected/disconnected transitions, `life lost: lives=N`, `score=N`, `won: score=…`,
  `lost: score=…`, and best-score saves; invalid recipes log the validation reason and
  exit non-zero before opening a window.
- **Audio:** `audio.shoot`/`hit`/`pickup` WAV cues play only when `IsAudioDeviceReady()`;
  sounds stop on `BACKGROUND`/`SUSPEND`, and the game pauses until `RESUME`/`FOREGROUND`.
- **Sprites:** textures load from `assets/` (project-relative); missing/failed textures
  fall back to palette-colored rectangles.

## `playos check`: `recipe.valid`

`playos check` always emits 9 fixed check IDs; `recipe.valid` is appended after
`sdk.api_compatibility` (severity `error`). A project without `data/recipe.json` reports
`skip`; with the file present it is read (≤ 64 KiB), parsed strictly (duplicate keys
rejected), and validated with `{code, field, message}` evidence errors. Symlinked recipe
paths fail. `playos explain recipe.valid --json` returns the catalogue entry.

## `playos asset generate`

```sh
playos asset generate <kind> --seed N --out PATH [--json]
```

Stdlib only; `--seed` is required (integer `0..4294967295`), `--out` is required (parent
directories created; regular file replaced atomically; directory/symlink targets fail with
`asset_write_failed` exit 1). Exactly one file is written; no network, no input mutation.
Unknown kind exits 2 with `unknown_asset_kind`. `--json` returns
`playos-asset-generate-v1`:

```json
{"schema":"playos-asset-generate-v1","ok":true,"command":"asset generate",
 "kind":"sprite","seed":7,"path":"/abs/player.png","bytes":16516,
 "sha256":"…","format":"png","details":{"width":64,"height":64}}
```

| Kind | Output | Format | Caps |
|---|---|---|---|
| `palette` | JSON `playos-palette-v1` with `colors.{bg,fg,accent,danger}` | JSON (indent 2, sorted keys) | ~160 B |
| `icon` | square RGBA PNG | 128×128 PNG (valid icon rules) | ~66 KB |
| `sprite` | single-frame RGBA PNG | 64×64 PNG | ~17 KB |
| `sfx` | 16-bit PCM mono WAV | 44100 Hz, 250 ms | ~22 KB |
| `music` | 16-bit PCM mono WAV loop | 22050 Hz, 2000 ms | ~88 KB |
| `level` | complete `game-recipe-v1` JSON | JSON (indent 2, sorted keys) | ~2 KB |

- **PRNG (documented, cross-version deterministic):** 32-bit LCG
  `state = (1664525*state + 1013904223) & 0xFFFFFFFF`, initial
  `state0 = (seed ^ 0x9E3779B9) & 0xFFFFFFFF`; each kind starts a fresh LCG and consumes
  it in fixed order (no Python `random`, set/dict order or hash seeds).
- **PNG determinism:** IHDR/IDAT/IEND with **stored (uncompressed) deflate blocks** and
  `zlib.crc32`/`zlib.adler32`, so bytes are identical across zlib versions/platforms.
- **WAV determinism:** RIFF/WAVE `fmt ` (PCM, mono, 16-bit) + `data`; integer waveform/
  envelope (no floating-point `math.sin`). Same kind + seed ⇒ byte-identical output
  (golden SHA-256 tests).
- **`level`:** emits a complete recipe (`id: "generated-<seed>"`, title, genre, palette,
  player, entities, levels, rules, audio) referencing the canonical `raylib-recipe` asset
  set (`assets/player.png`, `assets/enemy.png`, `assets/collectible.png`,
  `assets/hazard.png`, `assets/brick.png`, `assets/ball.png`, `assets/sfx.wav`). Written
  into a `raylib-recipe` project's `data/recipe.json` it passes `recipe.valid`; editing
  or copying into another project requires the referenced assets.
- Generator output passes `playos asset check` (PNG/JPEG headers, WAV header).
  `asset generate` adds no new `asset.*` finding IDs.

## Agent surface (S137 extension)

- `playos context --json`: 9 templates (each with `recipes`), 16 docs (adds
  `docs/recipes.md`), 131 catalogue entries (114 error + 9 check + 8 asset-finding), 10
  limits; still deterministic and ≤ 96 KiB.
- `playos explain <code>` covers the new codes `unknown_recipe`, `recipe_invalid`,
  `unknown_asset_kind`, `asset_write_failed` and the `recipe.valid` check.
- `playos mcp`: **18** tools; adds `sdk_asset_generate{kind,seed,out}` (in-process, same
  JSON payload) and `sdk_project_new` accepts optional `recipe`; `sdk_templates_list`
  returns template `recipes` metadata.
- Project `AGENTS.md` written by `playos new` includes the recipe id/path and a generator
  hint for recipe projects.

## Staging and device/session

`data/` (including `data/recipe.json`) is staged into the game directory by `playos
session` and by the emulator/device deploy payload staging (`run.stage_payload`), with
regular-files-only sorted bounded copies (symlinks skipped). `desktop` runs from the
project directory and `pkg package` includes `data/` as a normal project file.

## Limits and parked scope

- No scripting/eval, no cloud calls in recipes, no per-kind generator flags in v1 (all
  kinds take `--seed`/`--out` only), single-frame `sprite` (multi-frame sheets need a
  new schema/generator sprint), no `cloud` recipe fields, no SDL3 recipe runtime.
- On-device (Ally) runs are optional/parked; host headless-Weston `playos session
  --launch --screenshot` is the acceptance evidence bar.
- See [`assets.md`](assets.md), [`agent-api.md`](agent-api.md), [`sdk.md`](sdk.md),
  [`session.md`](session.md) and [`../README.md`](../README.md).
