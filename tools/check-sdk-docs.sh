#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# check-sdk-docs.sh — lightweight SDK documentation/path/skill truth check (Sprint 90).
#
# Runs without an exported SDK. Checks:
#   - required docs, templates (all eight), SDK scripts, CLI package/launcher/tests,
#     bundled manifest schema and committed scaffolding exist
#   - active SDK docs/template READMEs contain no removed pre-Sprint-57 raylib paths,
#     with the historical migration section in docs/sdk.md explicitly exempted
#   - local markdown links resolve
#   - documented active scripts/templates/cmake/meson/bin/py/tests paths exist
#   - current-version/coverage markers (S84 stack, SDL3/Meson/cloud, nine templates, CLI)
#   - canonical consolidated playos-skills skill is current (when sibling checkout is present)
#   - shell syntax (`sh -n`), Python in-memory compile (no __pycache__ written), CLI
#     launcher shebang/executable and .gitignore exception
#   - git hygiene: no tracked/staged __pycache__, .pyc, or generated SDK payload
#   - manifests of all nine templates validate via validate-manifest.py
#
# Usage: tools/check-sdk-docs.sh        Exit: 0 clean, 1 failures.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
ROOT=$PWD

fails=0
checks=0
ok()   { checks=$((checks + 1)); }
fail() { checks=$((checks + 1)); fails=$((fails + 1)); printf 'FAIL  %s\n' "$*"; }
note() { printf 'note  %s\n' "$*"; }
section() { printf '== %s\n' "$*"; }

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

need_file() {
    if [ -f "$1" ]; then ok; else fail "missing file: $1"; fi
}
need_dir() {
    if [ -d "$1" ]; then ok; else fail "missing directory: $1"; fi
}
has_token() {
    if grep -qF -- "$2" "$1"; then ok; else fail "$1: missing expected text '$2'"; fi
}
lacks_token() {
    if ! grep -qF -- "$2" "$1"; then ok; else fail "$1: stale text '$2' still present"; fi
}

# Active-line view of a markdown file: excludes the historical migration section in
# docs/sdk.md from its heading to the next '## ' heading.
scan_active() {
    awk '
        /^## Migration from the pre-Sprint-57 SDK layout/ { hist = 1; next }
        hist && /^## / { hist = 0 }
        !hist { printf "%d:%s\n", NR, $0 }
    ' "$1"
}

STALE_RE='(\$PLAYOS_SDK|\$SDK|sdk)/(include/(raylib|raymath|rlgl)\.h|lib/libraylib|desktop/raylib)'

