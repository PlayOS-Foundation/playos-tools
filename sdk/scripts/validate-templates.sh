#!/bin/sh
# SPDX-License-Identifier: MIT
# validate-templates.sh — build the shipped starter templates against the SDK.
#
# Usage:
#   PLAYOS_SDK=/path/to/sdk scripts/validate-templates.sh [templates-dir] [work-dir]
#
# Templates dir defaults to $PLAYOS_TEMPLATES_DIR or $SDK/../templates.
# Builds (never runs) the device/desktop variants and checks ABI + link inputs:
#   gl-wsi       device GLES3, device GL46, desktop
#   vulkan-wsi   device (host-compiled SPIR-V resources present)
#   raylib-game  device ES3, device GL43, desktop
#   raylib-2d-starter device ES3, device GL43, desktop (+ assets)
#   raylib-recipe device ES3, device GL43, desktop, session (game-recipe-v1 packs/assets)
#   cpp-game     device ES3, device GL43, desktop (C++17 + Raylib)
#   sdl3-game    device + desktop (Meson + SDK SDL3/playos-sdl; no CMakeLists.txt)
#   session      raylib-game es3/gl43, gl-wsi, sdl3-game when sdk/session is exported
#   rust-game / zig-game: manifest/required files only (check-ffi-starters.sh compiles them)
set -eu

SDK="${PLAYOS_SDK:?PLAYOS_SDK must point at the playos-sdk root}"
HERE="$(cd "$(dirname "$0")" && pwd)"
export PLAYOS_SDK="$SDK"
TEMPLATES="${1:-${PLAYOS_TEMPLATES_DIR:-$SDK/../templates}}"
WORK="${2:-$(mktemp -d)}"

[ -d "$SDK" ] || { echo "templates FAIL: SDK not found: $SDK" >&2; exit 1; }
[ -d "$TEMPLATES" ] || { echo "templates FAIL: templates directory not found: $TEMPLATES (set PLAYOS_TEMPLATES_DIR)" >&2; exit 1; }
mkdir -p "$WORK"

fail() { echo "templates FAIL: $*" >&2; exit 1; }
ok() { echo "templates ok: $*"; }

for tpl in gl-wsi vulkan-wsi raylib-game raylib-2d-starter raylib-recipe; do
    [ -d "$TEMPLATES/$tpl" ] || fail "template missing: $TEMPLATES/$tpl"
    [ -f "$TEMPLATES/$tpl/CMakeLists.txt" ] || fail "$tpl: CMakeLists.txt missing"
    [ -f "$TEMPLATES/$tpl/src/main.c" ] || fail "$tpl: src/main.c missing"
    [ -s "$TEMPLATES/$tpl/manifest.json" ] || fail "$tpl: manifest.json missing"
    [ -f "$TEMPLATES/$tpl/README.md" ] || fail "$tpl: README.md missing"
    [ -f "$TEMPLATES/$tpl/assets/icon.png" ] || fail "$tpl: assets/icon.png missing"
    if command -v python3 >/dev/null 2>&1; then
        python3 - "$TEMPLATES/$tpl/manifest.json" "$TEMPLATES/$tpl" <<'PY' || fail "$tpl: invalid manifest.json"
import json, os, sys
m = json.load(open(sys.argv[1]))
root = sys.argv[2]
for k in ("id", "name", "version", "executable", "api_version",
          "graphics", "architecture", "controllers", "network", "description", "icon"):
    if k not in m:
        raise SystemExit(f"missing key: {k}")
if m["executable"] != "bin/game" or m["api_version"] != 1:
    raise SystemExit("executable must be bin/game and api_version 1")
if not os.path.isfile(os.path.join(root, m["icon"])):
    raise SystemExit(f"icon not found: {m['icon']}")
PY
    fi
