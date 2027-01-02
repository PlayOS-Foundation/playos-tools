# SPDX-License-Identifier: MIT
"""SDK root/template resolution and `playos sdk info` data."""

import os
import re
from pathlib import Path

from . import __version__

# sdk/py/playos_cli/sdk_info.py -> sdk
DEFAULT_SDK_ROOT = Path(__file__).resolve().parents[2]

API_RE = re.compile(r"^\s*#define\s+PLAYOS_API_VERSION\s+(\d+)", re.M)
API_MINOR_RE = re.compile(r"^\s*#define\s+PLAYOS_API_VERSION_MINOR\s+(\d+)", re.M)
PC_VERSION_RE = re.compile(r"^Version:\s*(\S+)", re.M)


def _sdk_manager_root(env):
    """Return the active cached SDK root from `playos sdk use`, or None."""
    xdg = env.get("XDG_CACHE_HOME")
    base = (Path(xdg).expanduser() if xdg else Path.home() / ".cache")
    cache = base / "playos" / "sdk"
    try:
        version = (cache / "current").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not version or "/" in version or "\\" in version or version in (".", ".."):
        return None
    root = cache / version / "sdk"
    bundle = cache / version
    if ((root / "bin" / "playos").is_file()
            and (bundle / "sdk-manifest.json").is_file()
            and (bundle / "templates").is_dir()):
        return root.resolve()
    return None


def resolve_sdk_root(env=None):
    """Return (sdk_root_path, source): PLAYOS_SDK > active cache > launcher."""
    env = os.environ if env is None else env
    value = env.get("PLAYOS_SDK")
    if value:
        return Path(value).expanduser().resolve(), "PLAYOS_SDK"
    active = _sdk_manager_root(env)
    if active is not None:
        return active, "sdk_manager"
    return DEFAULT_SDK_ROOT, "launcher"


def resolve_templates_dir(sdk_root, env=None):
    """Resolve the templates directory and the searched candidates."""
    env = os.environ if env is None else env
    sdk_root = Path(sdk_root)
    candidates = []
    if env.get("PLAYOS_TEMPLATES_DIR"):
        candidates.append(Path(env["PLAYOS_TEMPLATES_DIR"]).expanduser())
    candidates.append(sdk_root / "templates")
    candidates.append(sdk_root.parent / "templates")
    for c in candidates:
        if c.is_dir():
            return c.resolve(), [str(x) for x in candidates]
    return None, [str(x) for x in candidates]


def resolve_refdistro_dir(sdk_root, env=None):
    """Locate a playos-refdistro checkout (PLAYOS_REFDISTRO, or sibling layouts)."""
    env = os.environ if env is None else env
    sdk_root = Path(sdk_root)
    candidates = []
    if env.get("PLAYOS_REFDISTRO"):
        candidates.append(Path(env["PLAYOS_REFDISTRO"]).expanduser())
    candidates.append(sdk_root.parent.parent / "playos-refdistro")
    candidates.append(sdk_root.parent / "playos-refdistro")
    for c in candidates:
        if (c / "scripts" / "emulator-run.sh").is_file():
            return c.resolve()
    return None


def sdk_exported(sdk_root):
    sdk_root = Path(sdk_root)
    return (sdk_root / "toolchain" / "bin" /
            "x86_64-buildroot-linux-musl-gcc").is_file()


def api_version_from_header(sdk_root):
    hdr = Path(sdk_root) / "include" / "playos" / "playos.h"
    try:
        text = hdr.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None, None
    major = API_RE.search(text)
    minor = API_MINOR_RE.search(text)
    return (int(major.group(1)) if major else None,
            int(minor.group(1)) if minor else None)


def libplayos_version(sdk_root):
    pc = Path(sdk_root) / "pkgconfig" / "playos.pc"
    try:
        text = pc.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = PC_VERSION_RE.search(text)
    return m.group(1) if m else None


def collect_sdk_info(sdk_root, templates_dir=None, root_source="launcher"):
    sdk_root = Path(sdk_root)
    if templates_dir is None:
        templates_dir, searched = resolve_templates_dir(sdk_root)
    else:
        templates_dir, searched = Path(templates_dir), []
    major, minor = api_version_from_header(sdk_root)
    template_ids = []
    if templates_dir is not None:
        try:
            from .templates import list_templates
            template_ids = [t["id"] for t in list_templates(templates_dir)]
        except Exception:
            template_ids = []
    info = {
        "ok": True,
        "cli": "playos",
        "cli_version": __version__,
        "sdk_root": str(sdk_root),
        "sdk_root_source": root_source,
        "sdk_exported": sdk_exported(sdk_root),
        "api_version": major,
        "api_version_minor": minor,
        "libplayos_version": libplayos_version(sdk_root),
        "templates_dir": str(templates_dir) if templates_dir else None,
        "templates_searched": searched,
        "templates": template_ids,
        "profiles": ["device", "desktop", "emulator"],
    }
    from . import sdk_manifest
    info.update(sdk_manifest.load_bundle_manifest(sdk_root))
    return info
