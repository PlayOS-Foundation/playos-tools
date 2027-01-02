#!/bin/sh
# SPDX-License-Identifier: MIT
# check-cpp-headers.sh — compile/link all public libplayos headers as C++11.
#
# Usage: PLAYOS_SDK=/path/to/sdk scripts/check-cpp-headers.sh [work-dir]
# Requires an exported SDK (sdk/include/playos + desktop or device libplayos).
set -eu

SDK="${PLAYOS_SDK:?PLAYOS_SDK must point at the playos-sdk root}"
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$HERE/../tests/cpp_headers.cpp"
WORK="${1:-$(mktemp -d)}"
[ -f "$SRC" ] || { echo "cpp-headers FAIL: missing $SRC" >&2; exit 1; }
[ -f "$SDK/include/playos/playos.h" ] || { echo "cpp-headers FAIL: SDK headers missing under $SDK/include" >&2; exit 1; }
mkdir -p "$WORK"

HOST_CXX="${CXX:-g++}"
if ! command -v "$HOST_CXX" >/dev/null 2>&1; then
    echo "cpp-headers FAIL: host C++ compiler not found ($HOST_CXX)" >&2
    exit 1
fi
if [ ! -f "$SDK/desktop/install/lib/libplayos.so" ] && [ ! -f "$SDK/desktop/install/lib/libplayos.a" ]; then
    echo "cpp-headers FAIL: desktop libplayos shim missing under $SDK/desktop/install/lib" >&2
    exit 1
fi
"$HOST_CXX" -std=c++11 -Wall -Wextra -I "$SDK/include" "$SRC" \
    -L "$SDK/desktop/install/lib" -Wl,-rpath,"$SDK/desktop/install/lib" -lplayos \
    -o "$WORK/cpp_headers_host"
"$WORK/cpp_headers_host"
echo "cpp-headers ok: host C++11 compile/link/run"

MUSL_CXX="$SDK/toolchain/bin/x86_64-buildroot-linux-musl-g++"
if [ -x "$MUSL_CXX" ]; then
    if [ -f "$SDK/lib/libplayos.so" ] || [ -f "$SDK/lib/libplayos.a" ]; then
        "$MUSL_CXX" -std=c++11 -Wall -Wextra -I "$SDK/include" "$SRC" \
            -L "$SDK/lib" -lplayos -o "$WORK/cpp_headers_musl"
        file "$WORK/cpp_headers_musl" | grep -q 'ld-musl' \
            || { echo "cpp-headers FAIL: musl C++ probe is not musl-linked" >&2; exit 1; }
        echo "cpp-headers ok: device musl C++11 compile/link"
    else
        echo "cpp-headers note: device libplayos missing; musl link skipped" >&2
    fi
else
    echo "cpp-headers note: SDK musl g++ missing; device C++ compile skipped" >&2
fi