done
# raylib-recipe: bounded game-recipe-v1 runtime with three bundled packs and shared assets.
for f in data/recipe.json recipes/arcade-dodge.json recipes/star-shooter.json \
         recipes/brick-breaker.json src/main.c src/recipe.c src/recipe.h \
         assets/player.png assets/enemy.png assets/collectible.png \
         assets/hazard.png assets/brick.png assets/ball.png assets/sfx.wav; do
    [ -f "$TEMPLATES/raylib-recipe/$f" ] || fail "raylib-recipe: $f missing"
done
grep -q 'game-recipe-v1' "$TEMPLATES/raylib-recipe/data/recipe.json" \
    || fail "raylib-recipe: default data/recipe.json is not game-recipe-v1"

# raylib-2d-starter: richer starter ships a valid icon + generated tone asset.
[ -f "$TEMPLATES/raylib-2d-starter/assets/beep.wav" ] || fail "raylib-2d-starter: assets/beep.wav missing"
if [ ! -s "$TEMPLATES/raylib-2d-starter/assets/beep.wav" ]; then fail "raylib-2d-starter: assets/beep.wav empty"; fi
LOCALE="$TEMPLATES/raylib-2d-starter/assets/locales/en.json"
[ -f "$LOCALE" ] || fail "raylib-2d-starter: assets/locales/en.json missing"
if command -v python3 >/dev/null 2>&1; then
    python3 - "$LOCALE" <<'PY' || fail "raylib-2d-starter: invalid locale JSON"
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
if not isinstance(d, dict) or not d or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in d.items()):
    raise SystemExit("locale must be a flat object of strings")
PY
fi
if [ -x "$SDK/bin/playos" ]; then
    for tpl in gl-wsi vulkan-wsi raylib-game raylib-2d-starter raylib-recipe cpp-game sdl3-game rust-game zig-game; do
        "$SDK/bin/playos" asset check "$TEMPLATES/$tpl" --json >/dev/null \
            || fail "$tpl: playos asset check failed"
    done
    "$SDK/bin/playos" check "$TEMPLATES/raylib-recipe" --json >/dev/null \
        || fail "raylib-recipe: playos check (recipe.valid) failed"
    ok "templates asset check (S130) + raylib-recipe recipe.valid (S138)"
fi
grep -q 'playos_storage_get_saves_path' "$TEMPLATES/raylib-2d-starter/src/main.c" || fail "raylib-2d-starter: saves demo missing"
grep -q 'playos_lifecycle_poll' "$TEMPLATES/raylib-2d-starter/src/main.c" || fail "raylib-2d-starter: lifecycle demo missing"
grep -q 'playos_perf_frame' "$TEMPLATES/raylib-2d-starter/src/main.c" || fail "raylib-2d-starter: perf integration missing"

# S112: validate manifest definitions (leaderboards/achievements) with the shared helper.
for tpl in gl-wsi vulkan-wsi raylib-game raylib-2d-starter raylib-recipe cpp-game sdl3-game rust-game zig-game; do
    if command -v python3 >/dev/null 2>&1; then
        python3 "$HERE/validate-manifest.py" "$TEMPLATES/$tpl/manifest.json" \
            "$TEMPLATES/$tpl" >/dev/null || fail "$tpl: manifest validation failed"
    fi
done
# sdl3-game: Meson starter (explicitly no CMakeLists.txt; S105)
SDL_TPL="$TEMPLATES/sdl3-game"
[ -d "$SDL_TPL" ] || fail "template missing: $SDL_TPL"
for f in meson.build src/main.c manifest.json README.md assets/icon.png; do
    [ -f "$SDL_TPL/$f" ] || fail "sdl3-game: $f missing"
done
[ ! -f "$SDL_TPL/CMakeLists.txt" ] || fail "sdl3-game: must be a Meson project (no CMakeLists.txt)"
if command -v python3 >/dev/null 2>&1; then
    python3 - "$SDL_TPL/manifest.json" "$SDL_TPL" <<'PY' || fail "sdl3-game: invalid manifest.json"