# ── 1. Required docs, templates and SDK scaffolding ───────────────────────────
section "required files"
for f in README.md AGENTS.md .github/copilot-instructions.md \
         docs/sdk.md docs/graphics.md docs/sdl3-porting.md docs/cloud-services.md \
         docs/benchmarking.md docs/cookbook.md docs/api-reference.md \
         docs/porting.md docs/ci.md docs/troubleshooting.md docs/session.md docs/assets.md \
         docs/agent-api.md docs/recipes.md \
         sdk/scripts/build-desktop.sh sdk/scripts/build-device.sh \
         sdk/scripts/build-emulator.sh sdk/scripts/build-session.sh sdk/scripts/lib-meson-device.sh \
         sdk/scripts/smoke.sh sdk/scripts/test-playos-sdl.sh \
         sdk/scripts/validate-manifest.py sdk/scripts/validate-templates.sh \
         sdk/cmake/PlayOSShaders.cmake sdk/cmake/playos-toolchain.cmake \
         sdk/meson/playos-cross.ini.in sdk/perf/playos_perf.h sdk/perf/test_playos_perf.c \
         sdk/pkgconfig/playos.pc \
         sdk/bin/playos \
         sdk/py/playos_cli/__init__.py sdk/py/playos_cli/cli.py \
         sdk/py/playos_cli/templates.py sdk/py/playos_cli/manifest.py \
         sdk/py/playos_cli/build.py sdk/py/playos_cli/run.py \
         sdk/py/playos_cli/doctor.py sdk/py/playos_cli/sdk_info.py \
         sdk/py/playos_cli/errors.py \
         sdk/py/playos_cli/check.py sdk/py/playos_cli/ci_init.py \
         sdk/py/playos_cli/workbench.py sdk/py/playos_cli/emulator.py \
         sdk/py/playos_cli/lock.py sdk/py/playos_cli/sdk_manager.py \
         sdk/py/playos_cli/host.py \
         sdk/py/playos_cli/ed25519.py sdk/py/playos_cli/package.py \
         sdk/py/playos_cli/delta.py \
         sdk/py/playos_cli/store.py sdk/py/playos_cli/sdk_manifest.py \
         sdk/py/playos_cli/device.py sdk/py/playos_cli/deploy.py \
         sdk/py/playos_cli/session.py sdk/py/playos_cli/asset.py \
         sdk/py/playos_cli/codes.py sdk/py/playos_cli/context.py \
         sdk/py/playos_cli/project_agents.py sdk/py/playos_cli/mcp.py \
         sdk/py/playos_cli/recipe.py sdk/py/playos_cli/assetgen.py \
         sdk/py/playos_cli/acceptance.py \
         sdk/py/playos_cli/schemas/game-manifest-v1.json \
         sdk/py/playos_cli/schemas/game-recipe-v1.json \
         sdk/py/playos_cli/schemas/gpk-header-v1.json \
         sdk/py/playos_cli/schemas/catalog-v1.json \
         sdk/py/playos_cli/schemas/sdk-manifest-v1.json \
         sdk/py/playos_cli/schemas/playos-lock-v1.json \
         sdk/py/playos_cli/schemas/gpd-header-v1.json \
         sdk/py/playos_cli/schemas/store-deltas-v1.json \
         sdk/tests/test_playos_cli.py sdk/tests/test_playos_pkg.py \
         sdk/tests/test_playos_bundle.py sdk/tests/test_playos_device.py \
         sdk/tests/test_playos_publish_hosted.py sdk/tests/test_playos_check.py \
         sdk/tests/test_playos_workbench.py sdk/tests/test_playos_lock_sdk.py \
         sdk/tests/test_playos_s129.py \
         sdk/tests/test_playos_s132.py sdk/tests/test_playos_session.py \
         sdk/tests/test_playos_asset.py sdk/tests/test_playos_agent.py \
         sdk/tests/test_playos_mcp.py sdk/tests/test_playos_s138.py \
         sdk/tests/test_playos_s139.py \
         sdk/tests/fixtures/good/CMakeLists.txt \
         sdk/tests/fixtures/good/manifest.json \
         sdk/tests/fixtures/good/src/main.c \
         sdk/tests/fixtures/good/assets/icon.png \
         sdk/tests/fixtures/broken-bad-manifest/manifest.json \
         sdk/tests/fixtures/broken-bad-icon/manifest.json \
         sdk/tests/fixtures/broken-forbidden/manifest.json \
         sdk/tests/fixtures/broken-crash/manifest.json \
         sdk/tests/fixtures/broken-no-first-frame/manifest.json \
         sdk/tests/cpp_headers.cpp \
         sdk/tests/test_agent_path.py \
         sdk/scripts/check-cpp-headers.sh sdk/scripts/check-ffi-starters.sh \
         tools/playos-dev/tests/test_deploy.py tools/playos-dev/tests/test_workbench.py \
         docs/packaging.md docs/quickstart.md docs/THIRD_PARTY_NOTICES.md; do
    need_file "$f"
done
need_dir sdk/frameworks-src/cglm
need_dir sdk/frameworks-src/playos-sdl

for f in gl-wsi/CMakeLists.txt gl-wsi/manifest.json gl-wsi/README.md gl-wsi/src/main.c \
         gl-wsi/assets/icon.png gl-wsi/resources/quad_gles3.vs gl-wsi/resources/quad_gles3.fs \
         gl-wsi/resources/quad_gl46.vs gl-wsi/resources/quad_gl46.fs \
         raylib-game/CMakeLists.txt raylib-game/manifest.json raylib-game/README.md \
         raylib-game/src/main.c raylib-game/assets/icon.png \
         raylib-2d-starter/CMakeLists.txt raylib-2d-starter/manifest.json \
         raylib-2d-starter/README.md raylib-2d-starter/src/main.c \
         raylib-2d-starter/assets/icon.png raylib-2d-starter/assets/beep.wav \
         raylib-recipe/CMakeLists.txt raylib-recipe/manifest.json \
         raylib-recipe/README.md raylib-recipe/src/main.c raylib-recipe/src/recipe.c \
         raylib-recipe/src/recipe.h raylib-recipe/assets/icon.png \
         raylib-recipe/assets/player.png raylib-recipe/assets/enemy.png \
         raylib-recipe/assets/collectible.png raylib-recipe/assets/hazard.png \
         raylib-recipe/assets/brick.png raylib-recipe/assets/ball.png \
         raylib-recipe/assets/sfx.wav raylib-recipe/data/recipe.json \
         raylib-recipe/recipes/arcade-dodge.json \
         raylib-recipe/recipes/star-shooter.json \
         raylib-recipe/recipes/brick-breaker.json \
         vulkan-wsi/CMakeLists.txt vulkan-wsi/manifest.json vulkan-wsi/README.md \
         vulkan-wsi/src/main.c vulkan-wsi/assets/icon.png \
         vulkan-wsi/shaders/tri.vert vulkan-wsi/shaders/tri.frag \
         sdl3-game/meson.build sdl3-game/manifest.json sdl3-game/README.md \
         sdl3-game/src/main.c sdl3-game/assets/icon.png \
         cpp-game/CMakeLists.txt cpp-game/manifest.json cpp-game/README.md \
         cpp-game/src/main.cpp cpp-game/assets/icon.png \
         rust-game/Cargo.toml rust-game/build.rs rust-game/manifest.json \
         rust-game/README.md rust-game/src/main.rs rust-game/assets/icon.png \
         zig-game/build.zig zig-game/manifest.json zig-game/README.md \
         zig-game/src/main.zig zig-game/assets/icon.png; do
    need_file "templates/$f"
