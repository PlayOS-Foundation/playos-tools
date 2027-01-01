# PlayOS SDK API reference

This is the task-oriented SDK index for the public `libplayos` contract. The normative
definitions, ABI rules, error semantics and versioning policy live in
[`playos-spec/src/platform-api.md`](https://github.com/PlayOS-Foundation/playos-spec/blob/main/src/platform-api.md);
the headers are the authority for signatures. Include the umbrella header:

```c
#include <playos/playos.h>   /* includes all public playos/*.h headers */
```

`PLAYOS_API_VERSION` is the integer ABI gate (currently `1`; library `0.13.0` / minor 13,
also reported in `playos.pc`/SDK metadata). All public headers are C99 and C++11 consumable
with `extern "C"` guards. Use only this API for platform services: never read
`/run/playos`, DRM/KMS, compositor internals or raw evdev inputs. See also
[`cookbook.md`](cookbook.md) for task recipes and [`sdk.md`](sdk.md) for build/SDK commands.

## `playos.h` — umbrella and versioning

`playos.h` includes every public module header and defines `PLAYOS_API_VERSION` /
`PLAYOS_API_VERSION_MAJOR` / `PLAYOS_API_VERSION_MINOR`. Check
`playos_system_api_version()` before using newer symbols when a game must support older
images; an `api_version` in `manifest.json` greater than the running SDK's
`PLAYOS_API_VERSION` is rejected by the loader/store client.

## `playos_system.h` — identity and memory

| Symbol | Purpose |
|---|---|
| `playos_system_api_version` | Runtime `PLAYOS_API_VERSION` (uint32). |
| `playos_system_os_version` | PlayOS version string, valid for process lifetime. |
| `playos_system_device_model` | Human-readable device model (e.g. ROG Ally). |
| `playos_system_cpu_description` | CPU description. |
| `playos_system_gpu_description` | GPU description. |
| `playos_system_locale` | BCP 47 locale string (e.g. `en-US`). |
| `playos_system_total_memory_bytes` | Total installed RAM in bytes. |
| `playos_system_available_memory_bytes` | Currently available RAM in bytes. |

## `playos_lifecycle.h` — foreground/background/suspend/terminate

| Symbol | Purpose |
|---|---|
| `playos_lifecycle_poll` | Non-blocking poll for the next `PlayOSLifecycleEvent`. |
| `playos_lifecycle_wait` | Blocking wait for a lifecycle event with timeout (`-1` indefinite). |
| `playos_lifecycle_fd` | Underlying fd for `poll(2)`/`select(2)` integration. |

Events: `FOREGROUND`, `BACKGROUND`, `SUSPEND`, `RESUME`, `TERMINATE`. Save on
`SUSPEND`/`TERMINATE`, pause rendering/audio on `BACKGROUND`/`SUSPEND`, and return within
the contract deadlines (see `platform-api.md`).

## `playos_input.h` — controller, touch and OSK text

| Symbol | Purpose |
|---|---|
| `playos_input_controller_connected` | 1 when a primary controller is connected. |
| `playos_input_get_controller_state` | Fill `PlayOSControllerState` (buttons, axes, timestamp). |
| `playos_input_button_down` | Inline helper testing a button mask. |
| `playos_input_haptics_supported` | 1 when the primary controller exposes `EV_FF`/`FF_RUMBLE` and the writable haptic handle opens; 0 on stub/desktop. Poll at ≤1 Hz. |
| `playos_input_set_rumble` | Bounded rumble pulse: `low` = strong/low-frequency, `high` = weak/high-frequency (finite, clamped 0..1 → 0..65535); `duration_ms` 0 stops, otherwise clamps 1..`PLAYOS_RUMBLE_MAX_DURATION_MS` (5000). Returns 0, `-EINVAL`, `-ENOTSUP`, `-ENODEV` or `-EIO`. Replaces any active effect. |
| `playos_input_stop_rumble` | Stop/erase the active effect: 0 (stopped/idle), `-ENOTSUP`, `-ENODEV`, `-EIO`. Also called internally on `BACKGROUND`/`SUSPEND`/`TERMINATE`. |
| `playos_input_controller_generation` | Monotonic per-process hotplug generation (starts 0; increments on connect, disconnect, reconnect or identity change; stub 0). Compare with `!=`. |
| `playos_input_get_controller_info` | Fill `PlayOSControllerInfo` (`connected`, `id`, `name`, `capabilities`, `generation`) including disconnected state; returns 0, or -1 for NULL. |
| `playos_input_touch_supported` | 1 when a touch panel is present. |
| `playos_input_get_touch_state` | Fill up to `PLAYOS_TOUCH_POINT_MAX` normalised touch points. |
| `playos_input_text_supported` | 1 when the overlay OSK transport is available. |
| `playos_input_request_text` | Raise the OSK with `PlayOSTextRequest` (prompt/max/masked). |
| `playos_input_cancel_text` | Abort an in-flight text request. |
| `playos_input_text_active` | 1 while a text request is in flight. |
| `playos_input_poll_text` | Poll `PLAYOS_TEXT_EVENT_CHANGED/COMMITTED/CANCELLED`. |

Types and macros for S124: `PlayOSControllerInfo`, `PLAYOS_CONTROLLER_ID_MAX` (64),
`PLAYOS_CONTROLLER_NAME_MAX` (128), `PLAYOS_CONTROLLER_CAP_HAPTICS` (bit 0) and
`PLAYOS_RUMBLE_MAX_DURATION_MS` (5000). `id` is `bustype:vendor:product` lowercase hex
(`EVIOCGID`); `name` is the evdev controller name. Disconnected info has empty
`id`/`name`, `capabilities=0` and retains the current `generation`. Rumble is bounded by
the kernel `replay.length` plus a library deadline; no background thread is used.

Reserved buttons (`PLAYOS_BUTTON_SYSTEM`, `PLAYOS_BUTTON_QUICK_MENU`,
`PLAYOS_BUTTON_POWER`) are never delivered to games. Touch coordinates are normalised
`0..1`; raw panel values are provided for pixel mapping. The OSK requires the PlayOS
Wayland backend; desktop stub builds report unsupported.

## `playos_display.h` — display queries and requests

| Symbol | Purpose |
|---|---|
| `playos_display_get_info` | Read `PlayOSDisplayInfo` (width/height/refresh/scale/orientation/HDR flag). Uncached (sysfs/EDID per call); returns -1 and zeroes the struct when no DRM connector/EDID is available — cache the result and fall back to 60 Hz. |
| `playos_display_set_vsync` | Request vsync preference (policy may override). |
| `playos_display_get_brightness` | Read panel brightness 0..100. |
| `playos_display_set_brightness` | Request panel brightness 0..100 (clamped). |

Games do not configure resolution/display policy; the compositor owns it. HDR is
post-MVP (`hdr_supported` is 0).

## `playos_storage.h` — per-profile paths and atomic writes

| Symbol | Purpose |
|---|---|
| `playos_storage_get_install_path` | Read-only game install directory. |
| `playos_storage_get_saves_path` | Per-profile save directory (created by init). |
| `playos_storage_get_cache_path` | Per-profile cache directory (may be cleared). |
| `playos_storage_get_screenshots_path` | Per-profile screenshot directory. |
| `playos_storage_free_bytes` | Free bytes on the data partition (`-1` on error). |
| `playos_storage_get_profile_id` | Active local profile id or NULL. |
| `playos_storage_get_profile_dir` | Build a validated profile root path. |
| `playos_storage_atomic_replace` | Atomically rename a prepared file into place. |
| `playos_storage_atomic_write` | Write temp + atomic rename; safe against crashes. |
| `playos_storage_get_games_path` | Root directory containing installed games. |
| `playos_storage_get_removable_path` | Mounted removable SD card path (`/run/media/sdcard`, read-only), or NULL when no card is mounted (S140). |

Returned path strings are process-lifetime pointers; never free them. Games can access
only their own saves/cache/install paths; never write to `/data/config` or another
profile's paths. Prefer `playos_storage_atomic_write` for saves/state.

## `playos_audio.h` — system audio state

| Symbol | Purpose |
|---|---|
| `playos_audio_get_info` | Read `PlayOSAudioInfo` (rate/channels/bits/volume/mute). |
| `playos_audio_set_master_volume` | Request system master volume (foreground only). |
| `playos_audio_set_muted` | Request system mute/unmute (foreground only). |

Games render audio with their framework (raylib audio/miniaudio, SDL3 audio, ALSA);
this header does not provide playback streams. Handle missing audio devices gracefully
(`IsAudioDeviceReady()` / `-ENOTSUP`) and pause audio on background/suspend.

## `playos_power.h` — battery, thermal and performance profiles

| Symbol | Purpose |
|---|---|
| `playos_power_get_info` | Read `PlayOSPowerInfo` (power state, battery %, thermal, temps, active profile); best-effort with a 1 s cache and degraded defaults when sysfs is absent. |
| `playos_power_get_quality_recommendation` | Deterministic `PlayOSGameQuality` (`PLAYOS_QUALITY_LOW`=0 / `BALANCED`=1 / `HIGH`=2) from the cached power snapshot; returns 0, or -1 for NULL `out`. Never changes system policy. |
| `playos_power_request_profile` | Request `BALANCED`/`POWER_SAVE`/`PERFORMANCE` (thermal policy may deny). |

`PlayOSGameQuality` is `min(profile base, thermal cap, battery cap)`:
PERFORMANCE/BALANCED/POWER_SAVE → HIGH/BALANCED/LOW; NORMAL/WARM/HOT|CRITICAL cap at
HIGH/BALANCED/LOW (invalid thermal fails safe to LOW; invalid profile falls back to
BALANCED). On battery, ≤ `PLAYOS_QUALITY_BATTERY_LOW_PERCENT` (20%) caps LOW,
21–`PLAYOS_QUALITY_BATTERY_MEDIUM_PERCENT` (40%) caps BALANCED, and >40% or an unknown /
out-of-range percentage does not cap; non-battery states never cap. Pair it with the
uncached `playos_display_get_info()` for a refresh-aware frame cap (see
`benchmarking.md` and `cookbook.md`).

Power/thermal state is advisory; respect thermal limits and avoid changing profile in a
tight loop. Poll at a sensible cadence (~1 Hz), not every frame.

## `playos_logging.h` — structured logs and crash marker

| Symbol | Purpose |
|---|---|
| `playos_log` | Structured log line (use `PLAYOS_LOG_I/W/E` macros). |
| `playos_log_crash_marker` | Write a crash marker for dev diagnostics. |

Logs go to the game's stderr (captured by init into `/data/log/game-<id>-stderr.log` on
device); avoid secrets/PII in log lines.

