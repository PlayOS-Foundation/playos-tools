#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Build the PlayOS Taisei Project game bundle using only the PlayOS SDK
# (Sprint 107).
#
# Usage:
#   PATH=<refdistro>/output/<target>/host/bin:$PATH ports/taisei/build.sh
#
# Environment:
#   PLAYOS_SDK          SDK root (default: <playos-tools>/sdk)
#   PLAYOS_TAISEI_CACHE cache root holding src/ (default: ~/.cache/playos-taisei)
#   PLAYOS_TAISEI_OUT   output directory (default: ports/taisei/out, gitignored)
#
# Output:
#   <out>/org.taisei-project.taisei/           game bundle
#   <out>/org.taisei-project.taisei.build-info.txt
#
# Host prerequisites (checked up front): Meson >= 1.10 with Python that has
# compression.zstd or backports.zstd, ninja, git, a host pkg-config, and the
# exported SDK toolchain + SDL3 framework. Buildroot host/bin provides Meson
# 1.12.1, Python 3.15 (stdlib compression.zstd) and ninja; its pkg-config
# wrapper injects a sysroot and is deliberately skipped.

set -euo pipefail

script_dir=$(cd "$(dirname "$0")" && pwd)
repo_root=$(cd "$script_dir/../.." && pwd)
sdk=${PLAYOS_SDK:-$repo_root/sdk}
game_id=org.taisei-project.taisei
cache_root=${PLAYOS_TAISEI_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/playos-taisei}
out_dir=${PLAYOS_TAISEI_OUT:-$script_dir/out}
work_dir=$cache_root/work
src_dir=$cache_root/src
meson_dir=$work_dir/meson
stage_dir=$work_dir/stage
bundle=$out_dir/$game_id

fail() { echo "error: $*" >&2; exit 1; }
note() { echo "==> $*"; }

# shellcheck source=./VERSION.lock
. "$script_dir/VERSION.lock"

# ── SDK and host prerequisite checks ──────────────────────────────────────
[ -f "$script_dir/manifest.json" ] || fail "manifest.json missing"
[ -x "$sdk/toolchain/bin/x86_64-buildroot-linux-musl-gcc" ] \
    || fail "SDK musl toolchain missing under $sdk (run playos-refdistro/scripts/export-sdk.sh)"
[ -f "$sdk/frameworks/sdl3/pkgconfig/sdl3.pc" ] \
    || fail "SDK SDL3 framework missing under $sdk/frameworks/sdl3"
[ -f "$sdk/meson/playos-cross.ini.in" ] \
    || fail "SDK Meson cross-file template missing under $sdk/meson"

command -v meson >/dev/null 2>&1 || fail "meson not found on PATH (need Meson >= 1.10; see playos-tools/docs/sdk.md)"
meson_version=$(meson --version 2>/dev/null || true)
IFS=. read -r meson_major meson_minor _ <<< "$meson_version"
case "${meson_major:-x}${meson_minor:-x}" in
    *[!0-9]*|xx) fail "could not parse Meson version '$meson_version'" ;;
esac
if [ "$meson_major" -lt 1 ] || { [ "$meson_major" -eq 1 ] && [ "$meson_minor" -lt 10 ]; }; then
    fail "Meson >= 1.10 required for the Taisei build (found $meson_version)"
fi

command -v python3 >/dev/null 2>&1 || fail "python3 not found on PATH"
python_version=$(python3 --version 2>&1 | awk '{print $2}')
python_zstd_module=$(python3 - <<'PY' || true
try:
    from compression.zstd import ZstdCompressor  # noqa: F401
    print("compression.zstd")
except Exception:
    try:
        from backports.zstd import ZstdCompressor  # noqa: F401
        print("backports.zstd")
    except Exception:
        pass
PY
)
[ -n "$python_zstd_module" ] \
    || fail "python3 $python_version lacks compression.zstd/backports.zstd (Taisei package_data needs it; use Buildroot host python3 >= 3.14)"

command -v ninja >/dev/null 2>&1 || fail "ninja not found on PATH"
ninja_version=$(ninja --version)
command -v git >/dev/null 2>&1 || fail "git not found on PATH"