done
if [ ! -e templates/sdl3-game/CMakeLists.txt ]; then ok; else
    fail "templates/sdl3-game must be a Meson project (unexpected CMakeLists.txt)"
fi

# ── 2. Stale pre-Sprint-57 raylib paths (active docs/skills only) ─────────────
section "stale pre-S57 paths"
HIST_HEADING='## Migration from the pre-Sprint-57 SDK layout'
has_token docs/sdk.md "$HIST_HEADING"
HIST_SECTION=$(awk '/^## Migration from the pre-Sprint-57 SDK layout/{p=1;next} p&&/^## /{exit} p' docs/sdk.md)
if printf '%s\n' "$HIST_SECTION" | grep -Eq "$STALE_RE"; then
    ok # exemption is actually needed (historical section contains removed paths)
else
    fail "docs/sdk.md historical migration section no longer contains pre-S57 paths (exemption test vacuous?)"
fi
if scan_active docs/sdk.md | grep -Eq "$STALE_RE"; then
    fail "docs/sdk.md: stale pre-S57 raylib path outside the historical migration section"
else
    ok
fi
# positive detection self-test: the scanner must catch an active stale line
printf '$PLAYOS_SDK/include/raylib.h\n' > "$TMP/stale.md"
if scan_active "$TMP/stale.md" | grep -Eq "$STALE_RE"; then ok; else
    fail "checker self-test failed: active stale path was not detected"
fi

for f in README.md AGENTS.md .github/copilot-instructions.md docs/*.md templates/*/README.md; do
    [ -f "$f" ] || continue
    if scan_active "$f" | grep -Eq "$STALE_RE"; then
        fail "$f: active stale pre-S57 raylib path: $(scan_active "$f" | grep -E "$STALE_RE" | head -3 | tr '\n' ' ')"
    else
        ok
    fi
done

