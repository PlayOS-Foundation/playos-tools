#!/bin/sh
# SPDX-License-Identifier: MIT
# smoke.sh — verify a refreshed SDK by building the reference and raw samples.
#
# Usage:
#   PLAYOS_SDK=/path/to/sdk scripts/smoke.sh [sample-dir] [work-dir]
#
# Checks:
#   0. playos_sdl pure-logic host tests (no SDL3/libplayos link)
#   1. isolated core pkg-config resolution + SDK-relative prefixes/pkgdatadir
#      plus framework pkg-config (ES3 raylib-playos and GL43 raylib-playos-gl43)
#      and the SDL3 framework closure (sdl3 + deps + cglm + playos-sdl) +
#      compile/link smoke
#   1b. toolchain LTO: bfd-plugins plugin present, ar archives LTO objects
#      without "plugin needed", gcc links the LTO archive (musl)
#   2. sdk-reference (or the given sample) device (musl) + desktop (host)
#   3. Sprint 56 raw WSI samples: gl-wsi-demo and vulkan-wsi-demo device builds
#      (musl, no libraylib NEEDED) and gl-wsi-demo desktop build (no SDK raylib)
#   4. starter templates via validate-templates.sh (gl-wsi/vulkan-wsi/raylib-game/raylib-2d-starter/sdl3-game)
set -eu

SDK="${PLAYOS_SDK:?PLAYOS_SDK must point at the playos-sdk root}"
HERE="$(cd "$(dirname "$0")" && pwd)"
if [ -n "${PLAYOS_SAMPLES_DIR:-}" ]; then
    SAMPLES="$PLAYOS_SAMPLES_DIR"
elif [ -d "$SDK/../samples" ]; then
    SAMPLES="$(cd "$SDK/../samples" && pwd)"
else
    SAMPLES="$(cd "$SDK/../.." && pwd)/playos-samples"
fi
SAMPLE="${1:-$SAMPLES/sdk-reference}"
WORK="${2:-$(mktemp -d)}"

[ -d "$SAMPLE" ] || { echo "error: sample not found: $SAMPLE" >&2; exit 1; }
mkdir -p "$WORK"

fail() { echo "smoke FAIL: $*" >&2; exit 1; }

# ── 0. playos_sdl pure-logic host tests (no SDL3/libplayos link) ──────────────
"$HERE/test-playos-sdl.sh" "$WORK/hosttest"

# ── 1. pkg-config isolation checks ────────────────────────────────────────────
PC_ENV_LIBDIR="$SDK/pkgconfig"
for pc in playos egl glesv2 gl vulkan wayland-client wayland-egl alsa wayland-protocols; do
    PKG_CONFIG_LIBDIR="$PC_ENV_LIBDIR" PKG_CONFIG_PATH= PKG_CONFIG_SYSROOT_DIR= \
        pkg-config --exists "$pc" || fail "pkg-config cannot resolve core package '$pc'"
done
SDK_REAL=$(cd "$SDK" && pwd)
for pc in playos egl glesv2 gl vulkan wayland-client wayland-egl alsa wayland-protocols; do
    prefix=$(PKG_CONFIG_LIBDIR="$PC_ENV_LIBDIR" PKG_CONFIG_PATH= PKG_CONFIG_SYSROOT_DIR= \
        pkg-config --variable=prefix "$pc")
    exp_prefix=$(cd "$prefix" 2>/dev/null && pwd || true)
    [ "$exp_prefix" = "$SDK_REAL" ] \
        || fail "$pc.pc prefix resolves to '$prefix' (expected '$SDK_REAL')"
done
pkgdatadir=$(PKG_CONFIG_LIBDIR="$PC_ENV_LIBDIR" PKG_CONFIG_PATH= PKG_CONFIG_SYSROOT_DIR= \
    pkg-config --variable=pkgdatadir wayland-protocols)
[ -f "$pkgdatadir/stable/xdg-shell/xdg-shell.xml" ] \
    || fail "wayland-protocols pkgdatadir lacks xdg-shell.xml: $pkgdatadir"
if PKG_CONFIG_LIBDIR="$PC_ENV_LIBDIR" PKG_CONFIG_PATH= PKG_CONFIG_SYSROOT_DIR= \
    pkg-config --libs playos | grep -q 'raylib'; then
    fail "playos.pc still pulls in raylib"
fi
[ ! -e "$SDK/pkgconfig/raylib-playos.pc" ] \
    || fail "raylib-playos.pc must live under frameworks/raylib/pkgconfig, not core"

