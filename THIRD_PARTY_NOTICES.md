# Third-party notices

The PlayOS SDK bundle contains PlayOS SDK tooling (MIT License — see the
repository `LICENSE` and `NOTICE`) together with third-party components built by
the PlayOS Buildroot distribution. PlayOS-authored tooling and templates are
MIT-licensed; third-party components keep their own licenses (see the
`licenses/` directory in the exported SDK, `sdk/frameworks-src/cglm/LICENSE`,
and the Buildroot license reports).

- **raylib** 6.0 — Copyright (c) 2013-2026 Ramon Santamaria (@raysan5); zlib/libpng license
  (`licenses/raylib/LICENSE`).
- **SDL3** 3.4.20 — zlib license; SDL3 plus the bundled runtime closure:
  FreeType, libpng, libwebp/libsharpyuv, zstd, opus/opusfile/ogg, libunibreak, zlib
  (`licenses/SDL3/LICENSE.txt` and per-component license files where collected).
- **cglm** 0.9.7 — MIT license (`sdk/frameworks-src/cglm/LICENSE`, bundled as
  `licenses/cglm/LICENSE`).
- **PlayOS SDK `playos_sdl` bridge** (`sdk/frameworks-src/playos-sdl/`) — PlayOS
  MIT (SPDX MIT headers).
- **Ports** (`ports/taisei/`) — helper scripts/wrapper are PlayOS MIT; the
  pinned upstream Taisei Project (`v1.4.6`) is fetched at build time, not
  vendored; its upstream code is MIT and its assets carry CC-BY/PD/CC0
  notices per upstream `COPYING.txt`, which the built bundle includes. The
  tracked `ports/taisei/assets/icon.png` comes from the upstream project's
  icon assets (see upstream attribution).
- **Templates** (`templates/`) — PlayOS-authored MIT scaffolding; template
  `assets/` icons/sfx are PlayOS-generated (via `playos asset generate`) and
  MIT-licensed; generated game code/assets belong to the developer.
- **Toolchain / C library / graphics stack** — the musl toolchain (musl, GCC,
  binutils), Mesa, Wayland and Vulkan loader/RADV originate from the pinned
  Buildroot snapshot; their upstream licenses and source are identified by
  `source_commits.buildroot` in `sdk-manifest.json` and the Buildroot license
  reports (and `docs/licenses/PlayOS` in the SDK bundle carries the PlayOS
  license/notice files).
- Development-only npm packages under `tools/web/node_modules` or test tooling
  are not redistributed in the SDK bundle.

This notice is informational and does not replace the upstream license texts.