# ── 3. Local markdown links ───────────────────────────────────────────────────
section "markdown links"
link_fail=0
for f in README.md AGENTS.md docs/*.md templates/*/README.md; do
    [ -f "$f" ] || continue
    dir=$(dirname "$f")
    while IFS= read -r target; do
        t=${target%%#*}
        case "$t" in
            ''|http://*|https://*|mailto:*|/*) continue ;;
        esac
        if [ ! -e "$dir/$t" ]; then
            fail "$f: broken local link '$target'"
            link_fail=$((link_fail + 1))
        fi
    done < <(grep -oE '\]\([^)]+\)' "$f" | sed 's/^](//; s/)$//; s/[[:space:]].*$//' | sort -u)
done
[ "$link_fail" -eq 0 ] && ok

# ── 4. Coverage markers (current stack, nine templates, SDL3/Meson/cloud) ────
section "documentation coverage"
for tok in '## Quick reference' '### SDK/image compatibility' 'PLAYOS_API_VERSION' \
           '0.13.0' 'SDL3 3.4.20' 'frameworks/sdl3' 'frameworks/raylib' \
           'gl-wsi' 'raylib-game' 'raylib-2d-starter' 'sdl3-game' 'vulkan-wsi' \
           'cloud-services.md' 'sdl3-porting.md' 'meson/playos-cross.ini.in' \
           '## playos CLI' 'playos build' 'playos new' 'playos doctor' \
           'playos run' 'playos check' 'playos ci init' 'playos-test-report-v1' \
           'playos dev' 'playos profile' 'playos bench' 'playos crash' \
           'sdk fetch-emulator' 'dev_select' 'PLAYOS_EMULATOR_IMAGE' \
           'emulator-run.sh' 'test_playos_workbench.py' 'cpp-game' 'rust-game' \
           'zig-game' 'SDL3 desktop' 'sdl3_desktop' 'check-ffi-starters.sh' \
           'Raylib and SDL3 starter expansion' \
           'playos pkg delta' 'playos pkg verify-delta' 'deltas.json' \
           'Sprint 132' 'gpd-1' 'store-deltas-v1' \
           'playos.lock.json' 'playos lock update' 'sdk install' 'sdk use' \
           'sdk update' 'sdk list' 'WSL2' 'ADR-0026' 'unsupported_host' \
           'host_platform' 'lock_api_mismatch' 'lock_missing' 'Exit codes' \
           '## Packaging and static stores' 'playos pkg' 'playos store' \
           'playos publish' 'packaging.md' 'invalid_signature' \
           '--no-publish' 'api/v1/marketplace' 'package_conflict' \
           '## Standalone SDK bundle' 'sdk-manifest.json' 'quickstart.md' \
           'doctor --verify-checksums' \
           '## Device deploy, run and log loop' 'playos deploy' 'playos logs' \
           'games_deploy' 'game_tar' 'playos-dev games deploy' \
           '## Troubleshooting' 'playos session' 'session.md' 'build-session.sh' \
           'session_runtime' 'unsupported_profile' 'Sprint 135' \
           'playos asset check' 'asset check' 'assets.md' 'playos-asset-check-v1' \
           'assets/locales' 'Sprint 130' \
           'playos context' 'playos explain' 'playos mcp' 'agent-api.md' \
           'playos-sdk-context-v1' 'playos-explain-v1' 'Sprint 137' 'AGENTS.md' \
           '--screenshot' 'raylib-recipe' 'recipes.md' 'asset generate' \
           'recipe.valid' 'game-recipe-v1' 'Sprint 138' 'nine templates' \
           '--recipe' 'playos-asset-generate-v1' '--acceptance' \
           'playos-acceptance-v1' 'tiers.acceptance' 'session_smoke' \
           'package_verify' 'require-session' 'acceptance-timeout' 'Sprint 139'; do
    has_token docs/sdk.md "$tok"
done
for tok in 'playos asset check' 'playos-asset-check-v1' 'asset.manifest' 'asset.icon' \
           'asset.audio' 'asset.shader' 'asset.locale' 'asset.size' 'assets/locales' \
           'en.json' 'parked' 'MAX_FILES' 'sdk.md'; do
    has_token docs/assets.md "$tok"
done
for tok in 'playos asset generate' 'recipes.md' 'recipe.valid' 'game-recipe-v1' \
           'playos-asset-generate-v1'; do
    has_token docs/assets.md "$tok"
done
for tok in 'game-recipe-v1' 'recipe.valid' 'playos asset generate' 'raylib-recipe' \
           'arcade-dodge' 'star-shooter' 'brick-breaker' 'playos-asset-generate-v1' \
           'data/recipe.json' 'unknown_recipe' 'recipe_invalid' 'unknown_asset_kind' \
           'asset_write_failed' 'sdk_asset_generate' 'Sprint 138' 'sdk.md'; do
    has_token docs/recipes.md "$tok"
done
for tok in 'playos context' 'playos explain' 'playos mcp' 'playos-sdk-context-v1' \
           'playos-explain-v1' 'AGENTS.md' '--screenshot' 'screenshot_timeout' \
           '2024-11-05' 'sdk_context' 'sdk_session_screenshot' 'sdk_logs_local' \
           'screenshot_failed' '96 KiB' 'sdk_project_new' '131' 'recipes.md' \
           'sdk_asset_generate' '18' 'acceptance_timeout' 'require_session' \
           'playos-acceptance-v1'; do
    has_token docs/agent-api.md "$tok"
done
for tok in 'playos pkg package' 'playos pkg verify' 'playos store' 'playos publish' \
           'ed25519' '.pkgignore' 'invalid_signature' 'store verify' 'gpk-1' \
           'playos deploy' 'extract_package' 'playos pkg delta' \
           'playos pkg verify-delta' 'deltas.json' 'gpd-1'; do
    has_token docs/packaging.md "$tok"
done
for tok in 'PLAYOS_SDK' 'playos doctor' 'playos new' 'playos check' 'playos ci init' \
           'playos dev' 'playos profile' 'playos bench' 'playos crash' \
           'sdk fetch-emulator' 'sdk install' 'sdk use' 'playos lock update' \
           'cpp-game' 'rust-game' 'zig-game' 'SDL3 desktop' \
           'check-ffi-starters.sh' \
           'playos pkg delta' 'playos pkg verify-delta' 'deltas.json' \
           'WSL2' 'ADR-0026' 'sdk-manifest.json' 'checksums.sha256' \
           'validate-templates.sh' 'smoke.sh' 'playos deploy' 'WSLg' 'playos session' \
           '--profile session' 'build-host-deps.sh' 'session.md' 'playos asset check' 'assets.md' \
           'playos-asset-check-v1' 'playos context' 'playos explain' 'playos mcp' \
           'agent-api.md' 'AGENTS.md' '--screenshot' 'raylib-recipe' 'recipes.md' \
           'playos asset generate' 'playos new raylib-recipe' '--recipe' \
           'recipe.valid' 'game-recipe-v1'; do
    has_token docs/quickstart.md "$tok"
done
for tok in 'raylib' 'SDL3' 'cglm' 'licenses/'; do
    has_token docs/THIRD_PARTY_NOTICES.md "$tok"
done
for tok in 'raylib-2d-starter' 'cookbook.md' 'api-reference.md' 'troubleshooting.md' \
           'porting.md' 'ci.md'; do
    has_token docs/quickstart.md "$tok"
done
for tok in 'playos_lifecycle_poll' 'playos_storage_atomic_write' \
           'playos asset generate' 'recipes.md' 'raylib-recipe' 'game-recipe-v1' \
           'playos_cloud_supported' 'playos_perf_frame' 'playos_input_request_text' \
           'playos_power_get_quality_recommendation' 'PlayOSGameQuality' \
           'playos_input_get_controller_info' 'playos_input_set_rumble' \
           'PlayOSControllerInfo' 'playos_cloud_save_upload' \
           'playos_cloud_save_download' 'PLAYOS_CLOUD_SAVE_MAX_BYTES'; do
    has_token docs/cookbook.md "$tok"
done
for tok in 'playos_store_icon_path' 'playos_input_get_controller_state' \
           'playos_cloud_supported' 'playos_device_has_capability' \
           'playos_power_get_quality_recommendation' 'PlayOSGameQuality' \
           'playos_input_get_controller_info' 'playos_input_set_rumble' \
           'playos_input_stop_rumble' 'playos_input_haptics_supported' \
           'playos_input_controller_generation' 'PlayOSControllerInfo' \
           'playos_cloud_save_list' 'playos_cloud_save_upload' \
           'playos_cloud_save_download' 'playos_cloud_save_delete' \
           'playos_cloud_save_sync' 'PLAYOS_CLOUD_SAVE_MAX_BYTES'; do
    has_token docs/api-reference.md "$tok"
done
for tok in 'SDL3' 'C++' 'Rust' 'Zig' 'Godot' 'playos_sdl' 'game-window-contract.md'; do
    has_token docs/porting.md "$tok"
done
for tok in 'playos-ci' 'playos validate' 'playos check' 'playos test' 'playos ci init' \
           'playos-test-report-v1' 'playos pkg package' 'playos publish' 'PLAYOS_SDK' \
           'playos context' 'playos explain' 'playos mcp' 'agent-api.md' \
           '--acceptance' 'playos-acceptance-v1' 'session_smoke' 'package_verify' \
           'require-session' 'tiers.acceptance'; do
    has_token docs/ci.md "$tok"
done
for tok in 'PLAYOS_SDK' 'pkg-config' 'playos doctor' 'invalid_signature' \
           'api-reference.md' 'no_wayland_display' 'session_runtime_missing' \
           'unsupported_profile' 'session.md' 'unknown_code' 'screenshot_failed' \
           'screenshot_timeout' 'agent-api.md' 'timeout_s' 'recipe.valid' \
           'unknown_recipe' 'unknown_asset_kind' 'asset_write_failed' 'recipes.md' \
           '--acceptance' 'session_smoke' 'require-session' 'package_verify'; do
    has_token docs/troubleshooting.md "$tok"
done
for tok in 'Mesa 26.3.2' 'kernel 7.4' 'SDL3 3.4.20' '16 raylib samples' \
           'gl-wsi' 'raylib-game' 'raylib-2d-starter' 'raylib-recipe' 'sdl3-game' 'vulkan-wsi' 'PlayOSShaders.cmake' 'recipes.md' \
           'build-session.sh' 'session.md' 'session' 'sdk/session'; do
    has_token docs/graphics.md "$tok"
done
for tok in 'playos session' 'WLR_WL_OUTPUTS' 'PLAYOS_SESSION_ROOT' \
           'no_wayland_display' 'session_runtime_missing' 'WSL2' \
           'desktop-session.md' 'ADR-0027' 'sdk/scripts/build-session.sh' \
           'headless' '--screenshot' 'screenshot_timeout' 'screenshot_failed' \
           'agent-api.md' 'data/recipe.json'; do
    has_token docs/session.md "$tok"
done
lacks_token docs/graphics.md '26.1.6'
for tok in 'playos_sdl' 'SDL3' 'sdl3-game' 'Taisei' 'ports/taisei'; do
    has_token docs/sdl3-porting.md "$tok"
done
for tok in 'playos_cloud.h' 'cloud-demo' 'validate-manifest.py' 'leaderboards' 'achievements' 'playos_cloud_save_upload' 'playos_cloud_save_download' 'saves' 'conflict'; do
    has_token docs/cloud-services.md "$tok"
done
for tok in 'Platform Core' 'SDL3' 'raylib' 'templates/' 'docs/sdk.md' 'Planned' \
           'sdk/bin/playos' 'bin/playos" build' 'sdk/tests' 'playos pkg' \
           'docs/packaging.md' 'docs/quickstart.md' 'sdk-manifest.json' \
           'agent-api.md' 'playos context' 'playos mcp' 'Sprint 137' \
           'docs/recipes.md' 'raylib-recipe' 'playos asset generate' 'Sprint 138' \
           '--acceptance' 'playos-acceptance-v1' 'Sprint 139'; do
    has_token README.md "$tok"
done
for tok in 'Implemented surface' 'Planned' 'check-sdk-docs.sh' 'sdk/bin/playos' \
           'playos pkg' 'docs/packaging.md' 'sdk-manifest.json' \
           'docs/quickstart.md' 'agent-api.md' 'S137' 'docs/recipes.md' \
           'S138' 'recipe.valid' 'S139' 'acceptance.py' '--acceptance'; do
    has_token AGENTS.md "$tok"
done
for tpl in gl-wsi raylib-game raylib-2d-starter raylib-recipe sdl3-game vulkan-wsi; do
    has_token "templates/$tpl/README.md" 'PLAYOS_SDK'
    has_token "templates/$tpl/README.md" 'docs/graphics.md'
    has_token "templates/$tpl/README.md" 'bin/playos" build'
done
has_token templates/raylib-game/README.md 'raylib-playos'
has_token templates/raylib-2d-starter/README.md 'PLAYOS_SDK'
has_token templates/raylib-2d-starter/README.md 'playos_storage_get_saves_path'
has_token templates/gl-wsi/README.md 'gl46'
has_token templates/vulkan-wsi/README.md 'SPIR-V'
has_token templates/sdl3-game/README.md 'Meson'
has_token templates/sdl3-game/README.md 'playos_sdl'
has_token templates/cpp-game/README.md 'C++17'
has_token templates/cpp-game/README.md 'bin/playos" build'
has_token templates/raylib-recipe/README.md 'recipes.md'
has_token templates/raylib-recipe/README.md 'data/recipe.json'
has_token templates/raylib-recipe/README.md 'asset generate'
has_token templates/rust-game/README.md 'cargo'
has_token templates/zig-game/README.md 'zig'
has_token sdk/scripts/validate-templates.sh 'sdl3-game'
has_token sdk/scripts/validate-templates.sh 'raylib-2d-starter'
has_token sdk/scripts/validate-templates.sh 'raylib-recipe'
has_token sdk/scripts/smoke.sh 'check-cpp-headers.sh'
has_token sdk/scripts/check-cpp-headers.sh 'cpp_headers.cpp'
has_token .gitignore '!sdk/bin/playos'
has_token .gitignore '*.gpk'

# ── 5. Documented active script/template/scaffolding paths exist ─────────────
section "documented paths"
for f in README.md AGENTS.md docs/*.md templates/*/README.md; do
    [ -f "$f" ] || continue
    while IFS= read -r ref; do
        [ -n "$ref" ] || continue
        case "$ref" in
            *'*'*|*'<'*|*'>'*|*'{'*|*'}'*) continue ;;
            *-) continue ;;
        esac
        # trailing separator from brace-expanded prose (e.g. `scripts/build-{device,...}.sh`)
        case "$ref" in
            */) continue ;;
        esac
        rel="sdk/$ref"
        if [ ! -e "$rel" ]; then
            fail "$f: documented SDK path does not exist: $ref"
        fi
    done < <(grep -oE '(sdk/(scripts|cmake|meson|frameworks-src|perf|bin|py|tests)/[A-Za-z0-9_./-]+)' "$f" \
             | sed 's|^sdk/||' | grep -vE '^-$|/$' | sort -u)
