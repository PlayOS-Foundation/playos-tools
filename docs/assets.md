# Assets, audio, shaders and localization (Sprint 130)

`playos asset check` validates the content a game ships with — manifest assets, icons,
images, audio, shaders and locale files — without external tools and without modifying your
project. It is the authoring/CI validation layer for the SDK: generated or hand-authored
assets must pass it before packaging or running the acceptance checks.

## Command

```sh
"$PLAYOS_SDK/bin/playos" asset check [dir] [--json] [--report FILE]
```

| Option | Meaning |
|---|---|
| `dir` | project directory (default: cwd) |
| `--json` | print one `playos-asset-check-v1` JSON object on stdout (success and failure) |
| `--report FILE` | write the same deterministic JSON report atomically (`-` writes the JSON report to stdout) |

Exit codes: `0` no error-severity findings; `1` error findings or an unreadable/missing
project or manifest; `2` usage/invalid arguments. The check is read-only (no project files
are modified) and uses Python stdlib only (no Pillow/ffmpeg/glslang invocation, no
network).

## Report schema (`playos-asset-check-v1`)

Deterministic: findings are sorted by `(path, id, message)`, paths are project-relative
POSIX paths, and there are no timestamps or absolute paths. Running the check twice on the
same project bytes produces identical output.

```json
{
  "schema": "playos-asset-check-v1",
  "ok": true,
  "command": "asset check",
  "project": {"id": "com.example.game", "name": "My Game", "version": "1.0.0"},
  "findings": [],
  "summary": {"errors": 0, "warnings": 0, "files_scanned": 12},
  "warnings": [],
  "parked": []
}
```

Each finding is `{"id", "severity": "error"|"warning", "path", "message", "detail"?, "hint"?}`.
`ok` is `false` iff any finding has severity `error`; `warnings` mirrors warning messages;
`summary.files_scanned` counts scanned regular files (plus manifest icon/locale files).

### Finding IDs

| ID | Severity | Meaning |
|---|---|---|
| `asset.manifest` | error | `manifest.json` missing, unreadable, not a JSON object or invalid JSON |
| `asset.path` | error | unsafe/absolute/`..` path, or a symlink under a scanned directory or in the manifest icon path |
| `asset.icon` | error | manifest icon undeclared, missing, not PNG, non-square, side outside `32..1024` px or larger than 4 MiB |
| `asset.image` | error / warning | invalid/truncated PNG/JPEG header or dimensions outside `1..8192` px; warning for a large file |
| `asset.audio` | error / warning | empty file or corrupt header for `.wav/.ogg/.mp3/.flac`; warning for an unsupported audio extension |
| `asset.shader` | error / warning | empty/non-UTF-8/binary/NUL shader source, oversized source, or invalid `.spv` (needs size ≥ 20, multiple of 4, magic `03 02 23 07`); warning for an unknown file under `shaders/` |
| `asset.locale` | error / warning | invalid locale filename, UTF-8/BOM/JSON error, duplicate key, non-flat/non-string value, key/value limits, >5000 keys, missing `en.json`; warning for missing/extra keys versus `en.json`, empty locale, empty string value |
| `asset.size` | error / warning | over `MAX_FILES` scanned files (error); file over 8 MiB or skipped deep parse over 16 MiB (warning) |

Finding IDs, severities and caps are a stable contract consumed by `playos context`/`playos
explain`/`playos mcp` (S137), generated content (S138) and acceptance reports (S139). A new
ID requires a spec update.

## Caps and scan scope

| Limit | Value |
|---|---|
| Scan roots | `assets/`, `resources/`, `shaders/`, `data/` plus the manifest icon path |
| Files scanned | `MAX_FILES = 2000` |
| File size | warn > 8 MiB; skip deep parse > 16 MiB |
| Header scans | PNG/JPEG/audio/shader headers capped (64 KiB header reads) |
| Image dimensions | `1..8192` px |
| Icon | PNG, square, `32..1024` px, ≤ 4 MiB |
| Shader source | ≤ 1 MiB (text UTF-8) |
| Locale file | ≤ 1 MiB, ≤ 5000 keys, key ≤ 128 chars, value ≤ 4096 chars |
| Audio | `.wav`, `.ogg`, `.mp3`, `.flac` headers only (no decoding) |

