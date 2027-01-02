# Desktop-Hosted PlayOS Session (Sprint 135)

`playos session` runs the real PlayOS userspace — `playos-compositor`,
`playos-shell`, `playos-overlay` and a session-profile game — inside a nested
Wayland window on a Linux desktop (or WSL2/WSLg). It is the high-fidelity host
profile: same compositor, shell screens, trusted control socket, foreground state
machine and `/data` layout as the device, with the session's own runtime and data
roots. Spec: `playos-spec/src/desktop-session.md`, ADR-0027.

## Prerequisites

- Linux x86_64 with a Wayland desktop (`WAYLAND_DISPLAY` set) or WSL2 + WSLg.
- Host graphics packages (Mesa EGL/GLES, Wayland client, ALSA) and the host
  dependency stack built into `/opt/playos-deps` (wlroots 0.20, wayland-protocols):
  `playos-refdistro/scripts/build-host-deps.sh`.
- Session runtime payload under `$PLAYOS_SDK/session/` — built by
  `playos-refdistro/scripts/build-host-session.sh` (or `export-sdk.sh` when host deps
  are present, or `PLAYOS_EXPORT_SESSION=1`). `playos doctor` checks the payload and
  the parent display.

## Quick start

```sh
export PLAYOS_SDK=/path/to/playos-tools/sdk
# 1. build the project for the session profile
"$PLAYOS_SDK/bin/playos" build my-game --profile session
# 2. start the session with the game staged and launched
"$PLAYOS_SDK/bin/playos" session my-game --no-build --launch
# or one command (builds first):
"$PLAYOS_SDK/bin/playos" session my-game --launch --size 1280x720
```

Other entry points:

- `playos run my-game --profile session` — build (unless `--no-build`) then run the
  session with the game launched.
- `playos dev my-game --profile session` — watch/rebuild/relaunch loop; each change
  rebuilds the session profile and restarts the session with the new binary.
- `playos test my-game --profile session` — validate + build the session profile.
- `playos session` (no directory) — just start the PlayOS shell/overlay session.

## Options

| Option | Meaning |
|---|---|
| `DIR` | optional project directory to stage (and launch with `--launch`); builds the session profile unless `--no-build` |
| `--size WxH` | nested compositor output size (default `1280x720`; passed as `WLR_WL_OUTPUTS=PlayOS:WxH`); fixed-size window |
| `--no-overlay` / `--overlay PATH` | run without the overlay (no OSK/pause overlay) or with a specific binary |
| `--launch` | stage the project and send `LaunchGame` after the shell is ready |
| `--timeout S` | stop the whole session after S seconds (useful for scripts/CI) |
| `--screenshot FILE` | capture a PNG via the shell `SIGUSR1` screencopy path, copy it to `FILE` and stop the session (replaces the monitoring loop; Sprint 137) |
| `--screenshot-timeout S` | seconds to wait for shell readiness, optional `--launch` game start and the PNG (default `10`) |
| `--no-build` / `--build` | reuse or force the session build directory (`build-session`) |
| `--json` | emit one JSON object: `ok`, `command`, `profile`, `session_root`, `runtime_dir`, `data_dir`, `size`, `display`, `game_id`, `install_dir`, `launched`, `no_overlay`, `pids`, `exit_codes`; with `--screenshot`, also `screenshot` |

Environment: `PLAYOS_SESSION_ROOT` (default
`${XDG_DATA_HOME:-$HOME/.local/share}/playos/session`), `PLAYOS_RUNTIME_DIR` /
`PLAYOS_DATA_DIR` (default `<root>/run`, `<root>/data`), `PLAYOS_SESSION_BIN`
(override the runtime binary directory), `PLAYOS_SESSION_SIZE` (default size),
`WAYLAND_DISPLAY` (mandatory — a missing parent display fails with
`no_wayland_display`, exit 2).

## What runs

```text
$SESSION_ROOT/run/{control.sock,compositor.sock,compositor-ready,session.pid,playos-0}
$SESSION_ROOT/data/{config,profiles,games,log,screenshots,playtime,cache}
$SESSION_ROOT/data/log/{session,compositor,shell}.log
```

