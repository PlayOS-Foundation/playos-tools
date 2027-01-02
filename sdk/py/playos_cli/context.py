# SPDX-License-Identifier: MIT
"""Compact machine-readable SDK context pack (Sprint 137).

`playos context --json` emits the deterministic `playos-sdk-context-v1` object
described in docs/agent-api.md. It is bounded, stdlib-only and never invents
values for an unexported SDK.
"""

import re
from pathlib import Path

from . import __version__, build, codes, manifest, sdk_info, templates
from .errors import CliError

SCHEMA = "playos-sdk-context-v1"
MAX_CONTEXT_JSON_BYTES = 96 * 1024
MAX_SYMBOLS = 600

COMMANDS = (
    "asset", "auth", "bench", "build", "check", "ci", "context", "crash",
    "deploy", "dev", "doctor", "explain", "lock", "logs", "mcp", "new", "pkg",
    "profile", "publish", "run", "sdk", "session", "store", "templates",
    "test", "validate",
)

PROFILE_INFO = {
    "device": {
        "toolchain": "musl",
        "script": "sdk/scripts/build-device.sh",
        "description": "shippable musl device binary (landlock/seccomp/uid sandbox on device)",
    },
    "desktop": {
        "toolchain": "host gcc",
        "script": "sdk/scripts/build-desktop.sh",
        "description": "host glibc window with the desktop libplayos shim (no compositor/shell/overlay)",
    },
    "emulator": {
        "toolchain": "musl",
        "script": "sdk/scripts/build-emulator.sh",
        "description": "device musl binary booted in the minimal QEMU image",
    },
    "session": {
        "toolchain": "host gcc",
        "script": "sdk/scripts/build-session.sh",
        "description": "host glibc binary inside the nested real PlayOS compositor/shell/overlay (needs sdk/session payload)",
    },
}

LIMITS = (
    "single fullscreen foreground app (no windowing/multi-app; shell + overlay are trusted PlayOS clients)",
    "platform API input is controller + touch + OSK text entry (no physical keyboard/mouse API in libplayos)",
    "ALSA-only audio; one foreground audio owner; no system mixer or audio capture API",
    "musl-only device ABI; desktop/session are host glibc development profiles",
    "no hardware video decode (software only); 4K/HDR out of scope",
    "no Widevine/EME or DRM content",
    "no general network API in libplayos beyond PlayOSUniverse cloud services (games may use sockets if manifest network=true)",
    "reserved buttons SYSTEM/QUICK_MENU/POWER are masked; games must not touch /run/playos, DRM/KMS or raw evdev",
    "games are sandboxed on device (Landlock allowlist + seccomp deny-list + uid 1001)",
    "recipe projects use bounded data/recipe.json (64 KiB, 32 entities, 8 levels); the raylib-recipe runtime draws on a virtual 1280x720 canvas scaled to the window",
)

DOC_INFO = (
    ("docs/sdk.md", "SDK guide, CLI reference and profiles"),
    ("docs/quickstart.md", "guided project setup and build/test loop"),
    ("docs/cookbook.md", "task recipes (lifecycle, input, storage, audio, cloud)"),
    ("docs/api-reference.md", "libplayos public API reference"),
    ("docs/session.md", "desktop-hosted PlayOS session (S135)"),
    ("docs/agent-api.md", "agent surface: context, explain, MCP, AGENTS.md, screenshots (S137)"),
    ("docs/assets.md", "asset/audio/shader/localization validation (S130)"),
    ("docs/recipes.md", "game recipes and procedural asset generators (S138)"),
    ("docs/graphics.md", "graphics stack, profiles and shaders"),
    ("docs/sdl3-porting.md", "SDL3/Meson porting guide"),
    ("docs/cloud-services.md", "PlayOSUniverse cloud services and saves"),
    ("docs/packaging.md", "gpk packaging, signing and publishing"),
    ("docs/porting.md", "engine/FFI porting"),
    ("docs/ci.md", "CI workflows and test reports"),
    ("docs/troubleshooting.md", "common failures and fixes"),
    ("docs/benchmarking.md", "performance measurement and baselines"),
)

_FUNC_RE = re.compile(r"\b(playos_[A-Za-z0-9_]+)\s*\(")
_MACRO_RE = re.compile(r"#\s*define\s+(PLAYOS_[A-Za-z0-9_]+)")


def commands():
    """Return the sorted CLI command names."""
    return list(COMMANDS)


def _api_surface(sdk_root, exported):
    headers = []
    symbols = set()
    inc = Path(sdk_root) / "include" / "playos"
    if exported and inc.is_dir():
        try:
            files = sorted(inc.glob("*.h"), key=lambda p: p.name.encode("utf-8"))
        except OSError:
            files = []
        for hdr in files:
            headers.append(hdr.name)
            try:
                text = hdr.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if len(text) > 512 * 1024:
                text = text[:512 * 1024]
            symbols.update(_FUNC_RE.findall(text))
            symbols.update(_MACRO_RE.findall(text))
    ordered = sorted(symbols)[:MAX_SYMBOLS]
    return headers, ordered