# Framework pkg-config: ES3 (default) and GL43 variants must both resolve.
FRAMEWORK_PCDIR="$SDK/frameworks/raylib/pkgconfig"
if [ -d "$FRAMEWORK_PCDIR" ]; then
    for pc in raylib-playos raylib-playos-gl43; do
        PKG_CONFIG_LIBDIR= PKG_CONFIG_PATH="$FRAMEWORK_PCDIR" PKG_CONFIG_SYSROOT_DIR= \
            pkg-config --exists "$pc" || fail "pkg-config cannot resolve framework package '$pc'"
    done
    FW_PREFIX=$(PKG_CONFIG_LIBDIR= PKG_CONFIG_PATH="$FRAMEWORK_PCDIR" PKG_CONFIG_SYSROOT_DIR= \
        pkg-config --variable=prefix raylib-playos-gl43)
    FW_PREFIX_REAL=$(cd "$FW_PREFIX" 2>/dev/null && pwd || true)
    FW_ROOT_REAL=$(cd "$SDK/frameworks/raylib" && pwd)
    [ "$FW_PREFIX_REAL" = "$FW_ROOT_REAL" ] \
        || fail "raylib-playos-gl43.pc prefix resolves to '$FW_PREFIX'"
    ES3_LIBS=$(PKG_CONFIG_LIBDIR= PKG_CONFIG_PATH="$FRAMEWORK_PCDIR" PKG_CONFIG_SYSROOT_DIR= \
        pkg-config --libs raylib-playos)
    GL43_LIBS=$(PKG_CONFIG_LIBDIR= PKG_CONFIG_PATH="$FRAMEWORK_PCDIR" PKG_CONFIG_SYSROOT_DIR= \
        pkg-config --libs raylib-playos-gl43)
    GL43_CFLAGS=$(PKG_CONFIG_LIBDIR= PKG_CONFIG_PATH="$FRAMEWORK_PCDIR" PKG_CONFIG_SYSROOT_DIR= \
        pkg-config --cflags raylib-playos-gl43)
    printf '%s' "$ES3_LIBS" | grep -q -- '-lraylib' \
        || fail "raylib-playos.pc libs missing -lraylib: $ES3_LIBS"
    if printf '%s' "$ES3_LIBS" | grep -q -- '-lraylib-gl43'; then
        fail "raylib-playos.pc must stay ES3 (-lraylib)"
    fi
    printf '%s' "$GL43_LIBS" | grep -q -- '-lraylib-gl43' \
        || fail "raylib-playos-gl43.pc libs missing -lraylib-gl43: $GL43_LIBS"
    printf '%s' "$GL43_CFLAGS" | grep -q -- '-DGRAPHICS_API_OPENGL_43' \
        || fail "raylib-playos-gl43.pc cflags missing -DGRAPHICS_API_OPENGL_43: $GL43_CFLAGS"
    [ -e "$SDK/frameworks/raylib/lib/libraylib-gl43.so" ] \
        || fail "libraylib-gl43.so missing under SDK framework"
    [ -e "$SDK/frameworks/raylib/lib/libraylib.so" ] \
        || fail "libraylib.so missing under SDK framework"
    echo "smoke: framework pkg-config ok"
else
    fail "SDK raylib framework missing: $SDK/frameworks/raylib"
fi
echo "smoke: pkg-config ok"

# SDL3 framework (S105): full closure pcs, framework prefix, no host paths.
SDL_FW="$SDK/frameworks/sdl3"
SDL_PCDIR="$SDL_FW/pkgconfig"
[ -d "$SDL_PCDIR" ] || fail "SDK SDL3 framework missing: $SDL_FW"
SDL_FW_REAL=$(cd "$SDL_FW" && pwd)
SDL_PCS="sdl3 freetype2 libpng16 libpng libwebp libsharpyuv libzstd opus opusfile ogg libunibreak zlib cglm playos-sdl"
for pc in $SDL_PCS; do
    PKG_CONFIG_LIBDIR="$SDK/pkgconfig" PKG_CONFIG_PATH="$SDL_PCDIR" PKG_CONFIG_SYSROOT_DIR= \
        pkg-config --exists "$pc" || fail "pkg-config cannot resolve SDL framework package '$pc'"
    CFG=$(PKG_CONFIG_LIBDIR="$SDK/pkgconfig" PKG_CONFIG_PATH="$SDL_PCDIR" PKG_CONFIG_SYSROOT_DIR= \
        pkg-config --cflags --libs "$pc")
    case "$CFG" in
        *"/usr"*) fail "$pc.pc leaks a host /usr path: $CFG" ;;
    esac