- `playos-session` (host `playos-init`) serves the control/compositor sockets for the
  invoking user only, bootstraps the data tree, owns the game lifecycle and the
  overlay, and answers device-only requests (network, Bluetooth, updates, installer,
  account, hardware policy, perf profile, dev, rollback, factory reset) with typed
  `unsupported` errors.
- `playos-compositor` runs with `PLAYOS_BACKEND=wayland` on the parent display; the
  shell is a trusted client on `playos-v1`; sessions use the real foreground state
  machine, first-frame rule and nested screencopy.
- `playos-shell` shows `PlayOS Session` / `desktop session (no sandbox)` in About,
  honest offline states for Network/Bluetooth/Store/Account, and gates update/install
  rows as `unavailable`.

## Project staging and the session profile

`playos build --profile session` (`sdk/scripts/build-session.sh`) builds the same
source with the host compiler: host `libplayos` (evdev), host raylib
`PLATFORM_PLAYOS` (`raylib-playos` ES3 default, `raylib-playos-gl43`), host SDL3
desktop framework for Meson/SDL3 projects, or host EGL/GLES/GL/Vulkan + Wayland for
raw WSI templates. Rust and Zig starters return `unsupported_profile` for `session`.

`playos session DIR` copies `manifest.json`, the executable (from
`build-session/`), and `assets/`/`resources/`/`data/` (for example `data/recipe.json` in
recipe projects) to `$SESSION_ROOT/data/games/<id>/` using a safe bounded regular-file
copy (symlinks skipped). Pressing the game in Library/Game Detail (controller
input) or `--launch` starts it through `playos-session`; logs land in
`data/log/game-<id>-stderr.log`, saves under `data/profiles/<id>/saves/<game-id>/`.

## Input

- Controllers use the existing evdev path — the invoking user needs read access to
  `/dev/input/event*` (e.g. membership in the `input` group) and the system needs a
  readable gamepad. The shell scans for gamepads continuously and logs
  `NO gamepad found` when none is visible.
- There is no compositor keyboard forwarding. Keyboard-as-gamepad via a `uinput`
  virtual pad helper is planned/parked; `/dev/uinput` usually needs root or a udev
  rule, and WSL2 typically has no `/dev/input` or `/dev/uinput` at all.

## WSL2 + WSLg

Ubuntu x86_64 under WSL2 is the supported Windows workflow (ADR-0026). Install the
host prerequisite packages inside WSL2 (`playos-refdistro/scripts/setup-ubuntu.sh`),
build `/opt/playos-deps`, export the SDK with the session payload, then use the same
commands — WSLg provides `WAYLAND_DISPLAY=wayland-0` to the nested compositor. Use
Linux paths under `~/`, keep `/mnt/c` out of the build paths, and expect software
rendering (Mesa d3d12/WSLg) to be slower. Input inside WSL2 is limited: host
gamepads usually are not exposed via `/dev/input` (a USBIP/controller passthrough
tool may help); keyboard play needs the parked uinput helper. WSL2/WSLg was not
validated in the implementation environment — Linux desktop + headless Weston smoke
is the recorded evidence.

## Fidelity and limits

Real: compositor, shell, overlay, `playos-v1`, trusted control socket, foreground
state machine, first-frame rule, wlr-screencopy, raylib PlayOS backend, evdev input,
profiles/settings/saves/screenshot layouts, Library/Game Detail/launch/lifecycle.

Not simulated: Landlock/seccomp/uid sandbox (games run as your user), DRM/KMS and
atomic modeset, 120 Hz pacing, Wi-Fi/Bluetooth stacks, A/B updates/recovery/installer,
Store worker/cloud/account daemons, battery/TDP/thermal, HDMI/4K output policy. The
nested window is fixed size.

## Headless CI smoke

Any Wayland parent works, including a headless Weston:

```sh
XDG_RUNTIME_DIR=/tmp/playos-wl WLR_BACKENDS=headless weston --backend=headless-backend.so &
export XDG_RUNTIME_DIR=/tmp/playos-wl WAYLAND_DISPLAY=wayland-0
"$PLAYOS_SDK/bin/playos" session my-game --launch --timeout 15 --json
```

