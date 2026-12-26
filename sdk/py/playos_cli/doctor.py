"""SDK and host prerequisite checks for `playos doctor`."""

import os
import subprocess
from pathlib import Path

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


def run(sdk_root=None, templates_dir=None, env=None, which=None):
    env = dict(os.environ if env is None else env)
    sdk_root = Path(sdk_root) if sdk_root else resolve_sdk_root(env)[0]
    path_env = env.get("PATH", "")
    if which is None:
        which = lambda name: _which(name, path_env)

    checks = []

    def add(name, ok, required, detail=""):
        checks.append({"name": name, "ok": bool(ok), "required": bool(required),
                       "detail": detail})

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

    refdistro = resolve_refdistro_dir(sdk_root, env)
    add("refdistro", refdistro is not None, False,
        str(refdistro) if refdistro else
        "not found (set PLAYOS_REFDISTRO; needed for emulator runs)")
    if refdistro:
        img = refdistro / "output" / "emulator"
        add("emulator_image", img.is_dir(), False,
            str(img) if img.is_dir() else
            f"not built ({img}); run make emulator-build in playos-refdistro")

    overall = all(c["ok"] for c in checks if c["required"])
    return {
        "ok": overall,
        "sdk_root": str(sdk_root),
        "templates_dir": str(found) if found else None,
        "checks": checks,
    }