done
# canonical template references must exist (all four are also required files above)
for tpl in gl-wsi raylib-game raylib-2d-starter raylib-recipe sdl3-game vulkan-wsi; do
    need_dir "templates/$tpl"
done
ok

# ── 5b. API reference symbol/header consistency ──────────────────────────────
section "API reference symbols"
API_INC="$ROOT/../playos-platform-api/include/playos"
if [ -d "$API_INC" ]; then
    if python3 - "$ROOT/docs/api-reference.md" "$ROOT/docs/cookbook.md" "$API_INC" <<'PY'
import re, sys, glob, os
api_doc, cook_doc, inc = sys.argv[1:]
headers = sorted(glob.glob(os.path.join(inc, 'playos*.h')))
syms = set()
for h in headers:
    txt = open(h, encoding='utf-8').read()
    txt = re.sub(r'/\*.*?\*/', '', txt, flags=re.S)
    syms |= set(re.findall(r'\b(playos_[a-z0-9_]+)\s*\(', txt))
api = open(api_doc, encoding='utf-8').read()
cook = open(cook_doc, encoding='utf-8').read()
missing_headers = [os.path.basename(h) for h in headers
                   if os.path.basename(h) not in api]
if missing_headers:
    print('api-reference missing headers: ' + ', '.join(missing_headers))
