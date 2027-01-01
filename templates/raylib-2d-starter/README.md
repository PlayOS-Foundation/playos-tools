# Raylib 2D starter template

A richer, copyable PlayOS 2D game skeleton built with the SDK raylib 6.0 framework and
`libplayos`. One source builds for device, desktop and emulator. It demonstrates the
public platform contract end to end:

- **Lifecycle** — foreground/background/suspend/resume/terminate with save-on-suspend and
  clean shutdown (`playos_lifecycle_poll`).
- **Input** — controller state with left stick/D-pad movement, right-trigger zoom, A/B/X
  buttons and safe behaviour with no controller connected.
- **Storage** — per-profile paths from `playos_storage_get_saves_path` / `playos_storage_get_cache_path`
  and `playos_storage_atomic_write` (`starter-state.txt`, `last-layout.txt`).
- **Audio** — `assets/beep.wav` through raylib audio, pausing on background/suspend and
  falling back silently when no audio device is available.
- **Assets/layout** — `assets/icon.png` texture with a procedural fallback and fractional
  layout that scales with the window/panel size. `assets/locales/en.json` demonstrates the
  flat locale-file convention (`assets/locales/<locale>.json`).
- **Telemetry** — optional `playos_perf.h` integration guarded by `PLAYOS_HAVE_PERF`.

One of the nine canonical templates (`gl-wsi`, `raylib-game`, `raylib-2d-starter`, `raylib-recipe`, `cpp-game`, `sdl3-game`, `vulkan-wsi`, `rust-game`, `zig-game`); see [docs/graphics.md](../../docs/graphics.md),
[docs/cookbook.md](../../docs/cookbook.md) and [docs/sdk.md](../../docs/sdk.md).

## Build

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk

# CLI (recommended):
"$PLAYOS_SDK/bin/playos" new raylib-2d-starter my-game
"$PLAYOS_SDK/bin/playos" validate my-game
"$PLAYOS_SDK/bin/playos" asset check my-game
"$PLAYOS_SDK/bin/playos" build my-game --profile device
"$PLAYOS_SDK/bin/playos" build my-game --profile desktop
"$PLAYOS_SDK/bin/playos" run my-game --profile desktop

# Or underlying scripts:
"$PLAYOS_SDK/scripts/build-device.sh"  . build-device
"$PLAYOS_SDK/scripts/build-device.sh"  . build-gl43 -DPLAYOS_RAYLIB_VARIANT=gl43
"$PLAYOS_SDK/scripts/build-desktop.sh" . build-desktop
"$PLAYOS_SDK/scripts/build-emulator.sh" . build-emulator
```

Device builds use `raylib-playos` (ES3 default) or `raylib-playos-gl43`; desktop uses the
SDK host raylib framework via `RAYLIB_DIR`. The desktop window needs a display; CI builds
are build-only.

## Controls

| Input | Action |
|---|---|
| Left stick / D-pad | Move the cyan marker |
| Right trigger | Zoom the marker |
| A (SOUTH) | Score when near the gold target (plays beep) |
| X (WEST) | Toggle audio |
| B (EAST) / TERMINATE / SIGTERM | Save and exit cleanly |

## Assets and packaging

Keep `assets/icon.png` (square PNG), `assets/beep.wav` and `assets/locales/en.json` in
the project, run `"$PLAYOS_SDK/bin/playos" asset check .` (see
[docs/assets.md](../../docs/assets.md)), then package and verify with:

```sh
"$PLAYOS_SDK/bin/playos" pkg package . my-game.gpk
"$PLAYOS_SDK/bin/playos" pkg verify my-game.gpk
```

See [docs/packaging.md](../../docs/packaging.md) for hosted publishing and
[docs/ci.md](../../docs/ci.md) for CI workflows.