import json, os, sys
m = json.load(open(sys.argv[1]))
root = sys.argv[2]
for k in ("id", "name", "version", "executable", "api_version",
          "graphics", "architecture", "controllers", "network", "description", "icon"):
    if k not in m:
        raise SystemExit(f"missing key: {k}")
if m["executable"] != "bin/game" or m["api_version"] != 1:
    raise SystemExit("executable must be bin/game and api_version 1")
if m["id"] != "com.example.template-sdl3-game" or m["graphics"] != "gl33":
    raise SystemExit("expected id com.example.template-sdl3-game and graphics gl33")
if not os.path.isfile(os.path.join(root, m["icon"])):
    raise SystemExit(f"icon not found: {m['icon']}")
PY
fi

# cpp-game: C++17 + Raylib CMake starter (separate source name main.cpp)
CPP_TPL="$TEMPLATES/cpp-game"
[ -d "$CPP_TPL" ] || fail "template missing: $CPP_TPL"
for f in CMakeLists.txt src/main.cpp manifest.json README.md assets/icon.png; do
    [ -f "$CPP_TPL/$f" ] || fail "cpp-game: $f missing"
done
grep -q 'CMAKE_CXX_STANDARD 17' "$CPP_TPL/CMakeLists.txt" \
    || fail "cpp-game: CMakeLists must require C++17"
grep -q 'playos_lifecycle_poll' "$CPP_TPL/src/main.cpp" \
    || fail "cpp-game: libplayos lifecycle demo missing"

for f in Cargo.toml build.rs src/main.rs manifest.json README.md assets/icon.png; do
    [ -f "$TEMPLATES/rust-game/$f" ] || fail "rust-game: $f missing"
done
for f in build.zig src/main.zig manifest.json README.md assets/icon.png; do
    [ -f "$TEMPLATES/zig-game/$f" ] || fail "zig-game: $f missing"
done

for f in resources/quad_gles3.vs resources/quad_gles3.fs resources/quad_gl46.vs resources/quad_gl46.fs; do
    [ -f "$TEMPLATES/gl-wsi/$f" ] || fail "gl-wsi: missing $f"
done
[ -f "$TEMPLATES/vulkan-wsi/shaders/tri.vert" ] || fail "vulkan-wsi: missing shaders/tri.vert"
[ -f "$TEMPLATES/vulkan-wsi/shaders/tri.frag" ] || fail "vulkan-wsi: missing shaders/tri.frag"

# Host shader compiler prerequisite check (clear message before CMake).
if [ -n "${PLAYOS_SPIRV_COMPILER:-}" ]; then
    [ -x "$PLAYOS_SPIRV_COMPILER" ] || fail "PLAYOS_SPIRV_COMPILER is not executable: $PLAYOS_SPIRV_COMPILER"
elif ! command -v glslangValidator >/dev/null 2>&1; then
    fail "glslangValidator not found (install glslang-tools; see playos-refdistro/scripts/setup-ubuntu.sh)"
fi

find_bin() {
    d="$1"
    b="$d/bin/game"
    [ -x "$b" ] || b="$d/game"
    [ -x "$b" ] || fail "no game binary under $d"
    printf '%s' "$b"
}

