# Raylib Recipe template (game-recipe-v1)

A small, data-driven PlayOS game runtime built with the SDK raylib 6.0 framework and
`libplayos`. The game is described by a bounded declarative `data/recipe.json`
(`game-recipe-v1`, no scripting); the template ships three bundled recipe packs —
`arcade-dodge`, `star-shooter` and `brick-breaker` — plus the shared assets they use.

One source builds for device, desktop, emulator and session. The runtime implements
the public platform contract:

- **Lifecycle** — foreground/background/suspend/resume/terminate with pause and
  graceful shutdown (`playos_lifecycle_poll`) plus TERMINATE/SIGTERM handling.
- **Input** — controller state with left stick/D-pad movement and SOUTH/A fire for
  `fire: bullet` recipes via `playos_input_get_controller_state`.
- **Storage** — best score saved per profile with `playos_storage_get_saves_path` and
  `playos_storage_atomic_write` (`recipe-best.txt`).
- **Audio** — optional `audio.shoot`/`hit`/`pickup` WAV cues through raylib audio,
  pausing on background/suspend and falling back silently when no audio device exists.
- **Assets/layout** — sprites from `assets/` with rectangle fallbacks; virtual
  1280×720 canvas scaled/letterboxed to the window; palette colors from the recipe.
- **Recipe data** — virtual `playos asset check`/`playos check` validate `assets/` and
  `recipe.valid`; invalid/missing `data/recipe.json` logs a clear error and exits
  non-zero.

One of the nine canonical templates (`gl-wsi`, `raylib-game`, `raylib-2d-starter`,
`raylib-recipe`, `cpp-game`, `sdl3-game`, `vulkan-wsi`, `rust-game`, `zig-game`); see
[docs/recipes.md](../../docs/recipes.md), [docs/graphics.md](../../docs/graphics.md),
[docs/cookbook.md](../../docs/cookbook.md) and [docs/sdk.md](../../docs/sdk.md).

## Build

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk

# CLI (recommended):
"$PLAYOS_SDK/bin/playos" new raylib-recipe my-game
"$PLAYOS_SDK/bin/playos" new raylib-recipe my-game --recipe star-shooter
"$PLAYOS_SDK/bin/playos" validate my-game
"$PLAYOS_SDK/bin/playos" check my-game
"$PLAYOS_SDK/bin/playos" asset check my-game
"$PLAYOS_SDK/bin/playos" build my-game --profile session
"$PLAYOS_SDK/bin/playos" session my-game --launch --screenshot preview.png

# Underlying scripts (same source, four profiles):
"$PLAYOS_SDK/scripts/build-device.sh"  .
"$PLAYOS_SDK/scripts/build-desktop.sh" .
"$PLAYOS_SDK/scripts/build-session.sh" .
"$PLAYOS_SDK/scripts/build-emulator.sh" .
```

## Recipes and generators

`data/recipe.json` describes the palette, player, entities (kind × behavior),
spawn levels, rules objective and optional audio cues. The runtime interprets the
fixed behavior set (`static`, `patrol`, `drift`, `chase`, `shoot`, `bounce`) for the
fixed kinds (`enemy`, `hazard`, `collectible`, `brick`, `ball`).

```sh
"$PLAYOS_SDK/bin/playos" templates list --json          # recipes metadata per template
"$PLAYOS_SDK/bin/playos" asset generate palette --seed 7 --out assets/palette.json
"$PLAYOS_SDK/bin/playos" asset generate sprite  --seed 7 --out assets/player.png
"$PLAYOS_SDK/bin/playos" asset generate sfx     --seed 7 --out assets/sfx.wav
"$PLAYOS_SDK/bin/playos" asset generate level   --seed 7 --out data/recipe.json
```

Generated output is deterministic for a given kind + seed (stdlib only; stored-deflate
PNG, 16-bit PCM WAV) and passes `playos asset check`; a generated `level` recipe passes
`playos check` (`recipe.valid`) inside this template's project assets. Full schema,
runtime rules, bounds and the PRNG are documented in
[docs/recipes.md](../../docs/recipes.md).

## Controls

Left stick or D-pad moves the player (recipes with `movement: horizontal` move on X);
SOUTH/A fires when the recipe enables `fire: bullet`; B/TERMINATE exits cleanly.
