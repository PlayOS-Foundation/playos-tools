#!/bin/sh
# smoke.sh — verify a refreshed SDK by building the reference sample.
#
# Usage:
#   PLAYOS_SDK=/path/to/sdk scripts/smoke.sh [sample-dir] [work-dir]
#
# Builds sdk-reference (or the given sample) for the device (musl) and desktop
# (host) profiles and checks the resulting binary interpreters.
set -eu

SDK="${PLAYOS_SDK:?PLAYOS_SDK must point at the playos-sdk root}"
HERE="$(cd "$(dirname "$0")" && pwd)"
SAMPLE="${1:-$(cd "$SDK/../.." && pwd)/playos-samples/sdk-reference}"
WORK="${2:-$(mktemp -d)}"

[ -d "$SAMPLE" ] || { echo "error: sample not found: $SAMPLE" >&2; exit 1; }
mkdir -p "$WORK"

"$HERE/build-device.sh" "$SAMPLE" "$WORK/device"
"$HERE/build-desktop.sh" "$SAMPLE" "$WORK/desktop"

DEV_BIN="$WORK/device/bin/game"
[ -x "$DEV_BIN" ] || DEV_BIN="$WORK/device/game"
DESK_BIN="$WORK/desktop/bin/game"
[ -x "$DESK_BIN" ] || DESK_BIN="$WORK/desktop/game"

if ! file "$DEV_BIN" | grep -q 'ld-musl'; then
    echo "error: device binary is not musl-linked: $DEV_BIN" >&2
    exit 1
fi
if ! file "$DESK_BIN" | grep -q 'GNU/Linux'; then
    echo "error: desktop binary is not host-linked: $DESK_BIN" >&2
    exit 1
fi

echo "smoke: ok ($DEV_BIN, $DESK_BIN)"