check_musl() {
    bin="$1"; label="$2"
    file "$bin" | grep -q 'ld-musl' || fail "$label: not musl-linked: $bin"
}
check_host() {
    bin="$1"; label="$2"
    if file "$bin" | grep -q 'ld-musl'; then fail "$label: unexpectedly musl-linked: $bin"; fi
    file "$bin" | grep -q 'GNU/Linux' || fail "$label: not a host ELF: $bin"
}
needed_has() {
    bin="$1"; lib="$2"
    readelf -d "$bin" 2>/dev/null | grep -q "\[$lib" || fail "missing NEEDED $lib in $bin"
}
needed_not() {
    bin="$1"; pattern="$2"; label="$3"
    if readelf -d "$bin" 2>/dev/null | grep -q "$pattern"; then
        fail "$label: unexpected NEEDED matching '$pattern' in $bin"
    fi
}
run_build() {
    log="$1"; shift
    if ! "$@" >"$log" 2>&1; then
        echo "--- $log (tail) ---" >&2
        tail -25 "$log" >&2 || true
        fail "build failed: $*"
    fi
}
check_spirv() {
    f="$1"
    [ -s "$f" ] || fail "SPIR-V output missing/empty: $f"
    magic=$(od -An -tx1 -N4 "$f" | tr -d ' \n')
    [ "$magic" = "03022307" ] || fail "bad SPIR-V magic ($magic) in $f"
}

# 1-3: gl-wsi
SRC="$TEMPLATES/gl-wsi"
run_build "$WORK/gl-gles3.log" "$HERE/build-device.sh" "$SRC" "$WORK/gl-gles3"
BIN=$(find_bin "$WORK/gl-gles3")
check_musl "$BIN" "gl-wsi gles3"
needed_has "$BIN" "libEGL"
needed_has "$BIN" "libGLESv2"
needed_has "$BIN" "libwayland-client"
needed_has "$BIN" "libplayos"
needed_not "$BIN" "libraylib" "gl-wsi gles3"
ok "gl-wsi device gles3"

run_build "$WORK/gl-gl46.log" "$HERE/build-device.sh" "$SRC" "$WORK/gl-gl46" -DPLAYOS_GL_API=gl46
BIN=$(find_bin "$WORK/gl-gl46")
check_musl "$BIN" "gl-wsi gl46"
needed_has "$BIN" "libGL.so"
needed_has "$BIN" "libEGL"
needed_has "$BIN" "libwayland-client"
needed_has "$BIN" "libplayos"
needed_not "$BIN" "libGLESv2" "gl-wsi gl46"
needed_not "$BIN" "libraylib" "gl-wsi gl46"
ok "gl-wsi device gl46"

run_build "$WORK/gl-desktop.log" "$HERE/build-desktop.sh" "$SRC" "$WORK/gl-desktop"
BIN=$(find_bin "$WORK/gl-desktop")
check_host "$BIN" "gl-wsi desktop"
needed_not "$BIN" "libraylib" "gl-wsi desktop"
ok "gl-wsi desktop"

# 4: vulkan-wsi
SRC="$TEMPLATES/vulkan-wsi"
run_build "$WORK/vk-device.log" "$HERE/build-device.sh" "$SRC" "$WORK/vk-device"
BIN=$(find_bin "$WORK/vk-device")
check_musl "$BIN" "vulkan-wsi device"
needed_has "$BIN" "libvulkan"
needed_has "$BIN" "libwayland-client"
needed_has "$BIN" "libplayos"
needed_not "$BIN" "libraylib" "vulkan-wsi device"
check_spirv "$WORK/vk-device/resources/tri.vert.spv"
check_spirv "$WORK/vk-device/resources/tri.frag.spv"
ok "vulkan-wsi device (+SPIR-V)"

# 5-7: raylib-game
SRC="$TEMPLATES/raylib-game"
run_build "$WORK/raylib-es3.log" "$HERE/build-device.sh" "$SRC" "$WORK/raylib-es3"
BIN=$(find_bin "$WORK/raylib-es3")
check_musl "$BIN" "raylib-game es3"
needed_has "$BIN" "libraylib.so.600"
needed_not "$BIN" "libraylib-gl43" "raylib-game es3"
ok "raylib-game device es3"

run_build "$WORK/raylib-gl43.log" "$HERE/build-device.sh" "$SRC" "$WORK/raylib-gl43" -DPLAYOS_RAYLIB_VARIANT=gl43
BIN=$(find_bin "$WORK/raylib-gl43")
check_musl "$BIN" "raylib-game gl43"
needed_has "$BIN" "libraylib-gl43.so.600"
needed_not "$BIN" "libraylib\.so" "raylib-game gl43"
ok "raylib-game device gl43"