def _template_entry(entry):
    return {
        "id": entry.get("id"),
        "title": entry.get("title"),
        "description": entry.get("description"),
        "build_system": entry.get("build_system"),
        "variants": list(entry.get("variants") or []),
        "default_variant": entry.get("default_variant"),
        "profiles": list(entry.get("profiles") or []),
        "recipes": list(entry.get("recipes") or []),
    }


def build_context(env=None, *, sdk_root=None, template=None):
    """Build the deterministic playos-sdk-context-v1 object."""
    env = dict(env) if env is not None else None
    if sdk_root is None:
        sdk_root, _source = sdk_info.resolve_sdk_root(env)
    sdk_root = Path(sdk_root)
    exported = bool(sdk_info.sdk_exported(sdk_root))
    api_major, api_minor = sdk_info.api_version_from_header(sdk_root)
    headers, symbols = _api_surface(sdk_root, exported)
    libver = sdk_info.libplayos_version(sdk_root)

    tdir, _searched = sdk_info.resolve_templates_dir(sdk_root, env)
    template_entries = []
    selected_template = None
    if tdir is not None and Path(tdir).is_dir():
        items = templates.list_templates(tdir)
        template_entries = [_template_entry(t) for t in items]
        if template is not None:
            chosen = templates.get_template(template, tdir)
            selected_template = _template_entry(chosen)
            selected_template["required_files"] = list(
                chosen.get("required_files") or [])
    elif template is not None:
        raise CliError(
            "templates directory not found",
            code="templates_missing", exit_code=2,
            hint="export the SDK or set PLAYOS_TEMPLATES_DIR",
        )

    profiles = []
    for pid in build.PROFILES:
        info = PROFILE_INFO.get(pid, {})
        profiles.append({
            "id": pid,
            "toolchain": info.get("toolchain"),
            "script": info.get("script"),
            "description": info.get("description"),
        })

    error_codes = [
        {"code": e["code"], "kind": e["kind"], "summary": e["summary"],
         "doc": e["doc"]}
        for e in codes.all_entries()
    ]
    docs = [{"path": path, "topic": topic} for path, topic in DOC_INFO]

    out = {
        "schema": SCHEMA,
        "cli_version": __version__,
        "api": {
            "version": api_major if api_major is not None else 1,
            "minor": api_minor,
            "libplayos": libver,
            "exported": exported,
            "headers": headers,
            "symbols": symbols,
        },
        "profiles": profiles,
        "templates": template_entries,
        "manifest_schema": manifest.load_schema(),
        "commands": commands(),
        "error_codes": error_codes,
        "limits": list(LIMITS),
        "docs": docs,
    }
    if template is not None:
        out["template"] = selected_template
    return out


def render_markdown(ctx):
    """Deterministic human-readable rendering of a context pack."""
    lines = ["# PlayOS SDK context", ""]
    lines.append(f"- schema: `{ctx['schema']}`")
    lines.append(f"- CLI version: `{ctx['cli_version']}`")
    api = ctx["api"]
    lines.append(
        f"- libplayos API: `{api['version']}.{api['minor']}`"
        f" (libplayos `{api['libplayos']}`, exported: `{api['exported']}`)")
    if api["headers"]:
        lines.append(f"- headers: {', '.join(api['headers'])}")
        lines.append(f"- symbols: {len(api['symbols'])} public names")
    lines.append("")
    lines.append("## Profiles")
    for prof in ctx["profiles"]:
        lines.append(f"- `{prof['id']}` ({prof['toolchain']}) — {prof['description']}")
    lines.append("")
    lines.append("## Templates")
    for t in ctx["templates"]:
        lines.append(
            f"- `{t['id']}` ({t['build_system']}, profiles: "
            f"{', '.join(t['profiles']) or '-'}) — {t['title']}")
    if "template" in ctx:
        t = ctx["template"]
        lines.append("")
        lines.append("## Selected template")
        lines.append(f"- `{t['id']}` — {t['description']}")
        lines.append(f"- build system: `{t['build_system']}`")
        lines.append(f"- profiles: {', '.join(t['profiles']) or '-'}")
        lines.append(f"- required files: {', '.join(t.get('required_files') or [])}")
    lines.append("")
    lines.append("## Commands")
    lines.append("`" + "`, `".join(ctx["commands"]) + "`")
    lines.append("")
    lines.append("## Platform limits")
    for item in ctx["limits"]:
        lines.append(f"- {item}")
    lines.append("")
    lines.append(f"## Codes ({len(ctx['error_codes'])})")
    for e in ctx["error_codes"]:
        lines.append(f"- `{e['code']}` [{e['kind']}] {e['summary']}")
    lines.append("")
    lines.append("## Docs")
    for d in ctx["docs"]:
        lines.append(f"- `{d['path']}` — {d['topic']}")
    lines.append("")
    return "\n".join(lines)