done
for pc in sdl3 cglm freetype2 libunibreak playos-sdl; do
    FW_PREFIX=$(PKG_CONFIG_LIBDIR="$SDK/pkgconfig" PKG_CONFIG_PATH="$SDL_PCDIR" PKG_CONFIG_SYSROOT_DIR= \
        pkg-config --variable=prefix "$pc")
    FW_PREFIX_REAL=$(cd "$FW_PREFIX" 2>/dev/null && pwd || true)
    [ "$FW_PREFIX_REAL" = "$SDL_FW_REAL" ] \
        || fail "$pc.pc prefix resolves to '$FW_PREFIX' (expected '$SDL_FW_REAL')"
done
[ "$(PKG_CONFIG_LIBDIR="$SDK/pkgconfig" PKG_CONFIG_PATH="$SDL_PCDIR" PKG_CONFIG_SYSROOT_DIR= \
    pkg-config --modversion sdl3)" = "3.4.20" ] || fail "sdl3.pc version is not 3.4.20"
[ "$(PKG_CONFIG_LIBDIR="$SDK/pkgconfig" PKG_CONFIG_PATH="$SDL_PCDIR" PKG_CONFIG_SYSROOT_DIR= \
    pkg-config --modversion cglm)" = "0.9.7" ] || fail "cglm.pc version is not 0.9.7"
[ ! -e "$SDK/pkgconfig/sdl3.pc" ] \
    || fail "sdl3.pc must live under frameworks/sdl3/pkgconfig, not core"
[ ! -e "$SDL_FW/lib/libSDL3.a" ] || fail "static libSDL3.a must not be exported"
[ -f "$SDL_FW/lib/libplayos_sdl.a" ] || fail "static libplayos_sdl.a missing from SDL framework"
[ -f "$SDL_FW/include/playos_sdl/playos_sdl.h" ] || fail "playos_sdl/playos_sdl.h missing"
[ ! -e "$SDL_FW/lib/libplayos_sdl.so" ] || fail "playos_sdl must be static (no .so)"
PLAYOS_SDL_LIBS=$(PKG_CONFIG_LIBDIR="$SDK/pkgconfig" PKG_CONFIG_PATH="$SDL_PCDIR" \
    PKG_CONFIG_SYSROOT_DIR= pkg-config --libs playos-sdl)
case "$PLAYOS_SDL_LIBS" in
    *"-lplayos_sdl"*"-lSDL3"*"-lplayos"*) ;;
    *) fail "playos-sdl.pc libs order is not -lplayos_sdl -lSDL3 -lplayos: $PLAYOS_SDL_LIBS" ;;
esac
if PKG_CONFIG_LIBDIR="$SDK/pkgconfig" PKG_CONFIG_PATH= PKG_CONFIG_SYSROOT_DIR= \
    pkg-config --libs playos | grep -qi 'sdl'; then
    fail "playos.pc still pulls in SDL"
fi
cat > "$WORK/sdl3-framework-smoke.c" <<'EOF'
#include <SDL3/SDL.h>
#include <ft2build.h>
#include FT_FREETYPE_H
#include <png.h>
#include <webp/decode.h>
#include <zstd.h>
#include <opusfile.h>
#include <linebreak.h>
#include <zlib.h>
#include <cglm/cglm.h>
int main(void)
{
    FT_Library ft;
    const char *zv = zlibVersion();
    mat4 m;
    if (!zv || !*zv) return 1;
    if (FT_Init_FreeType(&ft) != 0) return 1;
    FT_Done_FreeType(ft);
    if (png_access_version_number() == 0) return 1;
    if (WebPGetDecoderVersion() == 0) return 1;
    if (ZSTD_versionNumber() == 0) return 1;
    if (SDL_GetVersion() <= 0) return 1;
    glm_mat4_identity(m);
    (void)m;
    return 0;
}
EOF
SDL_CFLAGS=$(PKG_CONFIG_LIBDIR="$SDK/pkgconfig" PKG_CONFIG_PATH="$SDL_PCDIR" PKG_CONFIG_SYSROOT_DIR= \
    pkg-config --cflags sdl3 freetype2 libpng16 libwebp libzstd opusfile libunibreak zlib cglm)
SDL_LIBS=$(PKG_CONFIG_LIBDIR="$SDK/pkgconfig" PKG_CONFIG_PATH="$SDL_PCDIR" PKG_CONFIG_SYSROOT_DIR= \
    pkg-config --libs sdl3 freetype2 libpng16 libwebp libzstd opusfile libunibreak zlib cglm)