run_build "$WORK/raylib-desktop.log" "$HERE/build-desktop.sh" "$SRC" "$WORK/raylib-desktop"
BIN=$(find_bin "$WORK/raylib-desktop")
check_host "$BIN" "raylib-game desktop"
needed_has "$BIN" "libraylib.so"
needed_not "$BIN" "libraylib-gl43" "raylib-game desktop"
ok "raylib-game desktop"

# 7b-7d: raylib-2d-starter (device ES3/GL43 + desktop)
SRC="$TEMPLATES/raylib-2d-starter"
run_build "$WORK/starter-es3.log" "$HERE/build-device.sh" "$SRC" "$WORK/starter-es3"
BIN=$(find_bin "$WORK/starter-es3")
check_musl "$BIN" "raylib-2d-starter es3"
needed_has "$BIN" "libraylib.so.600"
needed_has "$BIN" "libplayos"
needed_not "$BIN" "libraylib-gl43" "raylib-2d-starter es3"
ok "raylib-2d-starter device es3"

run_build "$WORK/starter-gl43.log" "$HERE/build-device.sh" "$SRC" "$WORK/starter-gl43" -DPLAYOS_RAYLIB_VARIANT=gl43
BIN=$(find_bin "$WORK/starter-gl43")
check_musl "$BIN" "raylib-2d-starter gl43"
needed_has "$BIN" "libraylib-gl43.so.600"
needed_not "$BIN" "libraylib\.so" "raylib-2d-starter gl43"
ok "raylib-2d-starter device gl43"

run_build "$WORK/starter-desktop.log" "$HERE/build-desktop.sh" "$SRC" "$WORK/starter-desktop"
BIN=$(find_bin "$WORK/starter-desktop")
check_host "$BIN" "raylib-2d-starter desktop"
needed_has "$BIN" "libraylib.so"
needed_not "$BIN" "libraylib-gl43" "raylib-2d-starter desktop"
ok "raylib-2d-starter desktop"

# raylib-recipe (device ES3/GL43 + desktop)
SRC="$TEMPLATES/raylib-recipe"
run_build "$WORK/recipe-es3.log" "$HERE/build-device.sh" "$SRC" "$WORK/recipe-es3"
BIN=$(find_bin "$WORK/recipe-es3")
check_musl "$BIN" "raylib-recipe es3"
needed_has "$BIN" "libraylib.so.600"
needed_has "$BIN" "libplayos"
needed_not "$BIN" "libraylib-gl43" "raylib-recipe es3"
ok "raylib-recipe device es3"

run_build "$WORK/recipe-gl43.log" "$HERE/build-device.sh" "$SRC" "$WORK/recipe-gl43" -DPLAYOS_RAYLIB_VARIANT=gl43
BIN=$(find_bin "$WORK/recipe-gl43")
check_musl "$BIN" "raylib-recipe gl43"
needed_has "$BIN" "libraylib-gl43.so.600"
needed_not "$BIN" "libraylib\.so" "raylib-recipe gl43"
ok "raylib-recipe device gl43"

run_build "$WORK/recipe-desktop.log" "$HERE/build-desktop.sh" "$SRC" "$WORK/recipe-desktop"
BIN=$(find_bin "$WORK/recipe-desktop")
check_host "$BIN" "raylib-recipe desktop"
needed_has "$BIN" "libraylib.so"
needed_not "$BIN" "libraylib-gl43" "raylib-recipe desktop"
ok "raylib-recipe desktop"

