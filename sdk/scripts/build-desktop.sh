#!/bin/sh
# SPDX-License-Identifier: MIT
# build-desktop.sh — build a PlayOS game for the desktop profile.
#
# Native host compiler, the SDK's host libplayos shim and (when present) the host
# raylib / SDL3 frameworks; graphics projects link the host's system EGL/GLES/GL/
# Vulkan/Wayland dev libraries. CMake projects use CMake; Meson projects use a
# native Meson setup (sdl3-game desktop, Sprint 129). Same game source as the
# device profile; see playos-spec/src/sdk-desktop-shim.md.
#
# Usage:
#   PLAYOS_SDK=/path/to/playos-sdk ./build-desktop.sh <source-dir> [build-dir] [cmake/meson-args...]
set -eu

SDK="${PLAYOS_SDK:?PLAYOS_SDK must point at the playos-sdk root}"
SRC="${1:?usage: build-desktop.sh <source-dir> [build-dir] [cmake-args...]}"
shift
BUILD="${1:-build-desktop}"
if [ "$#" -ge 1 ]; then shift; fi

# The desktop profile needs no cross toolchain: the host compiler builds it.
DESKTOP="$SDK/desktop"

if [ ! -f "$DESKTOP/install/lib/libplayos.so" ]; then
    echo "error: desktop libplayos shim missing under $DESKTOP/install" >&2
    echo "Run refdistro scripts/export-sdk.sh first (it builds the shim)." >&2
    exit 1
fi

if [ ! -f "$SRC/CMakeLists.txt" ] && [ -f "$SRC/meson.build" ]; then
    if ! command -v meson >/dev/null 2>&1; then
        echo "error: meson not found on PATH (need Meson >= 1.0 for the desktop Meson build)" >&2
        exit 1
    fi
    SDL3_DESKTOP="$SDK/frameworks/sdl3/desktop"
    if [ -d "$SDL3_DESKTOP/pkgconfig" ] && [ -d "$DESKTOP/install/pkgconfig" ]; then
        PKG_CONFIG_PATH="$SDL3_DESKTOP/pkgconfig:$DESKTOP/install/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
        export PKG_CONFIG_PATH
        unset PKG_CONFIG_LIBDIR PKG_CONFIG_SYSROOT_DIR 2>/dev/null || true
    fi
    if ! pkg-config --exists sdl3 playos-sdl playos; then
        echo "error: desktop SDL3 prerequisites not found (sdl3/playos-sdl/playos)" >&2
        echo "Run playos-refdistro/scripts/export-sdk.sh (host SDL3 desktop framework) or" >&2
        echo "install host sdl3 + playos-sdl pkg-config files." >&2
        exit 1
    fi
    RPATH_FLAGS="-Wl,-rpath,$DESKTOP/install/lib"
    if [ -d "$SDL3_DESKTOP/lib" ]; then
        RPATH_FLAGS="$RPATH_FLAGS -Wl,-rpath,$SDL3_DESKTOP/lib"
    fi
    LDFLAGS="${LDFLAGS:-} $RPATH_FLAGS"
    export LDFLAGS
    if [ -f "$BUILD/meson-private/coredata.dat" ]; then
        meson setup --reconfigure "$BUILD" "$SRC" "$@"
    else
        meson setup "$BUILD" "$SRC" "$@"
    fi
    meson compile -C "$BUILD"
    echo "==> Desktop build: $BUILD"
    BIN="$BUILD/bin/game"
    [ -x "$BIN" ] || BIN="$BUILD/game"
    if [ -x "$BIN" ]; then
        file "$BIN"
        echo "    (desktop ABI: glibc, against the SDK's libplayos shim and host graphics libs)"
    else
        echo "warning: no game binary found under $BUILD" >&2
    fi
    exit 0
fi

# Never expose the musl SDK pkg-config/lib dirs to the host link.
RPATH="$DESKTOP/install/lib"
if [ -f "$SDK/share/wayland-protocols/stable/xdg-shell/xdg-shell.xml" ]; then
    set -- "$@" "-DWAYLAND_PROTOCOLS_DIR=$SDK/share/wayland-protocols"
fi
if [ -f "$SDK/frameworks/raylib/desktop/lib/libraylib.so" ]; then
    RAYLIB_DESKTOP="$SDK/frameworks/raylib/desktop"
    RPATH="$RPATH;$RAYLIB_DESKTOP/lib"
    set -- "$@" "-DRAYLIB_DIR=$RAYLIB_DESKTOP"
fi

cmake -S "$SRC" -B "$BUILD" \
    -DCMAKE_BUILD_TYPE=Debug \
    -DPLAYOS_PROFILE=desktop \
    -DPLAYOS_PLATFORM_API_DIR="$DESKTOP" \
    -DCMAKE_BUILD_RPATH="$RPATH" \
    -DCMAKE_INSTALL_RPATH="$RPATH" \
    "$@"
cmake --build "$BUILD"

echo "==> Desktop build: $BUILD"
BIN="$BUILD/bin/game"
[ -x "$BIN" ] || BIN="$BUILD/game"
if [ -x "$BIN" ]; then
    file "$BIN"
    echo "    (desktop ABI: glibc, against the SDK's libplayos shim and host graphics libs)"
else
    echo "warning: no game binary found under $BUILD" >&2
fi
