#!/bin/sh
# SPDX-License-Identifier: MIT
# build-device.sh — build a PlayOS game for the device profile (musl).
#
# Usage:
#   PLAYOS_SDK=/path/to/sdk ./build-device.sh <source-dir> [build-dir] [build-args...]
#
# Build system: CMake if <source-dir>/CMakeLists.txt exists, else Meson if
# <source-dir>/meson.build exists (Sprint 105; cross file generated from
# $SDK/meson/playos-cross.ini.in). CMake-only -D flags are never passed to Meson.
set -eu

SDK="${PLAYOS_SDK:?PLAYOS_SDK must point at the playos-sdk root}"
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/lib-meson-device.sh"
SRC="${1:?usage: build-device.sh <source-dir> [build-dir] [cmake-args...]}"
shift
BUILD="${1:-build-device}"
if [ "$#" -ge 1 ]; then shift; fi

if [ ! -f "$SDK/toolchain/bin/x86_64-buildroot-linux-musl-gcc" ]; then
    echo "error: SDK toolchain not found under $SDK/toolchain" >&2
    echo "Run refdistro scripts/export-sdk.sh first." >&2
    exit 1
fi

# Isolate device pkg-config from the host: core SDK pcs plus any framework pcs.
export PKG_CONFIG_LIBDIR="$SDK/pkgconfig"
PKG_CONFIG_PATH=""
for pc in "$SDK"/frameworks/*/pkgconfig; do
    [ -d "$pc" ] && PKG_CONFIG_PATH="${PKG_CONFIG_PATH:+$PKG_CONFIG_PATH:}$pc"
done
export PKG_CONFIG_PATH
unset PKG_CONFIG_SYSROOT_DIR 2>/dev/null || true

if [ ! -f "$SRC/CMakeLists.txt" ] && [ -f "$SRC/meson.build" ]; then
    # Meson project (S105): cross file template resolved into the build dir.
    playos_meson_device_build "$SDK" "$SRC" "$BUILD" "$@"
else
    if [ -f "$SDK/share/wayland-protocols/stable/xdg-shell/xdg-shell.xml" ]; then
        set -- "$@" "-DWAYLAND_PROTOCOLS_DIR=$SDK/share/wayland-protocols"
    fi
    if [ -d "$SDK/frameworks/raylib" ]; then
        set -- "$@" "-DRAYLIB_DIR=$SDK/frameworks/raylib"
    fi

    cmake -S "$SRC" -B "$BUILD" \
        -DCMAKE_TOOLCHAIN_FILE="$SDK/cmake/playos-toolchain.cmake" \
        -DCMAKE_BUILD_TYPE=Release \
        -DPLAYOS_PLATFORM_API_DIR="$SDK" \
        "$@"
    cmake --build "$BUILD"
fi

echo "==> Device build: $BUILD"
# Samples put the binary in bin/ (RUNTIME_OUTPUT_DIRECTORY); older ones in the
# build root. S14.5-style verification: report the device ABI, since a glibc-linked
# binary would be silently unusable on the device.
BIN="$BUILD/bin/game"
[ -x "$BIN" ] || BIN="$BUILD/game"
if [ -x "$BIN" ]; then
    file "$BIN"
    echo "    (device ABI: the interpreter must be ld-musl-x86_64.so.1)"
else
    echo "warning: no game binary found under $BUILD" >&2
fi