# 7e-7g: cpp-game (C++17 + Raylib)
SRC="$CPP_TPL"
run_build "$WORK/cpp-es3.log" "$HERE/build-device.sh" "$SRC" "$WORK/cpp-es3"
BIN=$(find_bin "$WORK/cpp-es3")
check_musl "$BIN" "cpp-game es3"
needed_has "$BIN" "libraylib.so.600"
needed_not "$BIN" "libraylib-gl43" "cpp-game es3"
ok "cpp-game device es3"

run_build "$WORK/cpp-gl43.log" "$HERE/build-device.sh" "$SRC" "$WORK/cpp-gl43" -DPLAYOS_RAYLIB_VARIANT=gl43
BIN=$(find_bin "$WORK/cpp-gl43")
check_musl "$BIN" "cpp-game gl43"
needed_has "$BIN" "libraylib-gl43.so.600"
needed_not "$BIN" "libraylib\.so" "cpp-game gl43"
ok "cpp-game device gl43"

run_build "$WORK/cpp-desktop.log" "$HERE/build-desktop.sh" "$SRC" "$WORK/cpp-desktop"
BIN=$(find_bin "$WORK/cpp-desktop")
check_host "$BIN" "cpp-game desktop"
needed_has "$BIN" "libraylib.so"
needed_not "$BIN" "libraylib-gl43" "cpp-game desktop"
ok "cpp-game desktop"

# 8: sdl3-game (Meson + SDK SDL3 framework; device + desktop)
SRC="$SDL_TPL"
run_build "$WORK/sdl3-device.log" "$HERE/build-device.sh" "$SRC" "$WORK/sdl3-device"
BIN=$(find_bin "$WORK/sdl3-device")
check_musl "$BIN" "sdl3-game device"
needed_has "$BIN" "libSDL3.so.0"
needed_has "$BIN" "libplayos"
needed_not "$BIN" "libraylib" "sdl3-game device"
needed_not "$BIN" "libX11|libxcb|libGLX" "sdl3-game device"
needed_not "$BIN" "libpulse|libpipewire|libudev" "sdl3-game device"
# playos_sdl is a static archive: symbols in the binary, never a NEEDED entry.
nm "$BIN" 2>/dev/null | grep -q ' T playos_sdl_init$' \
    || fail "sdl3-game: playos_sdl_init symbol missing (bridge not linked)"
nm "$BIN" 2>/dev/null | grep -q ' T playos_sdl_update$' \
    || fail "sdl3-game: playos_sdl_update symbol missing (bridge not linked)"
if readelf -d "$BIN" 2>/dev/null | grep -q 'libplayos_sdl'; then
    fail "sdl3-game: libplayos_sdl must be static (not a NEEDED library)"
fi
grep -q 'playos_sdl_preinit' "$SRC/src/main.c" \
    || fail "sdl3-game: starter does not call playos_sdl_preinit()"
grep -q 'SDL_INIT_GAMEPAD' "$SRC/src/main.c" \
    || fail "sdl3-game: starter must initialize SDL_INIT_GAMEPAD (SDL_Gamepad state/events)"
[ -f "$WORK/sdl3-device/.playos-cross.ini" ] \
    || fail "sdl3-game: generated Meson cross file missing"
if grep -q '^\[properties\]' "$WORK/sdl3-device/.playos-cross.ini" \
   && grep -q 'sys_root' "$WORK/sdl3-device/.playos-cross.ini"; then
    fail "sdl3-game: cross file must not set sys_root"
fi
grep -q "$SDK/toolchain/bin/x86_64-buildroot-linux-musl-gcc" \
    "$WORK/sdl3-device/.playos-cross.ini" \
    || fail "sdl3-game: cross file does not point at the SDK musl toolchain"
ok "sdl3-game device (Meson)"

