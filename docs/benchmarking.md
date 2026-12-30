# PlayOS Benchmarking and Regression

This page is the workload, suite, baseline and CI reference for Sprint 64. The frame-telemetry
schema itself is normative in `playos-spec/src/performance-metrics.md`; this page describes how
benchmarks are run and compared.

## Workloads

Benchmarks are real PlayOS samples launched through the dev companion (`playos-devd`); they are
not synthetic host benchmarks. Each game workload follows the same pattern: launch → expect
running → 4 s settle → `profile` (15 s) → terminate → expect stopped. The game workloads use
the manifest `id` in `launch`/`expect_game`; the short name is the workload label used in
reports and baselines.

| Workload label | Manifest id | Target | Purpose |
|---|---|---|---|
| `shell-idle` | — | `shell` | Idle shell frame rate (respects the shell idle policy) |
| `shell-interaction` | — | `shell` | Scripted virtual-pad navigation followed by a profile of the settled shell scene |
| `bunnymark` | `com.playos.sample-bunnymark` | `game` | Raylib renderer throughput (up to 80k sprites) |
| `bullet-hell` | `com.playos.sample-bullet-hell` | `game` | Dense shape/atlas drawing load at 60 fps |
| `cel-shading` | `com.playos.sample-cel-shading` | `game` | raylib model + ES3 shader passes |
| `gl-wsi-demo` | `com.playos.sample-gl-wsi` | `game` | Raw Wayland/EGL/GLES3 client |
| `vulkan-wsi-demo` | `com.playos.sample-vulkan-wsi` | `game` | Raw Wayland/Vulkan 1.3 swapchain client |

Notes:

- `profile` blocks the single-threaded devd event loop for its duration, so input cannot be
  injected *during* a profile. `shell-interaction` therefore profiles the shell state after the
  scripted sequence; it is not an active-input latency measurement.
- The input-dependent steps (`attach`, `restart_shell`, `seq`, `profile`) carry
  `requires:["input"]`; the suite ends with `destroy` and `restart_shell` because destroying
  the virtual pad leaves the shell's virtual-pad fd hung up.
- After `restart_shell` the shell shows the boot splash and user picker (Sprint 21); the suite
  waits, presses `SOUTH` to sign in, and waits for Home before navigating.
- Benchmark sample binaries emit optional `PERF` records through `playos_perf.h` when built
  with `PLAYOS_HAVE_PERF`/`PLAYOS_METRICS=1`; without metrics they are no-ops. When the sample
  does not emit records, devd falls back to the compositor's per-role `game` records.

## Quality-aware pacing (Sprint 125)

Games can poll the platform quality recommendation at ≤1 Hz and adapt workload/frame cap
instead of guessing from raw temperatures:

```c
PlayOSGameQuality quality;
PlayOSDisplayInfo disp;
int have_display = 0;

if (playos_power_get_quality_recommendation(&quality) != 0)
    quality = PLAYOS_QUALITY_BALANCED;
if (playos_display_get_info(&disp) == 0 && disp.refresh_rate >= 30.0f)
    have_display = 1;

static double quality_frame_cap_ms(PlayOSGameQuality q, const PlayOSDisplayInfo *d, int have_d)
{
    double hz = (have_d && d->refresh_rate >= 30.0f) ? (double)d->refresh_rate : 60.0;
    if (hz > 120.0) hz = 120.0;
    double native_ms = 1000.0 / hz;
    if (q == PLAYOS_QUALITY_HIGH) return native_ms;
    if (q == PLAYOS_QUALITY_BALANCED) return native_ms < 16.666 ? 16.666 : native_ms;
    return native_ms < 33.333 ? 33.333 : native_ms; /* LOW: <=30 fps */
}

int fps = (int)(1000.0 / quality_frame_cap_ms(quality, &disp, have_display) + 0.5);
SetTargetFPS(fps); /* call only when the tier or cached refresh changes */
```

- `playos_power_get_info()` is cached 1 s inside libplayos; derive the tier with
  `playos_power_get_quality_recommendation()` and do not add another per-frame poll.
- `playos_display_get_info()` is **uncached** (sysfs/EDID per call), zeroes the struct and
  returns -1 without DRM: cache the `PlayOSDisplayInfo`/`have_display` state, refresh it at
  ≤1 Hz (or on state changes), and fall back to 60 Hz when `have_display == 0` or
  `refresh_rate < 30.0f`.
