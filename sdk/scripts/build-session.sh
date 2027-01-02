#!/bin/sh
# SPDX-License-Identifier: MIT
# build-session.sh — build a PlayOS game for the desktop-hosted session profile
# (Sprint 135).
#
# Native host compiler, the SDK's host session runtime payload (sdk/session:
# host libplayos with the evdev backend, host raylib PLATFORM_PLAYOS ES3/GL43,
# host SDL3 desktop framework). Same game source as the device profile; the game
# runs inside the nested playos-compositor hosted by `playos session`.
#
# Usage:
#   PLAYOS_SDK=/path/to/playos-sdk ./build-session.sh <source-dir> [build-dir] [cmake/meson-args...]
set -eu

SDK="${PLAYOS_SDK:?PLAYOS_SDK must point at the playos-sdk root}"
SRC="${1:?usage: build-session.sh <source-dir> [build-dir] [args...]}"
shift
BUILD="${1:-build-session}"
if [ "$#" -ge 1 ]; then shift; fi

SESSION="$SDK/session"
SDL3_DESKTOP="$SDK/frameworks/sdl3/desktop"

if [ ! -x "$SESSION/bin/playos-session" ] || [ ! -f "$SESSION/pkgconfig/playos.pc" ]; then
    echo "error: session runtime payload missing under $SESSION" >&2
    echo "Run playos-refdistro/scripts/build-host-session.sh (needs /opt/playos-deps)," >&2
    echo "or run export-sdk.sh with the host deps installed." >&2
    exit 1
fi

PC_PATH="$SESSION/pkgconfig"
[ -d "$SDL3_DESKTOP/pkgconfig" ] && PC_PATH="$PC_PATH:$SDL3_DESKTOP/pkgconfig"
export PKG_CONFIG_PATH="$PC_PATH${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
unset PKG_CONFIG_LIBDIR PKG_CONFIG_SYSROOT_DIR 2>/dev/null || true

if [ ! -f "$SRC/CMakeLists.txt" ] && [ -f "$SRC/meson.build" ]; then
    if ! command -v meson >/dev/null 2>&1; then
        echo "error: meson not found on PATH (need Meson >= 1.0 for the session Meson build)" >&2
        exit 1
    fi
    if ! pkg-config --exists sdl3 playos-sdl playos; then
        echo "error: session SDL3 prerequisites not found (sdl3/playos-sdl/playos)" >&2
        exit 1
    fi
    LDFLAGS="${LDFLAGS:-} -Wl,-rpath,$SESSION/lib"
    if [ -d "$SDL3_DESKTOP/lib" ]; then
        LDFLAGS="$LDFLAGS -Wl,-rpath,$SDL3_DESKTOP/lib"
    fi
    export LDFLAGS
    if [ -f "$BUILD/meson-private/coredata.dat" ]; then
        meson setup --reconfigure "$BUILD" "$SRC" "$@"
    else
        meson setup "$BUILD" "$SRC" "$@"
    fi
    meson compile -C "$BUILD"
    echo "==> Session build: $BUILD"
    BIN="$BUILD/bin/game"
    [ -x "$BIN" ] || BIN="$BUILD/game"
    if [ -x "$BIN" ]; then
        file "$BIN"
        echo "    (session ABI: glibc, host libplayos evdev, session runtime payload)"
    else
        echo "warning: no game binary found under $BUILD" >&2
    fi
    exit 0
fi

if [ -f "$SDK/share/wayland-protocols/stable/xdg-shell/xdg-shell.xml" ]; then
    set -- "$@" "-DWAYLAND_PROTOCOLS_DIR=$SDK/share/wayland-protocols"
fi
# PLAYOS_PROFILE=session sends the templates down the pkg-config raylib path;
# PLAYOS_PLATFORM_API_DIR points libplayos at the session payload (host evdev).
cmake -S "$SRC" -B "$BUILD" \
    -DCMAKE_BUILD_TYPE=Debug \
    -DPLAYOS_PROFILE=session \
    -DPLAYOS_PLATFORM_API_DIR="$SESSION" \
    -DPLAYOS_INCLUDE_DIR="$SESSION/include" \
    -DPLAYOS_LIB="$SESSION/lib/libplayos.so" \
    -DRAYLIB_DIR="$SESSION" \
    -DRAYLIB_INCLUDE_DIR="$SESSION/include" \
    -DRAYLIB_LIB="$SESSION/lib/libraylib.so" \
    -DCMAKE_BUILD_RPATH="$SESSION/lib" \
    -DCMAKE_INSTALL_RPATH="$SESSION/lib" \
    "$@"
cmake --build "$BUILD"

echo "==> Session build: $BUILD"
BIN="$BUILD/bin/game"
[ -x "$BIN" ] || BIN="$BUILD/game"
if [ -x "$BIN" ]; then
    file "$BIN"
    echo "    (session ABI: glibc, host libplayos evdev, session runtime payload)"
else
    echo "warning: no game binary found under $BUILD" >&2
fi