missing = sorted(s for s in syms if s not in api)
if missing:
    print('api-reference missing symbols: ' + ', '.join(missing))
doc_tokens = set(re.findall(r'\b(playos_[a-z0-9_]+)\b', api + '\n' + cook))
header_modules = {os.path.splitext(os.path.basename(h))[0] for h in headers}
unknown = sorted(t for t in doc_tokens
                 if t not in syms and t not in header_modules
                 and not t.startswith('playos_perf_') and t not in ('playos', 'playos_perf'))
if unknown:
    print('docs reference unknown playos_* symbols: ' + ', '.join(unknown))
if missing_headers or missing or unknown:
    sys.exit(1)
print(f'ok ({len(headers)} headers, {len(syms)} symbols)')
PY
    then ok; else fail "docs/api-reference.md/cookbook.md API symbol/header consistency failed"; fi
else
    note "playos-platform-api sibling not present; skipping API symbol check"
fi

# ── 6. Skill/sample checks (when sibling repos are present) ──────────────────
section "skills and samples (sibling checkouts)"
SKILLS="${PLAYOS_SKILLS_DIR:-$ROOT/../playos-skills}"
if [ -d "$SKILLS/skills/playos" ]; then
    need_file "$SKILLS/skills/playos/SKILL.md"
    need_file "$SKILLS/skills/playos/references/sdk.md"
    need_file "$SKILLS/skills/playos/references/raylib.md"
    need_file "$SKILLS/skills/playos/references/marketplace.md"
    need_file "$SKILLS/skills/playos/references/setup.md"
    for sk in "$SKILLS/skills/playos/SKILL.md" "$SKILLS"/skills/playos/references/*.md; do
        [ -f "$sk" ] || continue
        if scan_active "$sk" | grep -Eq "$STALE_RE"; then
            fail "$(basename "$sk"): active stale pre-S57 raylib path in playos-skills"
        else
            ok
        fi
    done
    has_token "$SKILLS/skills/playos/references/raylib.md" 'templates/raylib-game'
    has_token "$SKILLS/skills/playos/references/raylib.md" 'frameworks/raylib'
    has_token "$SKILLS/skills/playos/references/raylib.md" 'playos deploy'
    has_token "$SKILLS/skills/playos/references/device-debug.md" 'games deploy'
    for tok in 'gl-wsi' 'raylib-game' 'raylib-2d-starter' 'sdl3-game' 'vulkan-wsi' 'playos_cloud' 'playos_sdl' 'Meson' 'games deploy' \
               'playos context' 'playos explain' 'playos mcp' 'agent-api.md' \
               'playos-sdk-context-v1' 'playos-explain-v1' 'AGENTS.md' 'S137' \
               'game-recipe-v1' 'recipe.valid' 'playos asset generate' \
               'raylib-recipe' 'recipes.md' 'S138' '--acceptance' \
               'playos-acceptance-v1' 'session_smoke' 'Sprint 139'; do
        has_token "$SKILLS/skills/playos/references/sdk.md" "$tok"
    done
    has_token "$SKILLS/skills/playos/SKILL.md" 'playos mcp'
    has_token "$SKILLS/skills/playos/references/marketplace.md" 'store.playos.dev'
    if [ -f "$ROOT/../playos-refdistro/AGENTS.md" ]; then
        has_token "$ROOT/../playos-refdistro/AGENTS.md" 'playos-skills'
    fi
    if [ -d "$HOME/.kimi-code/skills" ]; then
        need_file "$HOME/.kimi-code/skills/playos/SKILL.md"
    else
        note "user skill install (~/.kimi-code/skills/playos) not present; skipping local skill check"
    fi
else
    note "sibling playos-skills not found; skipping canonical skill checks"
fi
SAMPLES="$ROOT/../playos-samples"
if [ -d "$SAMPLES" ]; then
    need_file "$SAMPLES/sdk-reference/README.md"
    has_token "$SAMPLES/sdk-reference/README.md" '2026-12-30'
    has_token "$SAMPLES/sdk-reference/README.md" 'scripts/build-device.sh'
    lacks_token "$SAMPLES/sdk-reference/README.md" '2026-09-22)'
    need_file "$SAMPLES/cloud-demo/README.md"
else
    note "sibling playos-samples not found; skipping sample README checks"
fi

# ── 7. Shell syntax (SDK scripts are POSIX #!/bin/sh; tools may be bash) ──────
section "shell syntax"
for f in sdk/scripts/*.sh tools/*.sh; do
    [ -f "$f" ] || continue
    case "$(head -n 1 "$f")" in
        *bash*) if bash -n "$f" 2>/dev/null; then ok; else fail "bash -n failed: $f"; fi ;;
        *)      if sh -n "$f" 2>/dev/null; then ok; else fail "sh -n failed: $f"; fi ;;
    esac
done
for f in sdk/scripts/*.sh; do
    [ "$(basename "$f")" = lib-meson-device.sh ] && continue
    if [ "$(head -n 1 "$f")" = '#!/bin/sh' ]; then ok; else
        fail "$f: expected #!/bin/sh shebang"
    fi
done

# ── 8. Python compile (in-memory, never writes __pycache__) ───────────────────
section "python syntax"
py_compile() {
    if python3 - "$1" <<'PY'
import sys
src = open(sys.argv[1], 'rb').read()
compile(src, sys.argv[1], 'exec')
PY
    then ok; else fail "python compile failed: $1"; fi
}
py_compile sdk/scripts/validate-manifest.py
py_compile sdk/bin/playos
while IFS= read -r f; do
    [ -n "$f" ] || continue
    py_compile "$f"
done < <(find sdk/py/playos_cli sdk/tests tools/playos-dev -maxdepth 3 -name '*.py' \
         -not -path '*/__pycache__/*' | sort)
if [ -x sdk/bin/playos ]; then ok; else fail "sdk/bin/playos is not executable"; fi
if [ "$(head -n 1 sdk/bin/playos)" = '#!/usr/bin/env python3' ]; then ok; else
    fail "sdk/bin/playos: expected #!/usr/bin/env python3 shebang"
fi

# ── 9. Git hygiene: no committed/staged pycache or generated SDK payload ─────
section "git hygiene"
if git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    bad_tracked=$(git -C "$ROOT" ls-files | grep -E '(__pycache__/|\.pyc$)' || true)
    if [ -z "$bad_tracked" ]; then ok; else
        fail "tracked Python cache files: $(printf '%s' "$bad_tracked" | tr '\n' ' ')"
    fi
    bad_staged=$(git -C "$ROOT" diff --cached --name-only | grep -E '(__pycache__/|\.pyc$)' || true)
    if [ -z "$bad_staged" ]; then ok; else
        fail "staged Python cache files: $(printf '%s' "$bad_staged" | tr '\n' ' ')"
    fi
    generated=$(git -C "$ROOT" ls-files sdk/toolchain sdk/lib sdk/include \
        sdk/desktop sdk/frameworks sdk/share 2>/dev/null || true)
    if [ -z "$generated" ]; then ok; else
        fail "generated SDK payload tracked: $(printf '%s' "$generated" | head -5 | tr '\n' ' ')"
    fi
    pc_tracked=$(git -C "$ROOT" ls-files sdk/pkgconfig | grep -v '^sdk/pkgconfig/playos\.pc$' || true)
    if [ -z "$pc_tracked" ]; then ok; else
        fail "generated pkg-config files tracked: $(printf '%s' "$pc_tracked" | tr '\n' ' ')"
    fi
    if git -C "$ROOT" check-ignore -q sdk/bin/playos; then
        fail "sdk/bin/playos is ignored by .gitignore"
    else
        ok
    fi
else
    note "not a git checkout; skipping tracked/staged artifact checks"
fi

# ── 10. Template manifests + workflow wiring ──────────────────────────────────
section "manifests and workflow"
for tpl in gl-wsi raylib-game raylib-2d-starter raylib-recipe cpp-game sdl3-game vulkan-wsi rust-game zig-game; do
    if python3 sdk/scripts/validate-manifest.py "templates/$tpl/manifest.json" "templates/$tpl" >/dev/null 2>&1; then
        ok
    else
        fail "validate-manifest.py rejected templates/$tpl/manifest.json"
    fi
done
need_file .github/workflows/sdk-verify.yml
has_token .github/workflows/sdk-verify.yml 'check-sdk-docs.sh'
has_token .github/workflows/sdk-verify.yml 'unittest'
has_token .github/workflows/sdk-verify.yml 'sdk/bin/playos'
has_token .github/workflows/sdk-verify.yml 'pkg package'
has_token .github/workflows/sdk-verify.yml 'store verify'
has_token .github/workflows/sdk-verify.yml 'sdk-manifest.json'
has_token .github/workflows/sdk-verify.yml 'playos-dev'
has_token .github/workflows/sdk-verify.yml 'playos check'
has_token .github/workflows/sdk-verify.yml 'ci init'
has_token .github/workflows/sdk-verify.yml 'playos dev'
has_token .github/workflows/sdk-verify.yml 'sdk fetch-emulator'
has_token .github/workflows/sdk-verify.yml 'lock update'
has_token .github/workflows/sdk-verify.yml 'sdk list'
has_token .github/workflows/sdk-verify.yml 'check-ffi-starters.sh'

printf '\ncheck-sdk-docs: %d checks, %d failure(s)\n' "$checks" "$fails"
[ "$fails" -eq 0 ]