# shellcheck disable=SC2086
"$SDK/toolchain/bin/x86_64-buildroot-linux-musl-gcc" \
    -o "$WORK/sdl3-framework-smoke" "$WORK/sdl3-framework-smoke.c" $SDL_CFLAGS $SDL_LIBS
file "$WORK/sdl3-framework-smoke" | grep -q 'ld-musl' \
    || fail "SDL3 framework compile/link smoke is not musl-linked"
echo "smoke: SDL3 framework pkg-config + compile/link ok"

# Host desktop SDL3 framework + host playos_sdl bridge (Sprint 129)
SDL_DESKTOP="$SDL_FW/desktop"
if [ -f "$SDL_DESKTOP/pkgconfig/sdl3.pc" ] && [ -f "$SDL_DESKTOP/lib/libplayos_sdl.a" ] \
   && [ -f "$SDK/desktop/install/pkgconfig/playos.pc" ]; then
    PKG_CONFIG_LIBDIR="$SDL_DESKTOP/pkgconfig:$SDK/desktop/install/pkgconfig" \
    PKG_CONFIG_PATH= PKG_CONFIG_SYSROOT_DIR= \
        pkg-config --exists sdl3 playos-sdl playos \
        || fail "desktop SDL3 pkg-config cannot resolve sdl3/playos-sdl/playos"
    echo "smoke: desktop SDL3 framework pkg-config ok"
else
    fail "desktop SDL3 framework missing under $SDL_DESKTOP (re-run export-sdk.sh)"
fi

# ── 1b. toolchain LTO plugin ──────────────────────────────────────────────────
LTO_W="$WORK/lto"
mkdir -p "$LTO_W"
[ -e "$SDK/toolchain/lib/bfd-plugins/liblto_plugin.so" ] \
    || fail "SDK LTO plugin missing at toolchain/lib/bfd-plugins/liblto_plugin.so"
printf 'int playos_lto_probe(void) { return 0; }\n' > "$LTO_W/probe.c"
printf 'int playos_lto_probe(void); int main(void) { return playos_lto_probe(); }\n' > "$LTO_W/main.c"
"$SDK/toolchain/bin/x86_64-buildroot-linux-musl-gcc" -flto -c "$LTO_W/probe.c" -o "$LTO_W/probe.o" \
    || fail "LTO probe compile failed"
"$SDK/toolchain/bin/x86_64-buildroot-linux-musl-ar" rcs "$LTO_W/libprobe.a" "$LTO_W/probe.o" \
    2>"$LTO_W/ar.err" || fail "ar failed to archive an LTO object"
if grep -q "plugin needed" "$LTO_W/ar.err"; then
    fail "SDK ar did not load the LTO plugin: $(cat "$LTO_W/ar.err")"
fi
"$SDK/toolchain/bin/x86_64-buildroot-linux-musl-gcc" -flto "$LTO_W/main.c" "$LTO_W/libprobe.a" \
    -o "$LTO_W/probe" || fail "gcc failed to link an LTO archive"
file "$LTO_W/probe" | grep -q 'ld-musl' || fail "LTO probe is not musl-linked"
echo "smoke: toolchain LTO ar plugin ok"

# ── 2. reference sample, device + desktop ────────────────────────────────────
"$HERE/build-device.sh" "$SAMPLE" "$WORK/device"
"$HERE/build-desktop.sh" "$SAMPLE" "$WORK/desktop"

DEV_BIN="$WORK/device/bin/game"
[ -x "$DEV_BIN" ] || DEV_BIN="$WORK/device/game"
DESK_BIN="$WORK/desktop/bin/game"
[ -x "$DESK_BIN" ] || DESK_BIN="$WORK/desktop/game"

file "$DEV_BIN" | grep -q 'ld-musl' \
    || fail "device binary is not musl-linked: $DEV_BIN"
file "$DESK_BIN" | grep -q 'GNU/Linux' \
    || fail "desktop binary is not host-linked: $DESK_BIN"

# ── 3. raw (non-raylib) WSI samples ──────────────────────────────────────────
for raw in gl-wsi-demo vulkan-wsi-demo; do
    [ -f "$SAMPLES/$raw/CMakeLists.txt" ] \
        || fail "raw sample missing: $SAMPLES/$raw (set PLAYOS_SAMPLES_DIR)"
done

RAW_GL="$SAMPLES/gl-wsi-demo"
RAW_VK="$SAMPLES/vulkan-wsi-demo"

