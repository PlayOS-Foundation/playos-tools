#!/bin/sh
# SPDX-License-Identifier: MIT
# check-ffi-starters.sh — compile-check the rust-game / zig-game FFI starters (S129).
#
# Usage: PLAYOS_SDK=/path/to/sdk scripts/check-ffi-starters.sh
#
# Compiles the Rust/Zig starters where external toolchains (cargo, zig) and an
# exported SDK exist; otherwise prints explicit PARKED lines and exits 0.
# Rust/Zig toolchains are external prerequisites and are never bundled.
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
SDK="${PLAYOS_SDK:-$(cd "$HERE/.." && pwd)}"
export PLAYOS_SDK="$SDK"
TEMPLATES="${PLAYOS_TEMPLATES_DIR:-$SDK/../templates}"
[ -d "$TEMPLATES/rust-game" ] || { echo "error: rust-game template missing under $TEMPLATES" >&2; exit 1; }
[ -d "$TEMPLATES/zig-game" ] || { echo "error: zig-game template missing under $TEMPLATES" >&2; exit 1; }

sdk_ready=0
if [ -f "$SDK/include/playos/playos.h" ] || [ -f "$SDK/desktop/install/include/playos/playos.h" ]; then
    sdk_ready=1
fi
if [ "$sdk_ready" -ne 1 ]; then
    echo "PARKED rust-game: SDK headers not exported (PLAYOS_SDK=$SDK; run export-sdk.sh)"
    echo "PARKED zig-game: SDK headers not exported (PLAYOS_SDK=$SDK; run export-sdk.sh)"
    echo "ffi-starters: checked=0 parked=2"
    exit 0
fi

checked=0
parked=0

if command -v cargo >/dev/null 2>&1 && cargo --version >/dev/null 2>&1; then
    echo "rust-game: cargo check"
    if ! (cd "$SDK" && cargo check --offline --manifest-path "$TEMPLATES/rust-game/Cargo.toml") >/dev/null 2>&1; then
        echo "rust-game: cargo check FAILED (see cargo output; ensure PLAYOS_SDK is exported)" >&2
        (cd "$SDK" && cargo check --offline --manifest-path "$TEMPLATES/rust-game/Cargo.toml") >&2 || true
        exit 1
    fi
    echo "rust-game: ok (cargo check)"
    checked=$((checked + 1))
elif command -v cargo >/dev/null 2>&1; then
    echo "PARKED rust-game: cargo installed but not usable (configure a default rustup toolchain: rustup default stable)"
    parked=$((parked + 1))
else
    echo "PARKED rust-game: cargo not found (install Rust + x86_64-unknown-linux-musl target)"
    parked=$((parked + 1))
fi

if command -v zig >/dev/null 2>&1 && zig version >/dev/null 2>&1; then
    if [ ! -f "$SDK/desktop/install/lib/libplayos.so" ] || [ ! -f "$SDK/frameworks/sdl3/desktop/pkgconfig/sdl3.pc" ]; then
        echo "PARKED zig-game: SDK desktop SDL3/libplayos shim not exported (run export-sdk.sh)"
        parked=$((parked + 1))
    else
        echo "zig-game: zig build (desktop check)"
        if ! (cd "$TEMPLATES/zig-game" && PLAYOS_PROFILE=desktop zig build -Doptimize=Debug) >/dev/null 2>&1; then
            echo "zig-game: zig build FAILED (see zig output; ensure PLAYOS_SDK is exported)" >&2
            (cd "$TEMPLATES/zig-game" && PLAYOS_PROFILE=desktop zig build -Doptimize=Debug) >&2 || true
            exit 1
        fi
        echo "zig-game: ok (zig build)"
        checked=$((checked + 1))
    fi
elif command -v zig >/dev/null 2>&1; then
    echo "PARKED zig-game: zig installed but not usable (check zig version/toolchain)"
    parked=$((parked + 1))
else
    echo "PARKED zig-game: zig not found (install Zig 0.13+)"
    parked=$((parked + 1))
fi

echo "ffi-starters: checked=$checked parked=$parked"
