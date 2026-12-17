#!/bin/sh
# build-desktop.sh — build a PlayOS game for the desktop profile.
#
# Native host compiler, the SDK's host libplayos shim and (when present) the host
# raylib framework; graphics projects link the host's system EGL/GLES/GL/Vulkan/
# Wayland dev libraries. Same game source as the device profile; see
# playos-spec/src/sdk-desktop-shim.md.
#
# Usage:
#   PLAYOS_SDK=/path/to/playos-sdk ./build-desktop.sh <source-dir> [build-dir] [cmake-args...]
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