# Pick a host pkg-config that does not inject a sysroot. Buildroot's
# output/<target>/host/bin/pkg-config wrapper sets DEFAULT_PKG_CONFIG_SYSROOT_DIR
# and would prefix SDK-relative -I/-L paths with the Buildroot sysroot.
pkg_config_bin=""
pkg_configs=()
IFS=: read -r -a path_dirs <<< "$PATH:/usr/bin:/bin"
for d in "${path_dirs[@]}"; do
    [ -n "$d" ] || continue
    candidate="$d/pkg-config"
    [ -x "$candidate" ] || continue
    pkg_configs+=("$candidate")
done
for candidate in "${pkg_configs[@]}"; do
    if grep -qs "DEFAULT_PKG_CONFIG_SYSROOT_DIR" "$candidate" 2>/dev/null; then
        continue
    fi
    if env -u PKG_CONFIG_SYSROOT_DIR \
        PKG_CONFIG_LIBDIR="$sdk/pkgconfig" \
        PKG_CONFIG_PATH="$sdk/frameworks/sdl3/pkgconfig" \
        "$candidate" --exists sdl3 2>/dev/null; then
        cflags=$(env -u PKG_CONFIG_SYSROOT_DIR \
            PKG_CONFIG_LIBDIR="$sdk/pkgconfig" \
            PKG_CONFIG_PATH="$sdk/frameworks/sdl3/pkgconfig" \
            "$candidate" --cflags sdl3 2>/dev/null || true)
        case "$cflags" in
            *sysroot*) continue ;;
        esac
        pkg_config_bin=$candidate
        break
    fi
done
[ -n "$pkg_config_bin" ] \
    || fail "no usable host pkg-config found (none resolves SDK sdl3 without a sysroot)"
pkg_config_version=$("$pkg_config_bin" --version 2>/dev/null || echo unknown)

export PKG_CONFIG_LIBDIR="$sdk/pkgconfig"
export PKG_CONFIG_PATH="$sdk/frameworks/sdl3/pkgconfig"
unset PKG_CONFIG_SYSROOT_DIR || true