The exit JSON reports `ok`, pids and exit codes; `data/log/{session,compositor,shell}.log`
show `compositor-ready`, shell registration, `GameStarted`/`GameExited` and the
compositor returning to `SHELL_FOREGROUND`. Software GL (llvmpipe) is fine.

### Shell smoke harness (P3-S2)

`playos-shell/tools/smoke-session.py` wraps the headless Weston lifecycle and the
`playos session --screenshot --json` command into a repeatable shell smoke test. It
boots that Weston itself (temp 0700 `XDG_RUNTIME_DIR`, `wayland-0`), isolates a
`PLAYOS_SESSION_ROOT` per capture, and captures the 10-screen matrix
(`splash`, `users`, `home`, `library`, `settings`, `store`, `network`, `system`,
`about`, `storage`) with `--size 1920x1080 --no-overlay`: one normal launch for
`splash`, the rest via `PLAYOS_DEBUG_SCREEN=<name>`. Each PNG is checked in pure
Python (signature, IHDR/CRC, 1920×1080, 8-bit RGB/RGBA, ≥4096 bytes, inflated IDAT
length, ≥16 distinct bytes) and shell.log must contain `entering main loop`,
`debug screen override: <name>` (debug captures only) and `screenshot -> ... (ok=1)`;
all 10 hashes must be unique. Output: `screenshots/`, `logs/<name>/`,
`weston.log`, `report.json` (`playos-shell-smoke-v1`) under `--out` (default
`smoke-artifacts`); `--keep` also saves the per-capture session roots.

```sh
python3 playos-shell/tools/smoke-session.py \
  --playos "$PLAYOS_SDK/bin/playos" --sdk-root "$PLAYOS_SDK" --out smoke-artifacts
```

Exit 0 on pass or explicit park (`PARKED: <reason>` + `status=parked` when `weston`,
the CLI, the session payload binaries or shell assets are missing); exit 1 on a real
failure (Weston start, CLI error, bad/missing PNG, missing log marker, duplicate hash,
timeout, lingering processes). `--screens users,home` captures a subset. The shell repo's
`smoke` CI job builds the host deps + session payload, runs the harness and uploads
`smoke-artifacts/`. Input injection/uinput is unavailable, so the harness selects screens
with debug overrides instead of navigating.

## Gallery and screenshots

Press the COMMAND screenshot button (or send `SIGUSR1` to `playos-shell` during a
session) to capture through the compositor's screencopy path; the PNG lands in
`$SESSION_ROOT/data/profiles/<id>/screenshots/` and appears in the shell Gallery.

### Automated capture with `playos session --screenshot`

`playos session --screenshot FILE [--screenshot-timeout S]` (and `playos run --profile
session --screenshot FILE`) requests a screenshot without a physical button, copies the
PNG to `FILE` and tears the session down. With `--launch`, it first waits for the game to
start (`async: game started` in `shell.log`, `GameSurfaceReady` in `session.log` or
`GAME_FOREGROUND` in `compositor.log`) before signalling the shell.

The `--json` payload gains a `screenshot` object: `path`, `source_path`, `width`,
`height`, `bytes`, `sha256` and `captured_by` (`shell`). The PNG signature and IHDR
dimensions are validated. Failure codes (exit 1, structured `--json` error): `shell_not_ready`,
`game_start_timeout`, `screenshot_timeout`, `screenshot_failed`. See
[`agent-api.md`](agent-api.md) for the agent surface and MCP tool wrappers.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `no_wayland_display` | run from a Wayland session or start headless Weston; `WAYLAND_DISPLAY` must point at the parent compositor |
| `session_runtime_missing` | build the payload: `playos-refdistro/scripts/build-host-session.sh` (needs `/opt/playos-deps`) |
| `compositor_start_failed` | the nested Wayland backend could not create a GL context — check `data/log/compositor.log`; WSLg/Mesa d3d12 may need a real Linux desktop |
| `NO gamepad found` | no readable `/dev/input/event*` gamepad; add the user to the `input` group or plug in a gamepad |
| `No store sources configured` / offline Network | expected in a session — no store worker/network daemon runs |
| Old game binary runs after an edit | the session stages from `build-session/`; rebuild with `playos build --profile session` first |