## `playos_device.h` — device profile and capabilities

| Symbol | Purpose |
|---|---|
| `playos_device_profile_id` | Active profile id (e.g. `rog-ally`, `generic`). |
| `playos_device_profile_name` | Human-readable profile name. |
| `playos_device_profile_schema_version` | Profile schema version (0 for fallback). |
| `playos_device_profile_hash` | SHA-256 hex digest of the installed profile bytes. |
| `playos_device_has_capability` | Effective capability = profile-supported AND probed. |
| `playos_device_capability_supported` | Whether the profile declares the capability. |
| `playos_device_capability_probed` | Whether runtime probing finds it present. |
| `playos_device_input_action` | Resolve an evdev code to `PlayOSDeviceInputAction`. |
| `playos_device_input_alias` | Profile alias string for an input field, or NULL. |
| `playos_device_display_width` | Profile default display width. |
| `playos_device_display_height` | Profile default display height. |
| `playos_device_display_refresh_rate` | Profile default refresh rate. |

Use capability checks (for example `power.battery`, `display.brightness`, `input.basic`)
to tailor optional features instead of assuming a specific device.

## `playos_account.h` — PlayOSUniverse account and tickets

| Symbol | Purpose |
|---|---|
| `playos_account_supported` | 1 when the account transport is available. |
| `playos_account_link_start` | Start a device-code/account link flow. |
| `playos_account_link_poll` | Poll an in-progress link flow. |
| `playos_account_link_password` | Link with an email/password flow (where exposed). |
| `playos_account_link_state` | Query current link/account state. |
| `playos_account_register` | Registration flow transport (as supported). |
| `playos_account_cancel` | Cancel an in-progress link flow. |
| `playos_account_unlink` | Unlink/revoke the current account binding. |
| `playos_account_ticket` | Obtain a short-lived service ticket over `PLAYOS_ACCOUNT_FD`. |

