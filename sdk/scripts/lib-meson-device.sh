# SPDX-License-Identifier: MIT
# lib-meson-device.sh — shared Meson device-profile build (Sprint 105).
#
# Sourced by build-device.sh and build-emulator.sh after the scripts isolate
# PKG_CONFIG_LIBDIR/PKG_CONFIG_PATH and unset PKG_CONFIG_SYSROOT_DIR.
#
# Usage: playos_meson_device_build <sdk> <src> <build-dir> [meson-args...]
#
# The committed cross-file template is resolved into <build>/.playos-cross.ini
# with absolute SDK paths. No [properties] sys_root is emitted on purpose:
# Meson would export PKG_CONFIG_SYSROOT_DIR and prefix the SDK-relative
# pkg-config paths; the SDK toolchain wrapper already carries the sysroot.

playos_meson_device_build()
{
    m_sdk="$1"
    m_src="$2"
    m_build="$3"
    shift 3

    if ! command -v meson >/dev/null 2>&1; then
        echo "error: meson not found on PATH (need Meson >= 1.0; see playos-tools/docs/sdk.md)" >&2
        return 1
    fi
    m_ver=$(meson --version 2>/dev/null || true)
    m_major=${m_ver%%.*}
    case "$m_major" in
        ''|*[!0-9]*)
            echo "error: could not determine Meson version (got '${m_ver:-none}')" >&2
            return 1
            ;;
    esac
    if [ "$m_major" -lt 1 ]; then
        echo "error: Meson >= 1.0 required for the PlayOS SDK (found $m_ver)" >&2
        return 1
    fi

    m_tpl="$m_sdk/meson/playos-cross.ini.in"
    if [ ! -f "$m_tpl" ]; then
        echo "error: Meson cross-file template missing: $m_tpl" >&2
        return 1
    fi
    mkdir -p "$m_build"
    m_esc=$(printf '%s' "$m_sdk" | sed 's/[&|]/\\&/g')
    sed "s|@PLAYOS_SDK@|$m_esc|g" "$m_tpl" > "$m_build/.playos-cross.ini"

    if [ -f "$m_build/meson-private/coredata.dat" ]; then
        meson setup --reconfigure "$m_build" "$m_src" \
            --cross-file "$m_build/.playos-cross.ini" "$@"
    else
        meson setup "$m_build" "$m_src" \
            --cross-file "$m_build/.playos-cross.ini" "$@"
    fi
    meson compile -C "$m_build"
}
