# SPDX-License-Identifier: MIT
"""SDK and host prerequisite checks for `playos doctor`."""

import os
import subprocess
from pathlib import Path

from . import host, lock, sdk_manifest
from .sdk_info import (api_version_from_header, resolve_refdistro_dir,
                       resolve_templates_dir, resolve_sdk_root, sdk_exported)
from .templates import template_ids


def _which(name, path_env):
    for d in path_env.split(os.pathsep):
        if not d:
            continue
        p = Path(d) / name
        if p.is_file() and os.access(str(p), os.X_OK):
            return str(p)
    return None


def run(sdk_root=None, templates_dir=None, env=None, which=None,
        verify_checksums=False, project=None, host_platform=None):
    env = dict(os.environ if env is None else env)
    sdk_root = Path(sdk_root) if sdk_root else resolve_sdk_root(env)[0]
    path_env = env.get("PATH", "")
    if which is None:
        which = lambda name: _which(name, path_env)

    checks = []

    def add(name, ok, required, detail=""):
        checks.append({"name": name, "ok": bool(ok), "required": bool(required),
                       "detail": detail})

    if host_platform is None:
        hp = host.detect(env=env)
    elif isinstance(host_platform, dict):
        hp = host_platform
    else:
        hp = host.detect(platform_name=host_platform[0],
                         machine=host_platform[1], env=env)
    add("host_platform", hp.get("ok", False), True,
        hp.get("detail", "unknown host")
        + (f"; {hp['guidance']}" if hp.get("guidance") else ""))
    add("host_python", hp.get("python_ok", True), True,
        f"Python {hp.get('python', '?')}")
    add("sdk_root", sdk_root.is_dir(), True, str(sdk_root))
    toolchain = sdk_root / "toolchain" / "bin" / "x86_64-buildroot-linux-musl-gcc"
    add("toolchain", toolchain.is_file(), True,
        str(toolchain) if toolchain.is_file() else
        "missing; run playos-refdistro/scripts/export-sdk.sh")
    add("pkgconfig_playos", (sdk_root / "pkgconfig" / "playos.pc").is_file(), True,
        str(sdk_root / "pkgconfig" / "playos.pc"))
    add("headers_playos", (sdk_root / "include" / "playos" / "playos.h").is_file(), True,
        str(sdk_root / "include" / "playos" / "playos.h"))
    add("desktop_shim",
        (sdk_root / "desktop" / "install" / "lib" / "libplayos.so").is_file(), True,
        str(sdk_root / "desktop" / "install"))
    api_major, api_minor = api_version_from_header(sdk_root)
    add("api_version", api_major is not None, False,
        f"PLAYOS_API_VERSION {api_major}.{api_minor}" if api_major is not None
        else "not exported (include/playos/playos.h missing)")
    add("raylib_framework",
        (sdk_root / "frameworks" / "raylib" / "lib" / "libraylib.so").is_file(), False,
        str(sdk_root / "frameworks" / "raylib"))
    add("sdl3_framework",
        (sdk_root / "frameworks" / "sdl3" / "pkgconfig" / "sdl3.pc").is_file(), False,
        str(sdk_root / "frameworks" / "sdl3"))

    if templates_dir:
        tdir = Path(templates_dir)
        found = tdir if tdir.is_dir() else None
    else:
        found, searched = resolve_templates_dir(sdk_root, env)
    if found is None:
        add("templates", False, True, "templates directory not found")
    else:
        missing = [t for t in template_ids() if not (found / t).is_dir()]
        add("templates", not missing, True,
            f"{found}" + (f" (missing: {', '.join(missing)})" if missing else ""))

    manifest_path, _searched = sdk_manifest.find_manifest(sdk_root)
    manifest_obj = None
    manifest_errors = []
    manifest_schema_ok = False
    if manifest_path is None:
        add("sdk_manifest", False, False,
            "sdk-manifest.json not found (workspace export or legacy SDK)")
    else:
        manifest_obj, parse_errors = sdk_manifest.read_manifest_file(manifest_path)
        if parse_errors:
            manifest_errors = parse_errors
        elif not isinstance(manifest_obj, dict):
            manifest_errors = [{"code": "invalid_manifest", "field": None,
                                "message": "manifest must be a JSON object"}]
        else:
            manifest_errors = sdk_manifest.validate_manifest(manifest_obj)
            if not manifest_errors:
                manifest_schema_ok = True
                manifest_errors = sdk_manifest.cross_check_manifest(
                    manifest_obj, sdk_root, manifest_path.parent,
                    templates_dir=found)
        if manifest_errors:
            detail = "; ".join(f"{e.get('code')}: {e.get('message', '')}" for e in manifest_errors[:5])
            if len(manifest_errors) > 5:
                detail += f" (+{len(manifest_errors) - 5} more)"
            add("sdk_manifest", False, True, detail)
        else:
            inv = manifest_obj["inventory"]
            fws = ",".join(manifest_obj["frameworks"]) or "-"
            add("sdk_manifest", True, True,
                f"sdk {manifest_obj['sdk_version']} channel "
                f"{manifest_obj['image_channel']} api "
                f"{manifest_obj['playos_api_version']}."
                f"{manifest_obj['playos_api_version_minor']} frameworks {fws} "
                f"templates {len(manifest_obj['templates'])} inventory "
                f"{inv['file_count']} files/{inv['total_bytes']} bytes")
    if verify_checksums:
        if manifest_path is None:
            add("sdk_manifest_checksums", False, True,
                "cannot verify checksums: sdk-manifest.json not found")
        elif not manifest_schema_ok or not isinstance(manifest_obj, dict):
            add("sdk_manifest_checksums", False, True,
                "cannot verify checksums: sdk manifest invalid")
        else:
            cerrors = sdk_manifest.verify_checksums(manifest_obj,
                                                    manifest_path.parent)
            if cerrors:
                detail = "; ".join(f"{e.get('code')}: {e.get('message', '')}" for e in cerrors[:5])
                if len(cerrors) > 5:
                    detail += f" (+{len(cerrors) - 5} more)"
                add("sdk_manifest_checksums", False, True, detail)
            else:
                count = len(sdk_manifest.iter_regular_files(manifest_path.parent))
                add("sdk_manifest_checksums", True, True,
                    f"checksums.sha256 verified ({count} files)")

    for name, required, note in (
        ("cmake", True, "needed for CMake templates"),
        ("pkg-config", True, "needed for pkg-config checks"),
        ("meson", False, "needed for sdl3-game (Meson)"),
        ("ninja", False, "needed for sdl3-game (Meson)"),
        ("wayland-scanner", False, "needed for gl-wsi"),
        ("glslangValidator", False, "needed for vulkan-wsi SPIR-V"),
        ("cc", False, "needed for the desktop profile"),
    ):
        path = which(name)
        add("host_" + name.replace("-", "_"), path is not None, required,
            path or f"{name} not found on PATH ({note})")

    pc = which("pkg-config")
    exported = sdk_exported(sdk_root) and (sdk_root / "pkgconfig" / "playos.pc").is_file()
    if pc and exported:
        iso_env = dict(env)
        iso_env["PKG_CONFIG_LIBDIR"] = str(sdk_root / "pkgconfig")
        iso_env["PKG_CONFIG_PATH"] = ""
        iso_env["PKG_CONFIG_SYSROOT_DIR"] = ""
        try:
            res = subprocess.run([pc, "--exists", "playos"], env=iso_env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            iso_ok = res.returncode == 0
        except OSError:
            iso_ok = False
        add("pkgconfig_isolation", iso_ok, True,
            "isolated pkg-config resolves playos" if iso_ok
            else "isolated pkg-config could not resolve playos")
    else:
        add("pkgconfig_isolation", False, False,
            "skipped: SDK not exported or pkg-config missing")

    host_env = dict(env)
    for key in ("PKG_CONFIG_LIBDIR", "PKG_CONFIG_PATH", "PKG_CONFIG_SYSROOT_DIR"):
        host_env.pop(key, None)
    if pc:
        for name in ("egl", "glesv2", "gl", "vulkan", "wayland-client", "alsa"):
            try:
                res = subprocess.run([pc, "--exists", name], env=host_env,
                                     stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
                ok = res.returncode == 0
            except OSError:
                ok = False
            add("host_pkgconfig_" + name.replace("-", "_"), ok, False,
                "host development package present" if ok else
                f"missing host {name} pkg-config (see playos-refdistro/scripts/setup-ubuntu.sh)")
    else:
        add("host_dev_libs", False, False,
            "pkg-config not available; cannot check host graphics/audio packages")

    desktopsdl = sdk_root / "frameworks" / "sdl3" / "desktop"
    desktop_ok = (
        (desktopsdl / "pkgconfig" / "sdl3.pc").is_file()
        and (desktopsdl / "lib" / "libplayos_sdl.a").is_file()
        and (sdk_root / "desktop" / "install" / "pkgconfig" / "playos.pc").is_file()
    )
    if desktop_ok:
        add("sdl3_desktop", True, False,
            f"{desktopsdl} (host SDL3 + playos_sdl bridge)")
    else:
        host_ok = False
        if pc:
            try:
                res = subprocess.run([pc, "--exists", "sdl3", "playos-sdl"],
                                     env=host_env, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
                host_ok = res.returncode == 0
            except OSError:
                host_ok = False
        add("sdl3_desktop", host_ok, False,
            "host sdl3/playos-sdl pkg-config present" if host_ok else
            "desktop SDL3 framework missing; run export-sdk.sh or install host "
            "sdl3 + playos-sdl pkg-config")

    # Sprint 135: desktop-hosted session runtime payload + parent Wayland display
    session_bin = sdk_root / "session" / "bin"
    session_bins_present = all(
        (session_bin / name).is_file()
        for name in ("playos-session", "playos-compositor", "playos-shell"))
    if session_bins_present:
        add("session_runtime", True, False,
            f"{session_bin} (playos-session, compositor, shell, overlay)")
    else:
        add("session_runtime", False, False,
            "session payload missing; run playos-refdistro/scripts/build-host-session.sh "
            "(needs /opt/playos-deps) or export-sdk.sh with host deps")
    if env.get("WAYLAND_DISPLAY"):
        add("session_display", True, False,
            f"parent Wayland display {env.get('WAYLAND_DISPLAY')}")
    else:
        add("session_display", False, False,
            "WAYLAND_DISPLAY not set (`playos session` needs a Wayland desktop or WSLg)")

    refdistro = resolve_refdistro_dir(sdk_root, env)
    add("refdistro", refdistro is not None, False,
        str(refdistro) if refdistro else
        "not found (set PLAYOS_REFDISTRO; needed for emulator runs)")
    if refdistro:
        img = refdistro / "output" / "emulator"
        add("emulator_image", img.is_dir(), False,
            str(img) if img.is_dir() else
            f"not built ({img}); run make emulator-build in playos-refdistro")

    if project:
        try:
            lock_res = lock.check_project(project, sdk_root=sdk_root, env=env)
        except Exception as exc:  # noqa: BLE001 - report as a doctor check
            add("project_lock", False, True, str(exc))
        else:
            if lock_res.get("errors"):
                detail = "; ".join(
                    f"{e.get('code')}: {e.get('message', '')}"
                    for e in lock_res["errors"][:5])
                add("project_lock", False, True, detail)
            elif lock_res.get("status") == "missing":
                add("project_lock", True, False,
                    "no playos.lock.json (legacy project; run 'playos lock update')")
            else:
                lk = lock_res.get("lock") or {}
                detail = (f"{lock_res.get('lock_path')} ok (sdk "
                          f"{lk.get('sdk_version')}, api "
                          f"{lk.get('playos_api_version')}."
                          f"{lk.get('playos_api_version_minor')})")
                if lock_res.get("warnings"):
                    detail += "; " + "; ".join(lock_res["warnings"])
                add("project_lock", True, True, detail)

    overall = all(c["ok"] for c in checks if c["required"])
    return {
        "ok": overall,
        "sdk_root": str(sdk_root),
        "templates_dir": str(found) if found else None,
        "checks": checks,
    }