Games never see credentials, refresh tokens, `/data/config` or the universe base URL;
the trusted `playos-account` daemon derives the game binding and mints/forwards tickets.
Most account link/register UI belongs to the trusted shell; games use the cloud service
wrappers below.

## `playos_cloud.h` — local-first leaderboards, achievements and cloud saves

| Symbol | Purpose |
|---|---|
| `playos_cloud_supported` | 1 when a game/shell account transport exists. |
| `playos_leaderboard_submit` | Submit a score locally-first; JSON result or offline state. |
| `playos_leaderboard_get` | Read top-N/around-me/local cached board JSON. |
| `playos_achievement_unlock` | Unlock an achievement locally and queue sync. |
| `playos_achievement_progress` | Advance monotonic achievement progress and queue sync. |
| `playos_achievement_list` | List achievements from online/cache state. |
| `playos_cloud_save_list` | List save slots (optionally prefix-filtered); merges server metadata with local `local`/`pending`/`conflict` flags, returns offline local list when offline/unlinked. |
| `playos_cloud_save_upload` | Local-first versioned upload for a slot (`slot`, data, len); returns 0 synced/queued JSON, `-EEXIST` on base-version conflict with server metadata (local payload preserved), `-EINVAL`/`-EFBIG`/`-ENOSPC`/`-EIO`. |
| `playos_cloud_save_download` | Download a slot (verifies sha256/size), updates local copy and returns metadata + `payload_base64`; preserves dirty/conflicting local payload as `conflicts/<slot>.local.bin` + `previous_local_base64`; offline falls back to local or `-ENOENT`. |
| `playos_cloud_save_delete` | Delete a slot locally-first with base-version tombstone; online 409 conflict returns `-EEXIST`, offline queues and returns 0. |
| `playos_cloud_save_sync` | Flush queued uploads/tombstones when online; returns `{"synced","conflicts","pending","offline"}`; conflicts are recorded, never auto-retried. |
| `playos_cloud_service_ticket` | Trusted shell only: request a service ticket. |
| `playos_cloud_shell_get` | Trusted shell only: GET a service path with a ticket. |