- Tiers: `PLAYOS_QUALITY_LOW` ⇒ ≤30 fps cap (`33.333` ms min), `PLAYOS_QUALITY_BALANCED`
  ⇒ ≤60 fps cap (`16.666` ms min), `PLAYOS_QUALITY_HIGH` ⇒ native refresh (clamped to
  120 Hz). `sdk-reference` scales its particle workload 500/1000/2000 and shows
  quality/profile/thermal/power/refresh/cap on the HUD; log context changes once per change.
- Keep `PERF` measurements honest: record the active profile/power/quality context per
  window and never compare across quality tiers; a tier change inside a window makes it a
  transition sample. See `playos-spec/src/performance-metrics.md` §6.

## Suites

Suites live in `playos-tools/tools/playos-dev/suites/` and are resolved by name, `name.json`, or
path:

| Suite | Scope |
|---|---|
| `smoke` | Dev-image health: screenshot, 2 s bench, recent shell log |
| `game` | Launch/screenshot/terminate of `bullet-hell` |
| `display` | Display output mode cycling through the virtual pad |
| `shell-scenes` | Per-scene idle shell profiles (`users`, `home`, `library`, `settings`) |
| `bench-smoke` | Fast S63 benchmark: `shell-idle` + `bunnymark` (5 s profiles) |
| `bench-full` | All seven Sprint 64 workloads (15 s profiles; 10 s shell interaction) |

Suite steps are JSON objects. Supported operations include `wait`, `attach`, `destroy`,
`restart_shell`, `seq`, `launch`, `terminate`, `expect_game`, `expect_display`, `expect_log`,
`screenshot`, `bench` and `profile`. Steps accept `requires` (caps/labels; a missing cap marks
the step `skipped` with `missing_cap:<name>`), `optional`, `retries` and `timeout_ms`.
Put `requires` on **every** step of a cap-dependent block, not only on `profile`.

`profile` steps support `seconds`, `label`, `target` (`shell`, `game`, `overlay`),
`expect_scene`, and thresholds (`min_fps`, `min_fps_1pct_low`, `max_frame_ms_p95`,
`max_cpu_percent`, `max_gpu_temp_c`). Profiles download per-run JSON/CSV artifacts under
`output/tests/<run>/targets/<id>/reports/`; aggregate and per-target reports are
`output/tests/<run>/report.json` and `output/tests/<run>/targets/<id>/report.json`.

Keep suites deterministic and bounded; do not bake one machine's numbers into suite steps.
`bench-smoke` keeps only lenient sanity thresholds (`min_fps: 1`); regression detection is
baseline comparison. QEMU/emulator runs validate schema/tooling only and are never a
performance baseline.

## Baselines and comparison

Baselines use `schema: "playos-bench-baseline-v1"` and live in
`playos-tools/tools/playos-dev/baselines/`:

- `ally-1080p.json` — target class `ally-1080p`, full `bench-full` workload set (it also
  contains the `shell-idle`/`bunnymark` keys used by `bench-smoke`).
- `ally-1080p-shell-scenes.json` — Sprint 73 per-scene idle shell baseline; independent.

Each baseline records `schema`, `target_class`, `created_utc`, `image`
(`version`/`spec`/`shell` from `/etc/playos/build-info`), `workloads` with the metrics below,
and `context` from the first profile (`performance_profile`, `power`):

`fps_avg`, `fps_min`, `fps_1pct_low`, `fps_0_1pct_low`, `frame_ms_avg`, `frame_ms_p50`,
`frame_ms_p95`, `frame_ms_p99`, `frame_ms_max`, `frames`, `window_ms`, `cpu_percent`,
`max_gpu_temp_c`.

Compare with:

```sh
cd playos-tools/tools/playos-dev
python3 playos_dev.py --host <ally> test --suite bench-full \
  --baseline baselines/ally-1080p.json
python3 playos_dev.py --host <ally> test --suite bench-smoke \
  --baseline baselines/ally-1080p.json
# host-only compare of a saved report
python3 playos_dev.py compare --run report.json --baseline baselines/ally-1080p.json
```

Compare rules (S63):