# Assert the SDK framework provides the pinned dependency versions.
for spec in "sdl3:$SDK_SDL3_VERSION" "cglm:$SDK_CGLM_VERSION" "opusfile:$SDK_OPUSFILE_VERSION"; do
    dep=${spec%%:*}
    want=${spec#*:}
    [ -n "$want" ] || continue
    got=$("$pkg_config_bin" --modversion "$dep" 2>/dev/null || true)
    [ "$got" = "$want" ] \
        || fail "SDK pkg-config $dep version is '${got:-missing}', expected $want (re-export the SDK)"
done

note "host tools: meson $meson_version, python $python_version ($python_zstd_module), ninja $ninja_version, $pkg_config_bin $pkg_config_version"
note "SDK: $sdk"

# ── Fetch/verify pinned upstream (git tag + submodules, cached outside git) ─
if [ ! -d "$src_dir/.git" ]; then
    note "cloning $TAISEI_REPO $TAISEI_TAG into $src_dir"
    mkdir -p "$cache_root"
    git clone --branch "$TAISEI_TAG" --depth 1 "$TAISEI_REPO" "$src_dir" \
        || fail "could not clone $TAISEI_REPO $TAISEI_TAG"
fi
head_commit=$(git -C "$src_dir" rev-parse HEAD 2>/dev/null || true)
if [ "$head_commit" != "$TAISEI_COMMIT" ]; then
    git -C "$src_dir" fetch --depth 1 "$TAISEI_REPO" \
        "refs/tags/$TAISEI_TAG:refs/tags/$TAISEI_TAG" >/dev/null 2>&1 || true
    git -C "$src_dir" checkout --detach "$TAISEI_COMMIT" \
        || fail "could not check out $TAISEI_COMMIT in $src_dir"
fi
head_commit=$(git -C "$src_dir" rev-parse HEAD)
[ "$head_commit" = "$TAISEI_COMMIT" ] \
    || fail "upstream HEAD $head_commit does not match pinned $TAISEI_COMMIT"

for spec in \
    "external/basis_universal:$TAISEI_SUBMODULE_BASIS_UNIVERSAL" \
    "external/gamecontrollerdb:$TAISEI_SUBMODULE_GAMECONTROLLERDB" \
    "external/koishi:$TAISEI_SUBMODULE_KOISHI"; do
    sub=${spec%%:*}
    want=${spec#*:}
    got=$(git -C "$src_dir/$sub" rev-parse HEAD 2>/dev/null || true)
    if [ "$got" != "$want" ]; then
        git -C "$src_dir" submodule update --init --depth 1 -- "$sub" \
            || fail "could not initialize submodule $sub"
        got=$(git -C "$src_dir/$sub" rev-parse HEAD)
    fi
    [ "$got" = "$want" ] \
        || fail "submodule $sub is at $got, expected $want"
done
git -C "$src_dir" describe --tags --exact-match >/dev/null 2>&1 \
    || fail "pinned commit is not exactly at $TAISEI_TAG"
[ "$(git -C "$src_dir" describe --tags --exact-match)" = "$TAISEI_TAG" ] \
    || fail "pinned commit tag mismatch (expected $TAISEI_TAG)"

# ── Optional local patches (applied to a copy so the cache stays pristine) ──
shopt -s nullglob
patches=("$script_dir"/patches/*.patch)
shopt -u nullglob
build_src=$src_dir
if [ ${#patches[@]} -gt 0 ]; then
    build_src=$work_dir/src
    note "applying ${#patches[@]} patch(es) to $build_src"
    rm -rf "$build_src"
    cp -a --reflink=auto "$src_dir" "$build_src"
    for patch in "${patches[@]}"; do
        note "patch: $(basename "$patch")"
        git -C "$build_src" apply --whitespace=nowarn "$patch" \
            || fail "patch failed: $patch"
    done
    # The patched tree is dirty, so git describe would yield v1.4.6-dirty;
    # pin the release version through Taisei's .VERSION override.
    printf '%s\n' "$TAISEI_VERSION" > "$build_src/.VERSION"
fi

# ── Clean build tree + cross file ─────────────────────────────────────────
mkdir -p "$work_dir" "$out_dir"
rm -rf "$meson_dir" "$stage_dir" "$bundle"
mkdir -p "$stage_dir"

cross_file=$work_dir/playos-cross.ini
sdk_esc=$(printf '%s' "$sdk" | sed 's/[&|]/\\&/g')
pc_esc=$(printf '%s' "$pkg_config_bin" | sed 's/[&|]/\\&/g')
sed -e "s|@PLAYOS_SDK@|$sdk_esc|g" \
    -e "s|^pkg-config = 'pkg-config'\$|pkg-config = '$pc_esc'|" \
    "$sdk/meson/playos-cross.ini.in" > "$cross_file"
grep -q "^pkg-config = '$pc_esc'\$" "$cross_file" \
    || fail "failed to substitute pkg-config in $cross_file"

# ── Configure, compile and install (SDK musl + SDK SDL3 framework only) ────
# See VERSION.lock for the allocator/lto/default_library rationale.
note "configuring Taisei $TAISEI_TAG"
meson setup "$meson_dir" "$build_src" \
    --cross-file "$cross_file" \
    --prefix "$stage_dir" \
    --wrap-mode nofallback \
    -Dr_gl33=enabled \
    -Dr_gles30=disabled \
    -Dr_sdlgpu=disabled \
    -Dr_null=disabled \
    -Dr_default=gl33 \
    -Da_sdl=enabled \
    -Da_null=enabled \
    -Da_default=sdl \
    -Ddeveloper=false \
    -Ddocs=disabled \
    -Dtests=disabled \
    -Dgamemode=disabled \
    -Duse_libcrypto=disabled \
    -Dshader_transpiler=disabled \
    -Dinstall_relocatable=enabled \
    -Dpackage_data=enabled \
    -Dbuildtype=release \
    -Dstrip=true \
    -Dallocator=libc \
    -Ddefault_library=shared \
    -Dkoishi:default_library=static

# Verify the resolved project version and SDK-only dependency graph.
python3 - "$meson_dir" "$sdk" "$TAISEI_VERSION" <<'PY'
import json
import os
import sys

meson_dir, sdk, want_version = sys.argv[1:4]
info_dir = os.path.join(meson_dir, "meson-info")
project = json.load(open(os.path.join(info_dir, "intro-projectinfo.json")))
version = project["version"].lstrip("v")
if version != want_version:
    raise SystemExit(
        f"Taisei version resolved to {version!r}, expected {want_version!r} "
        "(git-less fallback to v1.4.5?)"
    )

deps = {d["name"]: d for d in json.load(open(os.path.join(info_dir, "intro-dependencies.json")))}


def require(name, exact=None):
    dep = deps.get(name)
    if dep is None:
        raise SystemExit(f"required dependency {name} missing from Meson graph")
    if exact is not None and dep.get("version") != exact:
        raise SystemExit(f"dependency {name} version {dep.get('version')!r} != {exact!r}")
    return dep


sdl = require("sdl3", "3.4.20")
sdl_link = " ".join(sdl.get("link_args", []))
framework = os.path.join(sdk, "frameworks", "sdl3")
if framework not in sdl_link:
    raise SystemExit(f"sdl3 did not resolve from the SDK framework: {sdl_link}")
require("cglm", "0.9.7")
require("opusfile", "0.12")
for name in ("vorbis", "libvorbis", "mimalloc"):
    if name in deps:
        raise SystemExit(f"unexpected dependency {name} in Meson graph")

subprojects = os.path.join(meson_dir, "subprojects")
found = set(os.listdir(subprojects)) if os.path.isdir(subprojects) else set()
unexpected = found - {"basis_universal", "glad", "koishi"}
if unexpected:
    raise SystemExit(f"unexpected subproject/wrap directory: {sorted(unexpected)}")

checkable = ["freetype2", "libpng", "libwebp", "zlib", "libzstd", "libunibreak", "opusfile"]
print("resolved dependencies:", ", ".join(f"{n} {deps[n]['version']}" for n in checkable))
print(f"taisei version: {version}; sdl3: {sdl['version']} from {sdl_link}")
PY

note "compiling (this takes a few minutes)"
meson compile -C "$meson_dir" -j "${PLAYOS_TAISEI_JOBS:-$(nproc 2>/dev/null || echo 4)}"
note "installing to stage"
meson install -C "$meson_dir"

# ── Build the bin/game wrapper (SDK musl) and assemble the bundle ──────────
mkdir -p "$stage_dir/bin"
"$sdk/toolchain/bin/x86_64-buildroot-linux-musl-gcc" \
    -std=c99 -O2 -Wall -Wextra -Wpedantic -s \
    -o "$stage_dir/bin/game" "$script_dir/wrapper/game.c"

mkdir -p "$bundle/assets"
cp -a "$stage_dir/." "$bundle/"
cp "$script_dir/manifest.json" "$bundle/manifest.json"
cp "$script_dir/assets/icon.png" "$bundle/assets/icon.png"
find "$bundle" -type d -exec chmod 755 {} +
find "$bundle" -type f -exec chmod 644 {} +
chmod 755 "$bundle/bin/game" "$bundle/taisei"

# ── Static bundle validation ──────────────────────────────────────────────
readelf_bin=$sdk/toolchain/bin/x86_64-buildroot-linux-musl-readelf

needed_of() {
    "$readelf_bin" -d "$1" | sed -n 's/.*(NEEDED).*Shared library: \[\(.*\)\]/\1/p' | LC_ALL=C sort
}
interp_of() {
    "$readelf_bin" -l "$1" | sed -n 's/.*Requesting program interpreter: \(.*\)\]/\1/p'
}

for elf in "$bundle/taisei" "$bundle/bin/game"; do
    interp=$(interp_of "$elf")
    case "$interp" in
        *ld-musl-x86_64.so.1*) ;;
        *) fail "$(basename "$elf") is not a musl executable (interpreter: '${interp:-none}')" ;;
    esac
done

allowed_libs="
libc.so
libm.so
libpthread.so
libdl.so
librt.so
libgcc_s.so.1
libstdc++.so.6
libSDL3.so.0
libplayos.so.0
libfreetype.so.6
libpng16.so.16
libwebp.so.7
libsharpyuv.so.0
libz.so.1
libzstd.so.1
libopus.so.0
libopusfile.so.0
libogg.so.0
libunibreak.so.8
libGL.so.1
libEGL.so.1
libGLESv2.so.2
libwayland-client.so.0
libasound.so.2
libxkbcommon.so.0
"
for elf in "$bundle/taisei" "$bundle/bin/game"; do
    while IFS= read -r lib; do
        [ -n "$lib" ] || continue
        case $'\n'"$allowed_libs"$'\n' in
            *$'\n'"$lib"$'\n'*) ;;
            *) fail "$(basename "$elf") needs disallowed library: $lib" ;;
        esac
    done < <(needed_of "$elf")
done
[ "$(needed_of "$bundle/taisei" | grep -c '^libSDL3')" -eq 1 ] \
    || fail "taisei must link exactly one libSDL3.so.0"
needed_of "$bundle/taisei" | grep -qx 'libSDL3.so.0' \
    || fail "taisei does not link the image libSDL3.so.0"
needed_of "$bundle/taisei" | grep -qx 'libplayos.so.0' \
    || fail "taisei does not link the image libplayos.so.0"
if [ "$(needed_of "$bundle/bin/game" | grep -v '^libc.so$' | wc -l)" -ne 0 ]; then
    fail "bin/game must only need libc.so"
fi

# No host/build paths in the shipped ELFs and no symlinks escaping the bundle.
for elf in "$bundle/taisei" "$bundle/bin/game"; do
    if strings "$elf" | grep -Eq '/(home|tmp|root)/|playos-refdistro|playos-tools/sdk'; then
        fail "$(basename "$elf") embeds a host/build path"
    fi
done
while IFS= read -r link; do
    target=$(readlink "$link")
    case "$target" in
        /*) fail "absolute symlink in bundle: $link -> $target" ;;
    esac
done < <(find "$bundle" -type l)

[ -f "$bundle/COPYING.txt" ] || fail "bundle missing COPYING.txt"
[ -f "$bundle/data/00-taisei.zip" ] || fail "bundle missing data/00-taisei.zip"
[ -f "$bundle/data/gamecontrollerdb.txt" ] || fail "bundle missing data/gamecontrollerdb.txt"
ls "$bundle"/data/*l10n*.zip >/dev/null 2>&1 || fail "bundle missing l10n zip"

python3 - "$bundle" "$TAISEI_VERSION" <<'PY'
import json
import os
import sys

bundle, version = sys.argv[1:3]
manifest = json.load(open(os.path.join(bundle, "manifest.json")))
required = ("id", "name", "version", "executable", "api_version", "architecture")
missing = [k for k in required if k not in manifest]
if missing:
    raise SystemExit(f"manifest missing required fields: {missing}")
if manifest["id"] != "org.taisei-project.taisei":
    raise SystemExit(f"unexpected id: {manifest['id']}")
if manifest["id"] != os.path.basename(bundle.rstrip("/")):
    raise SystemExit("manifest id must equal the bundle directory name")
if manifest["version"] != version:
    raise SystemExit(f"manifest version {manifest['version']} != {version}")
if manifest["executable"] != "bin/game":
    raise SystemExit(f"unexpected executable: {manifest['executable']}")
if manifest["api_version"] != 1 or manifest["architecture"] != "x86_64":
    raise SystemExit("manifest api_version/architecture mismatch")
if manifest.get("graphics") != "gl33" or manifest.get("controllers") is not True \
        or manifest.get("network") is not False:
    raise SystemExit("manifest graphics/controllers/network mismatch")
exe = os.path.join(bundle, manifest["executable"])
if not (os.path.isfile(exe) and os.access(exe, os.X_OK)):
    raise SystemExit("manifest executable missing or not executable")
icon = os.path.join(bundle, manifest.get("icon", ""))
if not os.path.isfile(icon):
    raise SystemExit("manifest icon missing")
print(f"manifest ok: {manifest['id']} {manifest['version']} ({manifest['graphics']})")
PY

if find "$bundle" -type f -perm /002 | grep -q .; then
    fail "bundle contains world-writable files"
fi

# ── Build evidence (used for the two-build comparison) ─────────────────────
build_info=$out_dir/$game_id.build-info.txt
{
    echo "game_id=$game_id"
    echo "taisei_version=$TAISEI_VERSION"
    echo "taisei_commit=$TAISEI_COMMIT"
    echo "host_meson=$meson_version"
    echo "host_python=$python_version ($python_zstd_module)"
    echo "host_ninja=$ninja_version"
    echo "host_pkg_config=$pkg_config_bin ($pkg_config_version)"
    echo "sdk=$sdk"
    echo "--- files ---"
    (cd "$bundle" && find . -type f -printf '%p\t%s\n' | LC_ALL=C sort)
    echo "--- needed: taisei ---"
    needed_of "$bundle/taisei"
    echo "--- needed: bin/game ---"
    needed_of "$bundle/bin/game"
} > "$build_info"

note "bundle: $bundle ($(du -sh "$bundle" | cut -f1))"
note "build info: $build_info"