"$HERE/build-device.sh" "$RAW_GL" "$WORK/gl-device"
GL_DEV_BIN="$WORK/gl-device/bin/game"
[ -x "$GL_DEV_BIN" ] || GL_DEV_BIN="$WORK/gl-device/game"
file "$GL_DEV_BIN" | grep -q 'ld-musl' \
    || fail "gl-wsi-demo device binary is not musl-linked: $GL_DEV_BIN"
NEEDED_GL=$(readelf -d "$GL_DEV_BIN")
if printf '%s' "$NEEDED_GL" | grep -q 'libraylib'; then
    fail "gl-wsi-demo device binary links libraylib"
fi
for lib in libEGL libGLESv2 libwayland-client libwayland-egl libplayos; do
    printf '%s' "$NEEDED_GL" | grep -q "\[$lib" \
        || fail "gl-wsi-demo device binary missing NEEDED $lib"
done

"$HERE/build-device.sh" "$RAW_VK" "$WORK/vk-device"
VK_DEV_BIN="$WORK/vk-device/bin/game"
[ -x "$VK_DEV_BIN" ] || VK_DEV_BIN="$WORK/vk-device/game"
file "$VK_DEV_BIN" | grep -q 'ld-musl' \
    || fail "vulkan-wsi-demo device binary is not musl-linked: $VK_DEV_BIN"
NEEDED_VK=$(readelf -d "$VK_DEV_BIN")
if printf '%s' "$NEEDED_VK" | grep -q 'libraylib'; then
    fail "vulkan-wsi-demo device binary links libraylib"
fi
for lib in libvulkan libwayland-client libplayos; do
    printf '%s' "$NEEDED_VK" | grep -q "\[$lib" \
        || fail "vulkan-wsi-demo device binary missing NEEDED $lib"
done

"$HERE/build-desktop.sh" "$RAW_GL" "$WORK/gl-desktop"
GL_DESK_BIN="$WORK/gl-desktop/bin/game"
[ -x "$GL_DESK_BIN" ] || GL_DESK_BIN="$WORK/gl-desktop/game"
file "$GL_DESK_BIN" | grep -q 'GNU/Linux' \
    || fail "gl-wsi-demo desktop binary is not host-linked: $GL_DESK_BIN"
if readelf -d "$GL_DESK_BIN" | grep -q 'libraylib'; then
    fail "gl-wsi-demo desktop binary links SDK raylib"
fi

# ── 3b. Sprint 135: session profile (host PlayOS-UI runtime), when the payload exists ──
if [ -x "$SDK/session/bin/playos-session" ] && [ -f "$SDK/session/pkgconfig/raylib-playos.pc" ]; then
    "$HERE/build-session.sh" "$SAMPLE" "$WORK/session"
    SES_BIN="$WORK/session/bin/game"
    [ -x "$SES_BIN" ] || SES_BIN="$WORK/session/game"
    [ -x "$SES_BIN" ] || fail "session binary missing under $WORK/session"
    if file "$SES_BIN" | grep -q 'ld-musl'; then
        fail "session binary is unexpectedly musl-linked: $SES_BIN"
    fi
    file "$SES_BIN" | grep -q 'GNU/Linux' || fail "session binary is not host-linked: $SES_BIN"
    readelf -d "$SES_BIN" | grep -q '\[libplayos.so' \
        || fail "session binary missing NEEDED libplayos.so"
    echo "smoke: session profile ok ($SES_BIN)"
    SESSION_NOTE=", session"
else
    echo "smoke: PARKED session profile build (SDK session payload missing: run playos-refdistro/scripts/build-host-session.sh)" >&2
    SESSION_NOTE=", session parked"
fi

# ── 4. starter templates ─────────────────────────────────────────────────────
TEMPLATES_DIR="${PLAYOS_TEMPLATES_DIR:-$SDK/../templates}"
[ -d "$TEMPLATES_DIR" ] || fail "templates directory missing: $TEMPLATES_DIR (set PLAYOS_TEMPLATES_DIR)"
"$HERE/validate-templates.sh" "$TEMPLATES_DIR" "$WORK/templates"
"$HERE/check-ffi-starters.sh"

# ── 5. C++11 public-header compile/link/run (Sprint 95) ───────────────────────
"$HERE/check-cpp-headers.sh" "$WORK/cpp-headers"

echo "smoke: ok ($DEV_BIN, $DESK_BIN, $GL_DEV_BIN, $VK_DEV_BIN, $GL_DESK_BIN, sdl3-framework-smoke, templates, cpp-headers)$SESSION_NOTE"

