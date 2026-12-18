#!/bin/sh
# smoke.sh — verify a refreshed SDK by building the reference and raw samples.
#
# Usage:
#   PLAYOS_SDK=/path/to/sdk scripts/smoke.sh [sample-dir] [work-dir]
#
# Checks:
#   1. isolated core pkg-config resolution + SDK-relative prefixes/pkgdatadir
#      plus framework pkg-config (ES3 raylib-playos and GL43 raylib-playos-gl43)
#   2. sdk-reference (or the given sample) device (musl) + desktop (host)
#   3. Sprint 56 raw WSI samples: gl-wsi-demo and vulkan-wsi-demo device builds
#      (musl, no libraylib NEEDED) and gl-wsi-demo desktop build (no SDK raylib)
#   4. starter templates via validate-templates.sh (gl-wsi/vulkan-wsi/raylib-game)
set -eu

SDK="${PLAYOS_SDK:?PLAYOS_SDK must point at the playos-sdk root}"
HERE="$(cd "$(dirname "$0")" && pwd)"
SAMPLES="${PLAYOS_SAMPLES_DIR:-$(cd "$SDK/../.." && pwd)/playos-samples}"
SAMPLE="${1:-$SAMPLES/sdk-reference}"
WORK="${2:-$(mktemp -d)}"

[ -d "$SAMPLE" ] || { echo "error: sample not found: $SAMPLE" >&2; exit 1; }
mkdir -p "$WORK"

fail() { echo "smoke FAIL: $*" >&2; exit 1; }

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

# ── 4. starter templates ─────────────────────────────────────────────────────
TEMPLATES_DIR="${PLAYOS_TEMPLATES_DIR:-$SDK/../templates}"
[ -d "$TEMPLATES_DIR" ] || fail "templates directory missing: $TEMPLATES_DIR (set PLAYOS_TEMPLATES_DIR)"
"$HERE/validate-templates.sh" "$TEMPLATES_DIR" "$WORK/templates"

echo "smoke: ok ($DEV_BIN, $DESK_BIN, $GL_DEV_BIN, $VK_DEV_BIN, $GL_DESK_BIN, templates)"

