# Taisei Project — PlayOS SDK port (Sprint 107)

SDK-only cross-build of upstream [Taisei Project](https://github.com/taisei-project/taisei)
`v1.4.6` for PlayOS (musl, x86_64) that produces the
`org.taisei-project.taisei/` game bundle. No Buildroot package, defconfig,
image or `versions.lock` change is involved.

## Build

```sh
PATH=playos-refdistro/output/ally/host/bin:$PATH \
  playos-tools/ports/taisei/build.sh
```

Host prerequisites:

- Meson >= 1.10 (Buildroot host `meson` 1.12.1 works).
- Python with `compression.zstd` (>= 3.14) or `backports.zstd` — Taisei's
  `package_data` packs atlases with zstd. The Buildroot host `python3` 3.15
  has stdlib zstd.
- `ninja`, `git`, and a host `pkg-config` that does not inject a sysroot.
  Buildroot's `output/<target>/host/bin/pkg-config` wrapper is skipped on
  purpose because it prefixes SDK paths with the Buildroot sysroot.
- Exported SDK (`playos-refdistro/scripts/export-sdk.sh`) with the toolchain
  and `sdk/frameworks/sdl3` (SDL3 3.4.20 + closure + cglm 0.9.7).

`build.sh` clones/verifies the pinned tag and submodules into
`~/.cache/playos-taisei/src` (override with `PLAYOS_TAISEI_CACHE`), builds in
`~/.cache/playos-taisei/work`, and writes:

```
playos-tools/ports/taisei/out/org.taisei-project.taisei/
  manifest.json
  bin/game                 # SDK musl wrapper: env mapping + execv
  taisei                   # SDK musl Taisei binary (gl33 renderer)
  data/00-taisei.zip       # packaged assets (package_data)
  data/10-l10n.zip
  data/gamecontrollerdb.txt
  COPYING.txt
  assets/icon.png
playos-tools/ports/taisei/out/org.taisei-project.taisei.build-info.txt
```

`out/` is gitignored; the source cache and build tree live outside the repo.
Override the output directory with `PLAYOS_TAISEI_OUT`.

## Build choices

- `-Dallocator=libc`: the pinned mimalloc wrap fails to cross-configure with
  the SDK toolchain.
- LTO is enabled (Taisei's default). This requires an SDK exported with the
  current `export-sdk.sh`, which links `liblto_plugin.so` into
  `toolchain/lib/bfd-plugins` so the SDK `ar` archives LTO objects correctly
  (`smoke.sh` asserts it). Very old SDK exports need a re-export.
- `-Ddefault_library=shared -Dkoishi:default_library=static`: Taisei's project
  default `default_library=static` makes Meson pick the SDK toolchain
  sysroot's `libSDL3.a` instead of the framework's `libSDL3.so`; the override
  resolves the shared SDK closure while keeping Taisei's own libraries (and
  subproject koishi) static.
- `-Dinstall_relocatable=enabled -Dpackage_data=enabled`, release, stripped,
  `gl33` renderer only, `sdl` audio (null fallback), crypto/gamemode/docs/
  tests/shader transpiler disabled.
- The build uses `--wrap-mode=nofallback`: every dependency resolves from the
  SDK pkg-config (no wraps are downloaded).
- Source patches in `patches/*.patch` are applied in lexical order to a copy of
  the cached source; the copy gets a `.VERSION` override so the version stays
  `1.4.6` instead of `v1.4.6-dirty`. Patch 0001 adapts fullscreen detection to
  the PlayOS compositor, which sizes every xdg_toplevel to the output without
  advertising the xdg fullscreen state (otherwise SDL keeps the 800x600 windowed
  size). Patch 0002 links the PlayOS SDL bridge and lifecycle. Patch 0003 makes
  the virtual screen width follow the output aspect ratio so 16:9 outputs fill the
  display instead of being pillarboxed at 4:3 (see `patches/README.md`).

## Runtime wrapper (`bin/game`)

The wrapper is built with the SDK musl toolchain (`ld-musl-x86_64.so.1`,
`NEEDED libc.so` only). It resolves the game directory from
`PLAYOS_INSTALL_PATH` (fallback: cwd), maps the PlayOS environment and
`execv`s `<game>/taisei`:

| Variable | Value |
|---|---|
| `TAISEI_RES_PATH` | `<game>/data` |
| `TAISEI_RENDERER` | `gl33` |
| `TAISEI_STORAGE_PATH` | `$PLAYOS_SAVE_PATH` |
| `TAISEI_CACHE_PATH` | `$PLAYOS_CACHE_PATH` |
| `XDG_DATA_HOME`, `XDG_CONFIG_HOME` | `$PLAYOS_SAVE_PATH` |
| `XDG_CACHE_HOME` | `$PLAYOS_CACHE_PATH` |
| `HOME` (if unset) | `$PLAYOS_SAVE_PATH` (else cache) |
| `SDL_VIDEO_DRIVER` / `SDL_AUDIO_DRIVER` | `wayland` / `alsa` |
| `SDL_APP_ID` | `org.taisei-project.taisei` |
| `SDL_JOYSTICK_LINUX_CLASSIC` / `SDL_JOYSTICK_HIDAPI` / `SDL_HIDAPI_UDEV` | `1` / `0` / `0` |
| `SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS` | `1` |
| `SDL_VIDEO_WAYLAND_ALLOW_LIBDECOR` | `0` |

It also creates `<save>/xkb` (the image ships no `/usr/share/X11/xkb`) and
keeps the same PID for lifecycle/signals.

## PlayOS integration (S108)

`patches/0002-playos-sdl-bridge-and-lifecycle.patch` links `playos-sdl` and wires
Taisei into the PlayOS lifecycle/input contract:

- `playos_sdl_preinit("org.taisei-project.taisei")` before `init_sdl`;
  `playos_sdl_init()` after `gamepad_init()` (`SDL_INIT_GAMEPAD` already done);
  `playos_sdl_update()` once per frame at the top of `eventloop_run`;
  `playos_sdl_shutdown()` before `gamepad_shutdown()`.
- Lifecycle callback logs `PlayOS lifecycle: FOREGROUND/BACKGROUND/SUSPEND/
  RESUME/TERMINATE`; BACKGROUND/SUSPEND pause the SDL audio device and stop
  advancing logic/render until FOREGROUND/RESUME; TERMINATE exits 0 after
  saving config/progress; SIGTERM goes through the bridge's signal handler.
- Gameplay and menus are controller-only via the bridge virtual gamepad;
  reserved SYSTEM/QUICK_MENU never reach Taisei.
- Fullscreen is the S107 output-sized surface (`Created a new window:
  1920x1080 (fullscreen)`); the compositor does not advertise xdg fullscreen
  state, so `video_is_fullscreen()` treats an output-sized window as fullscreen.

Validated on the Ally (S104 dev image, slot b, 0.3.30): 1080p full-frame
title/difficulty/character-select/gameplay/pause screenshots with no side bars
after patch 0003 (virtual screen 1067x600 on a 1920x1080 output), controller-only
menu -> difficulty -> character -> gameplay, pause, overlay BACKGROUND/RESUME
with audio suspend/resume and process SIGSTOP, MODE input stripped, 59.98 fps
(p50/p95/p99 17 ms), boot-to-first-frame ~1.0 s, TERMINATE/SIGTERM exit code 0 in
~0.4 s, and two-profile storage (`default`/`u5`) with persistence. The generic procedure is in
`playos-tools/docs/sdl3-porting.md`.

## Static validation

`build.sh` verifies before finishing:

- both ELFs are musl (`ld-musl-x86_64.so.1`); NEEDED is limited to the image/
  SDK allowlist; `taisei` links exactly one `libSDL3.so.0`; `bin/game` needs
  only `libc.so`;
- no host/build paths in the shipped binaries and no absolute symlinks;
- the manifest required fields, `id ==` directory name, version `1.4.6`,
  executable/icon presence and permissions;
- required bundle files (`COPYING.txt`, data zips, controller DB) and no
  world-writable files.

The build-info file records tool versions, the bundle file list/size and both
NEEDED sets for two-build comparison.

## Deploy and test

There is no `playos-dev` game-install command; deploy the bundle with the
`device-debug` SSH-tar recipe in `playos-skills/` (stop the game, stream to
`/data/games/org.taisei-project.taisei.new`, atomic swap keeping `.old`,
`chmod -R a+rX`), then use `playos-dev --host <ally> games list|launch|terminate`,
`logs game:org.taisei-project.taisei` and `shot`. The optional emulator smoke is
`playos-refdistro/scripts/emulator-run.sh --game-dir <bundle> --game-id
org.taisei-project.taisei --keep`.

Controller input, lifecycle semantics, fullscreen polish and the per-profile
isolation verification are Sprint 108.

## Attribution

Taisei Project is an unofficial Touhou Project fangame by Lukas Weber and
contributors; code is MIT-licensed (`COPYING.txt` from upstream is included
in the bundle), with the original soundtrack under CC-BY 4.0 and character
portraits by afensorm. The PlayOS port adds only the build recipe, launcher
wrapper and manifest; upstream source and assets are fetched at build time and
are not vendored in this repository. The icon is upstream
`xdg/icons/taisei-512.png`.
