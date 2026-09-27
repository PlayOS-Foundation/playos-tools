#!/bin/sh
# sync-playos-protocol.sh — keep every copy of playos-v1.xml identical.
#
# The private PlayOS Wayland protocol is generated into several repos (the
# compositor server side, the raylib backend, the shell, the overlay, the
# recovery/installer clients, and the shell's nested dev build). The canonical
# file is playos-runtime/protocols/playos-v1.xml; every other copy is a mirror
# that must be byte-identical or a client and the compositor disagree on an
# interface version in a way that only shows up on the device.
#
# Usage:
#   tools/sync-playos-protocol.sh           # copy the canonical file everywhere
#   tools/sync-playos-protocol.sh --check   # fail if any copy differs (CI)
#
# SPDX-License-Identifier: MIT
set -eu

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$SCRIPT_DIR/../.." && pwd)

CANONICAL="$ROOT/playos-runtime/protocols/playos-v1.xml"

# Every mirror, relative to the workspace root. Add new copies here, never
# copy the file by hand.
MIRRORS="
playos-compositor/protocols/playos-v1.xml
playos-shell/protocols/playos-v1.xml
playos-refdistro/src/playos-raylib/protocols/playos-v1.xml
playos-refdistro/src/playos-overlay/protocols/playos-v1.xml
playos-refdistro/src/playos-recovery/protocols/playos-v1.xml
playos-refdistro/src/playos-installer/protocols/playos-v1.xml
"

[ -f "$CANONICAL" ] || { echo "sync-playos-protocol: missing $CANONICAL" >&2; exit 1; }

MODE=copy
if [ "${1:-}" = "--check" ]; then
    MODE=check
fi

fail=0
for rel in $MIRRORS; do
    dest="$ROOT/$rel"
    if [ "$MODE" = check ]; then
        if [ ! -f "$dest" ]; then
            echo "MISSING  $rel" >&2
            fail=1
        elif ! cmp -s "$CANONICAL" "$dest"; then
            echo "DIFFERS  $rel" >&2
            fail=1
        else
            echo "ok       $rel"
        fi
    else
        [ -d "$(dirname "$dest")" ] || { echo "sync-playos-protocol: no dir for $rel" >&2; exit 1; }
        cp "$CANONICAL" "$dest"
        echo "synced   $rel"
    fi
done

# Parse check: a malformed XML breaks every client build, so catch it here.
if command -v wayland-scanner >/dev/null 2>&1; then
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    if ! wayland-scanner client-header "$CANONICAL" "$tmp/out.h" 2>"$tmp/err"; then
        cat "$tmp/err" >&2
        echo "sync-playos-protocol: $CANONICAL does not parse" >&2
        exit 1
    fi
    if [ -s "$tmp/err" ]; then
        cat "$tmp/err" >&2
        echo "sync-playos-protocol: wayland-scanner warnings in $CANONICAL" >&2
        [ "$MODE" = check ] && exit 1
    fi
fi

[ "$MODE" = check ] && { [ "$fail" = 0 ] || exit 1; echo "all copies match"; }
exit 0