Skipped: `.git`, dotfiles/dot directories, `build*`, `dist`, `out`, `target`, `zig-out`,
`node_modules`, `cmake-build`, `__pycache__`. Symlinks are never followed and are reported
as `asset.path` errors under scanned directories. File contents are never decoded as
pixels or audio samples.

## Validation rules

- **Manifest icon:** required, project-relative PNG, square, `32..1024` px, ≤ 4 MiB. All
  canonical template/sample icons (64–256 px square RGBA PNG) pass.
- **Images:** PNG header checks include signature, IHDR length/type, dimensions, valid
  bit-depth/color-type combination, compression/filter 0, interlace 0/1 and IHDR CRC;
  JPEG checks scan bounded markers to the SOF frame for dimensions.
- **Audio:** recognized formats match raylib's loader — `.wav` (RIFF/WAVE + `fmt ` chunk),
  `.ogg` (`OggS`), `.mp3` (`ID3` or MPEG frame sync), `.flac` (`fLaC`). Other audio-like
  extensions (`.mod`, `.xm`, `.opus`, `.aiff`, …) produce `asset.audio` warnings.
- **Shaders:** static checks only — text extensions (`.vert/.frag/.comp/.geom/.tesc/.tese/
  .vs/.fs/.glsl`) must be non-empty UTF-8 text; `.spv` must carry the SPIR-V magic and a
  valid size. SPIR-V compilation is done by the build (`PlayOSShaders.cmake` with
  `glslangValidator`, Vulkan target env `vulkan1.3`); `playos asset check` does not run a
  compiler.
- **Localization:** files live at `assets/locales/<locale>.json`. Each file is a flat JSON
  object mapping non-empty string keys to string values (no nesting, arrays, numbers or
  booleans); UTF-8 without BOM; duplicate keys are rejected; `<locale>` must match
  `^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$`. `en.json` is required whenever `assets/locales/`
  exists and is the key baseline: missing/extra keys in other locales are warnings with
  sorted key samples. Games load the locale files themselves; no runtime API is added by
  this convention.

## Parked scope

- **`playos asset optimize` / conversion** is not implemented in this sprint (no command
  is shipped). A future tool-gated optimize must be deterministic, require explicit
  tool detection, default to dry-run and never rewrite sources silently.
- **`glslangValidator` shader compile verification** is parked; the build already compiles
  Vulkan SPIR-V via `PlayOSShaders.cmake`. `playos asset check` validates shader sources
  and `.spv` binaries statically and never invokes host tools.
- Device/Ally runs are not part of asset validation (host-only authoring checks).

## Examples

```sh
# validate content (human summary)
"$PLAYOS_SDK/bin/playos" asset check my-game

# machine report + saved report file
"$PLAYOS_SDK/bin/playos" asset check my-game --json
"$PLAYOS_SDK/bin/playos" asset check my-game --report build/assets-report.json

# a valid locale pair
# assets/locales/en.json  {"title": "My Game", "start": "Press A"}
# assets/locales/de.json  {"title": "Mein Spiel", "start": "A druecken"}
```

See also: [`sdk.md`](sdk.md), [`graphics.md`](graphics.md), [`packaging.md`](packaging.md),
[`session.md`](session.md).


## Procedural generation (Sprint 138)

`playos asset generate <kind> --seed N --out PATH [--json]` produces deterministic
stdlib-only assets (JSON payload `playos-asset-generate-v1`) alongside `playos asset check`: `palette` (JSON), `icon` (128×128 PNG),
`sprite` (64×64 PNG), `sfx` (44.1 kHz 16-bit mono WAV), `music` (22.05 kHz 16-bit mono WAV
loop) and `level` (complete `game-recipe-v1` JSON). Same kind + seed is byte-identical
(documented LCG PRNG, stored-deflate PNG blocks); outputs pass `playos asset check`. See
[`recipes.md`](recipes.md) for the locked formats, bounds, JSON payload and limits.

`playos check` also validates `data/recipe.json` with the `recipe.valid` check ID when a
project carries a recipe (see [`recipes.md`](recipes.md)); generator commands add no new
`asset.*` finding IDs.