S127 macros: `PLAYOS_CLOUD_SAVE_SLOT_MAX` (64 chars), `PLAYOS_CLOUD_SAVE_MAX_BYTES`
(4 MiB), `PLAYOS_CLOUD_SAVE_MAX_SLOTS` (32), `PLAYOS_CLOUD_SAVE_SERVICE` (`"saves"`).
Save state lives under `<saves>/.playos/cloud/saves/` (`index.json`, `<slot>.bin`,
`conflicts/`); payloads are opaque bytes up to 4 MiB per slot and services exchange
canonical base64 JSON (`/api/v1/saves/{title}[/{slot}]`). Cloud calls write durable local
state before network and return local/offline results when unlinked or offline (negative
errno on invalid input/denied tickets). Manifest `leaderboards`/`achievements`
definitions and examples are in [`cloud-services.md`](cloud-services.md).

## `playos_store.h` — PlayOS Store client (trusted shell/worker only)

| Symbol | Purpose |
|---|---|
| `playos_store_list_sources` | List configured store sources. |
| `playos_store_add_source` | Add/update a store source record. |
| `playos_store_remove_source` | Remove a store source. |
| `playos_store_list_items` | Read cached catalog items (highest version per app). |
| `playos_store_icon_path` | Return the worker-cached catalog icon path for store/app/version. |
| `playos_store_refresh_catalog` | Start async `refresh-catalog` worker request. |
| `playos_store_install` | Start async install request. |
| `playos_store_update` | Start async update request. |
| `playos_store_uninstall` | Start async uninstall request. |
| `playos_store_poll` | Poll worker lifecycle/catalog/install events. |

Trusted shell/root callers only; games receive `-EACCES`. The shell never constructs
`/data/stores` paths or performs network I/O — the worker owns both. See
[`../playos-spec/src/store-client.md`](https://github.com/PlayOS-Foundation/playos-spec/blob/main/src/store-client.md)
and [`../playos-spec/src/marketplace.md`](https://github.com/PlayOS-Foundation/playos-spec/blob/main/src/marketplace.md).

## Header/index checks

`playos-tools/tools/check-sdk-docs.sh` verifies that every public header above is
documented and that `playos_*` symbols referenced in the SDK docs exist in
`playos-platform-api/include/playos/` when that sibling checkout is present. This file
links normative semantics instead of duplicating the specification.
