#!/bin/sh
# SPDX-License-Identifier: MIT
# test-playos-sdl.sh — host pure-logic tests for playos_sdl (Sprint 106).
#
# Compiles sdk/frameworks-src/playos-sdl/src/playos_sdl_logic.c with the host
# compiler and links the test WITHOUT SDL3 or libplayos (Decision 9).
#
# Usage: sdk/scripts/test-playos-sdl.sh [work-dir]
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$HERE/../frameworks-src/playos-sdl"
CC="${CC:-cc}"
WORK="${1:-$(mktemp -d)}"
mkdir -p "$WORK"

"$CC" -std=c99 -Wall -Wextra -Werror \
    -I"$SRC/src" \
    "$SRC/tests/test_playos_sdl.c" \
    "$SRC/src/playos_sdl_logic.c" \
    -o "$WORK/test_playos_sdl"
"$WORK/test_playos_sdl"
