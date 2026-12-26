# Third-party notices

The PlayOS SDK bundle contains the PlayOS SDK tooling and a set of third-party components
built by the PlayOS Buildroot distribution. The required license files shipped in the
bundle are under `licenses/` (raylib, SDL3, cglm), with additional closure license files
collected where available:

- **raylib** 6.0 — Copyright (c) 2013-2026 Ramon Santamaria (@raysan5); zlib/libpng license
  (`licenses/raylib/LICENSE`).
- **SDL3** 3.4.20 — zlib license; SDL3 plus the bundled runtime closure:
  FreeType, libpng, libwebp/libsharpyuv, zstd, opus/opusfile/ogg, libunibreak, zlib
  (`licenses/SDL3/LICENSE.txt` and per-component license files where collected).
- **cglm** 0.9.7 — MIT license (`licenses/cglm/LICENSE`).
- **Toolchain / C library / graphics stack** — the musl toolchain (musl, GCC, binutils),
  Mesa, Wayland and Vulkan loader/RADV originate from the pinned Buildroot snapshot; their
  upstream licenses and source are identified by `source_commits.buildroot` in
  `sdk-manifest.json` and the Buildroot license reports.

PlayOS itself is licensed by the PlayOS Foundation; see the project site and repository
licenses for details. This notice is informational and does not replace the upstream
license texts.