- FPS metrics regress when the run is more than `--tolerance-pct` (default 10%) below baseline;
  p95/p99 frame time regresses when more than `--tolerance-pct` above baseline.
- `max_gpu_temp_c` regresses when above baseline + `--tolerance-temp` (default 5 °C).
- Missing baseline/workload or metric is reported as `skipped:missing_*` and does not fail.
- A missing workload in the baseline is **not** a regression; add it via an explicit baseline
  update.

Update a baseline only from a single-target run and only explicitly:

```sh
python3 playos_dev.py --host <ally> test --suite bench-full \
  --update-baseline baselines/ally-1080p.json \
  --baseline-target-class ally-1080p
```

`--baseline-target-class` is required to retain `ally-1080p`; without it
`--update-baseline` records the device model as `target_class`. Record the reason for a
baseline refresh in the commit message; do not commit hostnames, tokens, screenshots or raw
logs. Refresh after material image/driver changes (including the Sprint 84 Buildroot/Mesa
refresh) and re-run `bench-smoke` against the refreshed baseline.

## CI

`.github/workflows/device-bench.yml` in `playos-refdistro` runs on the self-hosted
`playos-ally` runner (labels `self-hosted, Linux, X64, playos-ally`; `PLAYOS_ALLY_HOST`
repository variable; Python 3, `ssh`, and an authorized dev-image SSH key):

- Schedule: nightly `bench-smoke` (`43 4 * * *`) and weekly `bench-full` (`13 5 * * 0`).
  Manual dispatch selects `bench-smoke` or `bench-full`.
- Concurrency group `playos-device-ally` is shared with `device-test.yml`
  (`cancel-in-progress: false`), so the two workflows never drive one Ally concurrently. The
  per-target `flock` remains a second guard.
- Preflight runs `doctor`. On a scheduled run, a failed preflight writes a
  `device_unavailable` step summary and `output/device-unavailable.json` and exits green
  without running the suite; a manual dispatch fails.
- Suite runs compare against `baselines/ally-1080p.json` with `--tolerance-pct 10
  --tolerance-temp 5`; reports land in `output/tests/<run>/` and `output/ci-report.json`.
- `scripts/scan-artifacts.sh` scans `playos-tools/tools/playos-dev/output` before upload.
  Artifacts: aggregate/per-target `report.json`, `reports/*.json`, `reports/*.csv`,
  `ci-report.json` and `device-unavailable.json` (retention 14 days).

The runner prerequisites and artifact handling match `device-test.yml`; see
`playos-memorymap/RECIPES/14-device-farm.md`.

## External-tool policy

No new external benchmark frameworks are added to the PlayOS image in this sprint. Use the
native workloads and dev-companion profiles; host-side tools are fine for analysis.

| Tool / approach | Policy | Reason / alternative |
|---|---|---|
| MangoHud / GOverlay | Not shipped | Use native `PERF` metrics, `playos-dev profile`, and the optional Sprint 66 HUD |
| PTS / Phoronix Test Suite | Host-side model only | No exporter in scope; keep workload definitions in `suites/` |
| GHUL (GPU/Hardware Utility Layout) | Ideas absorbed | Use the ES3 vs native GL/Vulkan workload split in `bench-full`; no package |
| vkmark | Not packaged | Use `vulkan-wsi-demo`; `glmark2` belongs to the Sprint 65 profiling image only |
| apitrace | Host desktop only | Device tracing is not part of the dev image; use host desktop builds |
| voglperf | Skipped | Unmaintained / superseded by native metrics and `profile` |
| PipeWire / JACK / Easy Effects | Rejected on device | ADR-0007: ALSA only; use `playos_audio`/ALSA mixer for device audio |
| hyperfine | Host-side only | Use for host CLI timing, not image benchmarks |
| fio / iperf3 / stress-ng | Sprint 65 profiling image only | Not in standard dev/prod images; see `Sprint-65.md` |
| Blender / Audacity / Ardour | Host content tools only | Never shipped on device; use for asset/content production |

## Evidence to record

For a benchmark change record: the suite and run id, target id and caps, `report.json` path,
the compared baseline and tolerances, the baseline update commit/reason, the image build-info
(version/spec/shell) and performance profile, and the CI run attempt (green or
`device_unavailable`). Human checks remain separate from automated numbers.