run_build "$WORK/sdl3-desktop.log" "$HERE/build-desktop.sh" "$SRC" "$WORK/sdl3-desktop"
BIN=$(find_bin "$WORK/sdl3-desktop")
check_host "$BIN" "sdl3-game desktop"
needed_has "$BIN" "libSDL3.so.0"
needed_not "$BIN" "libraylib" "sdl3-game desktop"
nm "$BIN" 2>/dev/null | grep -q ' T playos_sdl_init$' \
    || fail "sdl3-game desktop: playos_sdl_init symbol missing (bridge not linked)"
nm "$BIN" 2>/dev/null | grep -q ' T playos_sdl_update$' \
    || fail "sdl3-game desktop: playos_sdl_update symbol missing (bridge not linked)"
if readelf -d "$BIN" 2>/dev/null | grep -q 'libplayos_sdl'; then
    fail "sdl3-game desktop: libplayos_sdl must be static"
fi
ok "sdl3-game desktop (Meson + SDK host SDL3)"

# 9. Sprint 135: session profile (host PlayOS-UI runtime) when the payload is exported.
if [ -x "$SDK/session/bin/playos-session" ] && [ -f "$SDK/session/pkgconfig/raylib-playos.pc" ]; then
    SRC="$TEMPLATES/raylib-game"
    run_build "$WORK/raylib-session-es3.log" "$HERE/build-session.sh" "$SRC" "$WORK/raylib-session-es3"
    BIN=$(find_bin "$WORK/raylib-session-es3")
    check_host "$BIN" "raylib-game session es3"
    needed_has "$BIN" "libraylib.so"
    needed_has "$BIN" "libplayos.so"
    needed_not "$BIN" "libraylib-gl43" "raylib-game session es3"
    ok "raylib-game session es3"

    run_build "$WORK/raylib-session-gl43.log" "$HERE/build-session.sh" "$SRC" "$WORK/raylib-session-gl43" -DPLAYOS_RAYLIB_VARIANT=gl43
    BIN=$(find_bin "$WORK/raylib-session-gl43")
    check_host "$BIN" "raylib-game session gl43"
    needed_has "$BIN" "libraylib-gl43.so"
    needed_has "$BIN" "libplayos.so"
    ok "raylib-game session gl43"

    SRC="$TEMPLATES/raylib-recipe"
    run_build "$WORK/recipe-session.log" "$HERE/build-session.sh" "$SRC" "$WORK/recipe-session"
    BIN=$(find_bin "$WORK/recipe-session")
    check_host "$BIN" "raylib-recipe session"
    needed_has "$BIN" "libraylib.so"
    needed_has "$BIN" "libplayos.so"
    ok "raylib-recipe session es3"

    SRC="$TEMPLATES/gl-wsi"
    run_build "$WORK/gl-session.log" "$HERE/build-session.sh" "$SRC" "$WORK/gl-session"
    BIN=$(find_bin "$WORK/gl-session")
    check_host "$BIN" "gl-wsi session"
    needed_not "$BIN" "libraylib" "gl-wsi session"
    ok "gl-wsi session"

    SRC="$TEMPLATES/sdl3-game"
    run_build "$WORK/sdl3-session.log" "$HERE/build-session.sh" "$SRC" "$WORK/sdl3-session"
    BIN=$(find_bin "$WORK/sdl3-session")
    check_host "$BIN" "sdl3-game session"
    needed_has "$BIN" "libSDL3.so.0"
    needed_not "$BIN" "libraylib" "sdl3-game session"
    ok "sdl3-game session"
    SESSION_NOTE=", session raylib/recipe/gl-wsi/sdl3"
else
    echo "templates: PARKED session profile (SDK session payload missing: run playos-refdistro/scripts/build-host-session.sh)" >&2
    SESSION_NOTE=", session parked (no payload)"
fi

echo "templates: ok (gl-wsi gles3/gl46/desktop, vulkan-wsi device, raylib-game es3/gl43/desktop, raylib-2d-starter es3/gl43/desktop, raylib-recipe es3/gl43/desktop, cpp-game es3/gl43/desktop, sdl3-game device/desktop)$SESSION_NOTE"
