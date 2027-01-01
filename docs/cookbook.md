# PlayOS SDK cookbook

Task-oriented recipes for a PlayOS game built with the SDK. Every snippet uses only the
public `libplayos` API from [`api-reference.md`](api-reference.md); normative behavior,
limits and error semantics are in
[`playos-spec/src/platform-api.md`](https://github.com/PlayOS-Foundation/playos-spec/blob/main/src/platform-api.md),
[`game-window-contract.md`](https://github.com/PlayOS-Foundation/playos-spec/blob/main/src/game-window-contract.md)
and [`performance-metrics.md`](https://github.com/PlayOS-Foundation/playos-spec/blob/main/src/performance-metrics.md).

The richer [`templates/raylib-2d-starter`](../templates/raylib-2d-starter/) puts these
patterns together in one copyable project. See [`quickstart.md`](quickstart.md) for the
first-project path and [`sdk.md`](sdk.md) for build/profile commands.

## Project layout and profiles

```text
my-game/
  manifest.json           # id/name/version/executable/icon/api_version/...
  CMakeLists.txt          # or meson.build for SDL3/Meson projects
  src/main.c
  assets/icon.png         # square PNG, referenced by manifest.icon
  assets/...              # audio, textures, shaders, locales
  README.md
```

One source builds for four profiles:

| Profile | Command | Notes |
|---|---|---|
| device | `playos build . --profile device` | musl cross toolchain; shippable `bin/game`; real evdev/lifecycle/storage. |
| desktop | `playos build . --profile desktop` and `playos run . --profile desktop` | host glibc + SDK desktop shim; needs `DISPLAY`/`WAYLAND_DISPLAY`; lifecycle/storage/input behavior is stubbed. |
| emulator | `playos build . --profile emulator` (device build) | boot via `playos run . --profile emulator` with a refdistro emulator image; same musl artifact. |
| session | `playos build . --profile session` and `playos session . --launch` | S135 host glibc + real PlayOS compositor/shell/overlay in a nested Wayland window (`sdk/session/` payload; requires `/opt/playos-deps` and `WAYLAND_DISPLAY`; see [`session.md`](session.md)). |

`manifest.json` must declare a valid `id`, `name`, `version`, `executable` (`bin/game`),
`api_version` (`<= PLAYOS_API_VERSION`), `architecture` (`x86_64`), `graphics`, `icon`
and controller/network flags. Validate with `playos validate . --json`.

## Lifecycle and clean quit

Poll lifecycle events every frame. Background/suspend must stop rendering and pause
audio; save on suspend/terminate. A real PlayOS game treats `TERMINATE` as the ordered
shutdown path; `B` is not reserved and can quit a testing sample.

```c
#include <playos/playos.h>

static int running = 1;
static int backgrounded = 0;

static void handle_lifecycle(void) {
    PlayOSLifecycleEvent ev;
    while (playos_lifecycle_poll(&ev) == 1) {
        switch (ev) {
        case PLAYOS_LIFECYCLE_FOREGROUND:
        case PLAYOS_LIFECYCLE_RESUME:
            backgrounded = 0;
            break;
        case PLAYOS_LIFECYCLE_BACKGROUND:
        case PLAYOS_LIFECYCLE_SUSPEND:
            backgrounded = 1;
            break;
        case PLAYOS_LIFECYCLE_TERMINATE:
            running = 0;
            break;
        }
    }
}

/* In the main loop: */
handle_lifecycle();
if (backgrounded) {
    /* WaitTime(0.05f) / playos_lifecycle_wait gives near-zero CPU while hidden. */
}
```

On desktop the PlayOS Wayland backend may not feed `WindowShouldClose`; still handle
`TERMINATE`/signals cleanly. Release GPU/audio resources and save before exit.

## Controller input (safe with no controller)

```c
#include <raylib.h>
#include <playos/playos.h>

PlayOSControllerState pad;
if (playos_input_controller_connected() &&
    playos_input_get_controller_state(&pad) == 0) {
    float dx = pad.axes[PLAYOS_AXIS_LEFT_X];
    float dy = pad.axes[PLAYOS_AXIS_LEFT_Y];
    if (playos_input_button_down(&pad, PLAYOS_BUTTON_DPAD_LEFT))  dx = -1.0f;
    if (playos_input_button_down(&pad, PLAYOS_BUTTON_DPAD_RIGHT)) dx =  1.0f;
    if (playos_input_button_down(&pad, PLAYOS_BUTTON_DPAD_UP))    dy = -1.0f;
    if (playos_input_button_down(&pad, PLAYOS_BUTTON_DPAD_DOWN))  dy =  1.0f;
    if (playos_input_button_down(&pad, PLAYOS_BUTTON_SOUTH)) {
        /* A: select/confirm */
    }
    float zoom = pad.axes[PLAYOS_AXIS_RIGHT_TRIGGER];
    (void)dx; (void)dy; (void)zoom;
}
```

Always guard controller calls; a game must remain playable or show a clear hint when no
controller is attached. `SYSTEM`, `QUICK_MENU` and `POWER` are reserved and stripped
from game input — do not try to read raw evdev devices or `/dev/input`.

## Controller identity, hotplug and haptics (S124)

```c
#include <playos/playos.h>

PlayOSControllerInfo info;
if (playos_input_get_controller_info(&info) == 0 && info.connected) {
    /* <=1 Hz poll: re-query when the hotplug generation changes. */
    static uint32_t seen_generation;
    if (info.generation != seen_generation) {
        seen_generation = info.generation;
        PLAYOS_LOG_I("pad", "controller %s (%s) caps=0x%x",
                     info.name, info.id, (unsigned)info.capabilities);
    }
    if ((info.capabilities & PLAYOS_CONTROLLER_CAP_HAPTICS) &&
        playos_input_haptics_supported()) {
        /* bounded 250 ms pulse: high motor strong, low motor gentle */
        int rc = playos_input_set_rumble(0.4f, 0.8f, 250);
        if (rc != 0)
            PLAYOS_LOG_W("pad", "rumble unavailable: %d", rc);
    }
}
/* On BACKGROUND/SUSPEND/TERMINATE libplayos stops rumble automatically;
 * call playos_input_stop_rumble() as explicit defense when you pause/quit. */
(void)playos_input_stop_rumble();
```

`playos_input_set_rumble()` returns `0`, `-EINVAL` (non-finite intensity), `-ENOTSUP`
(stub/desktop or controller without `FF_RUMBLE`), `-ENODEV` (no controller) or `-EIO`.
`playos_input_stop_rumble()` and `playos_input_haptics_supported()` never block; stub
builds deterministically report unsupported/disconnected. Raylib's
`SetGamepadVibration()` is a no-op on the PlayOS backend and the SDL virtual gamepad
bridge has no rumble callback — call `playos_input_set_rumble()`/`playos_input_stop_rumble()`
directly alongside either framework (see `docs/sdl3-porting.md`).

## Touch and on-screen keyboard

```c
#include <playos/playos.h>

PlayOSTouchPoint pts[PLAYOS_TOUCH_POINT_MAX];
if (playos_input_touch_supported()) {
    int n = playos_input_get_touch_state(pts, PLAYOS_TOUCH_POINT_MAX);
    for (int i = 0; i < n; i++) {
        /* pts[i].x/y are normalised 0..1; raw_x/raw_y are panel coordinates. */
    }
}

if (playos_input_text_supported()) {
    PlayOSTextRequest req = { "Player name", 16, 0 };
    if (playos_input_request_text(&req) == 0) {
        PlayOSTextEvent ev;
        while (playos_input_poll_text(&ev) == 1) {
            if (ev.type == PLAYOS_TEXT_EVENT_COMMITTED) {
                /* use ev.text */
            }
        }
    }
}
```

Only one text request may be active at a time; call `playos_input_cancel_text()` if the
field loses focus. The OSK runs in the trusted overlay and requires the PlayOS Wayland
backend; desktop builds report unsupported.

## Saves, cache and atomic writes

Use `playos_storage_get_saves_path()` for progress and
`playos_storage_get_cache_path()` for regenerable data. Paths are per-profile and
process-lifetime strings. Prefer atomic writes for state files; never write `/data/config`
or another profile's directories.

```c
#include <playos/playos.h>
#include <stdio.h>

static void save_score(int best) {
    const char *saves = playos_storage_get_saves_path();
    if (!saves) return;
    char path[600];
    char text[32];
    int n = snprintf(text, sizeof(text), "%d\n", best);
    snprintf(path, sizeof(path), "%s/best.txt", saves);
    if (playos_storage_atomic_write(path, text, (size_t)n) != 0)
        PLAYOS_LOG_W("save", "could not write %s", path);
}
```

Load with normal file APIs, handle missing/corrupt files by falling back to defaults,
save on suspend/terminate and keep files small. Cache may be cleared at any time.

## Audio with graceful fallback

Games play audio through their framework (raylib audio/miniaudio, SDL3 audio, or ALSA);
`playos_audio_get_info()`/`set_master_volume()` only manage system state. Check
`IsAudioDeviceReady()` and skip playback when no device exists (CI/QEMU/headless):

```c
#include <raylib.h>

InitAudioDevice();
int audio_ok = IsAudioDeviceReady();
Sound beep = { 0 };
if (audio_ok) {
    beep = LoadSound("assets/beep.wav");       /* keep assets in the game dir */
    if (IsSoundValid(beep)) SetSoundVolume(beep, 0.35f);
    else audio_ok = 0;
}
/* On A press: if (audio_ok && IsSoundValid(beep)) PlaySound(beep); */
/* On BACKGROUND/SUSPEND: PauseSound(beep); FOREGROUND/RESUME: ResumeSound(beep); */
/* On exit: StopSound/UnloadSound/CloseAudioDevice when initialized. */
```

Do not fail to render when audio is unavailable; log a single warning and continue.
See [`templates/raylib-2d-starter`](../templates/raylib-2d-starter/) for a complete
lifecycle-safe audio example.

## Assets, icons and fractional layout

Validate content with `playos asset check . --json` before packaging: it checks the
manifest icon (square PNG 32..1024 px), PNG/JPEG/audio/shader headers and
`assets/locales/<locale>.json` files (`en.json` baseline, flat string JSON). See
[`assets.md`](assets.md) for finding IDs, caps and the locale convention.

- Put the square icon at `assets/icon.png` and reference it as `manifest.icon`; package
  validation and the Store expect it. Keep assets relative to the game directory.
- Load textures with raylib and check validity; fall back to a procedural tile if the
  asset is missing. Unload textures before exit.
- Use fractions of the current screen size (`GetScreenWidth()`/`GetScreenHeight()`) for
  positions and sizes, not fixed 1920×1080 pixels. PlayOS panels can be 720p/1080p or a
  resized desktop window.
- Images/audio are packaged by `playos pkg package`; use `.pkgignore` to exclude local
  scratch files, never commit generated `.gpk` files.

```c
Texture2D icon = LoadTexture("assets/icon.png");
int has_icon = (icon.id != 0 && IsTextureValid(icon));
float u = (float)GetScreenHeight() / 720.0f;
float pad = 32.0f * u;
DrawRectangleRounded((Rectangle){ pad, pad, (float)GetScreenWidth() - pad * 2, 96 * u },
                     0.15f, 6, (Color){ 22, 48, 86, 255 });
if (has_icon) {
    Rectangle src = { 0, 0, (float)icon.width, (float)icon.height };
    Rectangle dst = { (float)GetScreenWidth() - pad - 64 * u, pad, 64 * u, 64 * u };
    DrawTexturePro(icon, src, dst, (Vector2){ 0, 0 }, 0.0f, WHITE);
}
```

### Shaders

- **Raylib ES3 (default):** prefer native `#version 300 es`; `#version 330` sources are
  translated on the PlayOS backend (S54). Desktop GL 4.3 variant uses native GLSL 330+.
- **Vulkan:** compile GLSL to SPIR-V on the **host** with `PlayOSShaders.cmake` and
  `glslangValidator` (see [`graphics.md`](graphics.md) § SDK access and host prerequisites).
  No shader compiler is shipped in the target image.
- **Raw GL/Wayland:** follow [`game-window-contract.md`](https://github.com/PlayOS-Foundation/playos-spec/blob/main/src/game-window-contract.md)
  and [`graphics.md`](graphics.md); use the `gl-wsi` template.

## Display, device capabilities and power

```c
#include <playos/playos.h>

PlayOSDisplayInfo disp;
int have_display = playos_display_get_info(&disp) == 0 && disp.refresh_rate >= 30.0f;
/* display_get_info is uncached (sysfs/EDID): poll it with the quality tick, <=1 Hz */

PlayOSGameQuality quality = PLAYOS_QUALITY_BALANCED;
if (playos_power_get_quality_recommendation(&quality) != 0)
    quality = PLAYOS_QUALITY_BALANCED;
/* LOW = <=30 fps, BALANCED = <=60 fps, HIGH = native refresh; see benchmarking.md */

if (playos_device_has_capability("display.brightness"))
    playos_display_set_brightness(80);
```

Poll the quality recommendation + display info at ≤1 Hz and cache both in game state
(`playos_power_get_info()` is cached 1 s inside libplayos). `playos_power_get_quality_recommendation()`
returns `LOW`/`BALANCED`/`HIGH` from the active profile, thermal state and battery level
and is advisory — it never changes profile or display policy. `playos_power_request_profile()`
is advisory and may be denied by thermal policy; respect the denial rather than retrying in
a tight loop. Use `playos_device_has_capability()` for optional hardware features and
`hdr_supported`/`playos_display_set_vsync()` only as documented.

## Logging and crash markers

```c
#include <playos/playos.h>

PLAYOS_LOG_I("boot", "my-game starting (api %u)", (unsigned)playos_system_api_version());
PLAYOS_LOG_W("save", "fallback to defaults");
PLAYOS_LOG_E("io", "failed to open asset");
playos_log_crash_marker("fatal-state");   /* only on unrecoverable failure */
```

Use the logging macros rather than `fprintf(stdout)`; logs are structured stderr lines
and rotate into `/data/log/game-<id>-stderr.log` on device. Never log tokens, passwords,
email addresses or other PII.

## Performance telemetry (`playos_perf.h`)

The header is optional and no-op unless `PLAYOS_METRICS=1`. Define
`PLAYOS_PERF_IMPLEMENTATION` in one translation unit and call `playos_perf_frame(frame_ms)`
once per rendered frame:

```c
#ifdef PLAYOS_HAVE_PERF
#define PLAYOS_PERF_IMPLEMENTATION
#include <playos_perf.h>
#endif

#ifdef PLAYOS_HAVE_PERF
playos_perf_frame(frame_ms);
#endif
```

`raylib-2d-starter` and `sdk-reference` show guarded CMake wiring (`-I$PLAYOS_SDK/include`,
`PLAYOS_HAVE_PERF=1`, `_POSIX_C_SOURCE=199309L`). Dev tooling (`playos-dev profile`/`bench`)
and [`benchmarking.md`](benchmarking.md) explain reading PERF/bench data. Goals: stable
frame pacing, near-zero CPU while backgrounded, no disk/network work in render loops.

## Cloud leaderboards and achievements

Declare `leaderboards`/`achievements` in `manifest.json` (safe slug ids), then call the
local-first API. Calls write under the game's saves directory before network and work
offline/unlinked; games never see credentials or endpoints.

```c
#include <playos/playos.h>

if (playos_cloud_supported()) {
    char *json = NULL;
    size_t len = 0;
    (void)playos_leaderboard_submit("high", 1234.0, &json, &len);
    free(json);
    playos_achievement_progress("score-100", 1234.0);
    playos_achievement_unlock("first-run");
}
```

```c
/* Versioned cloud saves (S127): slot payloads up to PLAYOS_CLOUD_SAVE_MAX_BYTES. */
static const char kSave[] = "checkpoint-data";
char *json = NULL;
size_t len = 0;
int rc = playos_cloud_save_upload("autosave", kSave, sizeof(kSave) - 1, &json, &len);
if (rc == -EEXIST && json) {
    /* Conflict: local payload is preserved; download to fetch server copy, merge, retry. */
}
free(json);
json = NULL;
if (playos_cloud_save_download("autosave", &json, &len) == 0) {
    /* JSON carries metadata + payload_base64 (+ previous_local_base64 on conflict). */
}
free(json);
json = NULL;
(void)playos_cloud_save_list("auto", &json, &len);   /* local flags: pending/conflict */
free(json);
(void)playos_cloud_save_sync(NULL, NULL);            /* flush queued uploads/deletes */
(void)playos_cloud_save_delete("autosave");          /* 409 -> -EEXIST */
```

Save slots are local-first under `<saves>/.playos/cloud/saves/`; upload/list/delete/sync
return 0 with `"offline":true`/`"pending":true` when offline or unlinked, and `PUT`
never overwrites a stale `base_version` (409 conflict). Call saves at save/load points,
not in the render loop; `PLAYOS_CLOUD_SAVE_MAX_BYTES` is 4 MiB per slot and 32 slots.

See [`cloud-services.md`](cloud-services.md) for the manifest schema, local queue,
return codes and trusted-shell APIs. Keep calls out of startup/render hot paths; use
bounded explicit calls and continue on offline/`-ENOTSUP` results.

## Packaging, publishing and CI

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
P="$PLAYOS_SDK/bin/playos"

"$P" validate my-game --json
"$P" test my-game
"$P" pkg package my-game my-game.gpk --json
"$P" pkg verify my-game.gpk
"$P" publish --store https://store.playos.dev --token "$TOKEN" my-game.gpk --json
```

- `playos pkg package` requires `manifest.executable` (e.g. `bin/game`) and `manifest.icon`
  to exist in the project; see [`packaging.md`](packaging.md) for `.pkgignore`, signing
  keys, deterministic output and error codes.
- Hosted publishing needs a publisher/admin Keycloak access token; never commit tokens,
  `.gpk` files or secret keys.
- CI examples (Linux runner, SDK bundle download, validate/test/package/verify, optional
  manual device/emulator jobs) are in [`ci.md`](ci.md).

## Profile differences and testing checklist

- **Desktop:** display required; lifecycle/storage/input shimmed; use for quick visual
  iteration and compile checks; not proof of device ABI.
- **Device:** musl binary (`file` must show `ld-musl-x86_64.so.1`); real lifecycle, evdev
  controller/touch/OSK, per-profile saves, audio device; deploy to a **dev** image with
  `playos deploy`/`playos run --profile device` or install via the Store.
- **Emulator:** uses the device musl build in QEMU; requires a refdistro/emulator image;
  audio hardware may be absent (`IsAudioDeviceReady()` false) and should still render.
- Before shipping: validate manifest, test device/desktop builds, exercise
  foreground/background/suspend/terminate, verify saves persist across restart, check
  audio fallback, package/verify `.gpk`, and run on an Ally if acceptance requires it.

## Game recipes and procedural content (Sprint 138)

A recipe project is described by a bounded `data/recipe.json` (`game-recipe-v1`) and run by
the `raylib-recipe` template; three packs ship (`arcade-dodge`, `star-shooter`,
`brick-breaker`). Use `playos asset generate <kind> --seed N --out PATH` to create
deterministic procedural assets and `playos check` (`recipe.valid`) to validate the recipe.

```sh
"$PLAYOS_SDK/bin/playos" new raylib-recipe my-game --recipe brick-breaker
"$PLAYOS_SDK/bin/playos" check my-game --json            # recipe.valid
"$PLAYOS_SDK/bin/playos" asset check my-game --json
"$PLAYOS_SDK/bin/playos" asset generate level --seed 3 --out my-game/data/recipe.json
"$PLAYOS_SDK/bin/playos" asset generate icon --seed 3 --out my-game/assets/icon.png
"$PLAYOS_SDK/bin/playos" build my-game --profile session
"$PLAYOS_SDK/bin/playos" session my-game --no-build --launch --screenshot preview.png
```

Generator kinds: `palette`, `icon`, `sprite`, `sfx`, `music`, `level`; same kind + seed
produces identical bytes. Recipe entities use the fixed behavior matrix
(`static`/`patrol`/`drift`/`chase`/`shoot`/`bounce`); the runtime handles lives, scoring,
objectives (`survive`/`score`/`clear`), audio cues and best-score saves. See
[`recipes.md`](recipes.md) for the schema, bounds and runtime rules.
