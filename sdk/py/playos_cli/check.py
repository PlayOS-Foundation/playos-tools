# SPDX-License-Identifier: MIT
"""Read-only PlayOS game contract checks and the S122 report schema.

The check command is purely static/read-only: it never rewrites project files,
builds, contacts a device or uses the network. `playos test` reuses
`run_check()` and adds build/host/device tiers around it.
"""

import json
import os
import re
from pathlib import Path

from . import manifest, package, recipe, sdk_manifest
from .errors import CliError
from .sdk_info import api_version_from_header, libplayos_version, sdk_exported

REPORT_SCHEMA = "playos-test-report-v1"

CHECK_IDS = (
    "manifest.valid",
    "manifest.assets",
    "manifest.executable",
    "paths.safe",
    "package.hygiene",
    "security.secrets",
    "source.forbidden_runtime",
    "sdk.api_compatibility",
    "recipe.valid",
)

SEVERITIES = {
    "manifest.valid": "error",
    "manifest.assets": "error",
    "manifest.executable": "error",
    "paths.safe": "error",
    "package.hygiene": "warning",
    "security.secrets": "error",
    "source.forbidden_runtime": "error",
    "sdk.api_compatibility": "error",
    "recipe.valid": "error",
}

_DEFAULT_SDK_VERSION = "0.3.51"
_MAX_SCAN_FILE = 2 * 1024 * 1024
_LARGE_FILE = 64 * 1024 * 1024

_SECRET_SUFFIXES = (".pem", ".key", ".sec", ".p12", ".pfx")
_SECRET_NAMES = {
    ".env", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "authorized_keys",
}
_SECRET_PREFIXES = ("credentials", "secret", "secrets")

_HARD_MARKERS = (
    "/run/playos", "control.sock", "compositor.sock", "/dev/dri",
    "drmOpen", "DRM_IOCTL_", "playos_manager_v1", "playos_shell_v1",
    "playos_overlay_v1", "playos_text_v1",
)
_SOFT_MARKERS = ("/dev/input",)
_SOURCE_SUFFIXES = (".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".rs", ".zig")

_BUILD_DIR_NAMES = {"build", "dist", "out", "cmake-build"}
_IGNORE_DIRS = {".git"}


def sdk_metadata(sdk_root=None, env=None):
    """Return the deterministic sdk block used in reports."""
    from .sdk_info import resolve_sdk_root

    root = Path(sdk_root) if sdk_root else resolve_sdk_root(env)[0]
    major, minor = api_version_from_header(root)
    libver = libplayos_version(root)
    version = None
    try:
        mpath, _ = sdk_manifest.find_manifest(root)
        if mpath is not None:
            mobj, errs = sdk_manifest.read_manifest_file(mpath)
            if not errs and isinstance(mobj, dict) and isinstance(mobj.get("sdk_version"), str):
                version = mobj["sdk_version"]
    except Exception:
        version = None
    if not version:
        version = libver
    return {
        "version": version,
        "libplayos_version": libver,
        "api_version": major if major is not None else 1,
        "api_minor": minor,
        "exported": bool(sdk_exported(root)),
    }


def _check(cid, status, message, evidence=None):
    item = {
        "id": cid,
        "severity": SEVERITIES.get(cid, "error"),
        "status": status,
        "message": message,
    }
    if evidence is not None:
        item["evidence"] = evidence
    return item


def _is_safe_rel(value):
    if not isinstance(value, str) or not value or value.strip() != value:
        return False
    if "\\" in value or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        return False
    return all(p not in ("", ".", "..") for p in value.split("/"))


def _build_system(root):
    if (root / "CMakeLists.txt").is_file():
        return "cmake"
    if (root / "meson.build").is_file():
        return "meson"
    if (root / "Cargo.toml").is_file():
        return "cargo"
    if (root / "build.zig").is_file():
        return "zig"
    return None


def _secret_file(name):
    low = name.lower()
    return (low in _SECRET_NAMES or low.startswith(".env.")
            or low.endswith(_SECRET_SUFFIXES)
            or any(low.startswith(p) for p in _SECRET_PREFIXES))


def scan_tree(root):
    """Bounded walk for hygiene/secret/forbidden-source checks."""
    root = Path(root)
    build_dirs = []
    stray_gpk = []
    large_files = []
    secret_files = []
    source_files = []

    def walk(dirpath, rel_prefix):
        try:
            entries = sorted(os.scandir(dirpath), key=lambda e: e.name.encode("utf-8"))
        except OSError:
            return
        for entry in entries:
            if entry.name in _IGNORE_DIRS:
                continue
            rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name in _BUILD_DIR_NAMES or entry.name.startswith("build-"):
                        build_dirs.append(rel)
                        continue
                    walk(Path(entry.path), rel)
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if entry.name.lower().endswith(".gpk"):
                stray_gpk.append(rel)
            if _secret_file(entry.name):
                secret_files.append(rel)
            if st.st_size > _LARGE_FILE:
                large_files.append({"path": rel, "size": st.st_size})
            if entry.name.lower().endswith(_SOURCE_SUFFIXES):
                source_files.append((rel, Path(entry.path), st.st_size))

    walk(root, "")
    return {
        "build_dirs": sorted(build_dirs),
        "stray_gpk": sorted(stray_gpk),
        "large_files": sorted(large_files, key=lambda x: x["path"]),
        "secret_files": sorted(secret_files),
        "source_files": sorted(source_files, key=lambda x: x[0]),
    }


def _strip_c_comments(text):
    """Remove // and /* */ comments while preserving newline count."""
    out = []
    i = 0
    n = len(text)
    state = None
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state is None:
            if c == "/" and nxt == "/":
                state = "line"
                out.append(" ")
                i += 2
                continue
            if c == "/" and nxt == "*":
                state = "block"
                out.append(" ")
                i += 2
                continue
            out.append(c)
            i += 1
        elif state == "line":
            if c == "\n":
                state = None
                out.append("\n")
            i += 1
        else:  # block
            if c == "*" and nxt == "/":
                state = None
                out.append(" ")
                i += 2
                continue
            if c == "\n":
                out.append("\n")
            i += 1
    return "".join(out)


def _forbidden_findings(scan):
    hard = []
    soft = []
    for rel, path, size in scan["source_files"]:
        if size > _MAX_SCAN_FILE:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        cleaned = _strip_c_comments(text)
        for lineno, line in enumerate(cleaned.splitlines(), 1):
            for marker in _HARD_MARKERS:
                if marker in line:
                    hard.append({"path": rel, "line": lineno, "marker": marker})
            for marker in _SOFT_MARKERS:
                if marker in line:
                    soft.append({"path": rel, "line": lineno, "marker": marker})
    return hard, soft


def run_check(path=".", *, sdk_root=None, env=None):
    """Run static read-only contract checks and return a v1 report dict."""
    from .sdk_info import resolve_sdk_root

    env = os.environ if env is None else env
    project = Path(path).expanduser()
    if project.is_file() and project.name == "manifest.json":
        project = project.parent
    if not project.is_dir():
        raise CliError(f"project directory not found: {project}",
                       code="invalid_project", exit_code=2)
    project = project.resolve()
    sdk_root = Path(sdk_root) if sdk_root else resolve_sdk_root(env)[0]
    sdk = sdk_metadata(sdk_root, env)
    max_api = sdk["api_version"] or 1
    build_system = _build_system(project)

    manifest_path = project / "manifest.json"
    man, read_errors = manifest.read_manifest(manifest_path)
    errors = list(read_errors)
    if man is not None and not errors:
        errors = manifest.validate_manifest(man, root=None, max_api_version=max_api)

    checks = []

    # 1. manifest.valid
    if errors:
        first = errors[0]
        msg = f"manifest invalid: {first.get('code', 'error')}: {first.get('message', '')}"
        if len(errors) > 1:
            msg += f" (+{len(errors) - 1} more)"
        checks.append(_check("manifest.valid", "fail", msg, {"errors": errors}))
    else:
        checks.append(_check("manifest.valid", "pass", "manifest is valid",
                             {"id": man.get("id"), "version": man.get("version")}))

    manifest_ok = isinstance(man, dict) and not read_errors

    # 2. manifest.assets
    if not manifest_ok:
        checks.append(_check("manifest.assets", "skip", "skipped: manifest invalid"))
    else:
        icon = man.get("icon")
        if not isinstance(icon, str) or not icon:
            checks.append(_check("manifest.assets", "fail",
                                 "icon is not declared in manifest.json",
                                 {"field": "icon", "code": "icon_missing"}))
        elif not _is_safe_rel(icon):
            checks.append(_check("manifest.assets", "fail",
                                 f"icon path is not a safe relative path: {icon}",
                                 {"field": "icon", "code": "invalid_path"}))
        elif not (project / icon).is_file():
            checks.append(_check("manifest.assets", "fail",
                                 f"icon not found: {icon}",
                                 {"field": "icon", "code": "icon_missing"}))
        else:
            checks.append(_check("manifest.assets", "pass",
                                 f"icon present: {icon}",
                                 {"field": "icon", "path": icon}))

    # 3. manifest.executable
    if not manifest_ok:
        checks.append(_check("manifest.executable", "skip", "skipped: manifest invalid"))
    else:
        exe = man.get("executable")
        if not _is_safe_rel(exe):
            checks.append(_check("manifest.executable", "fail",
                                 f"executable path is missing or unsafe: {exe!r}",
                                 {"field": "executable", "code": "invalid_path"}))
        else:
            exe_path = project / exe
            if exe_path.is_file():
                if not os.access(str(exe_path), os.X_OK):
                    checks.append(_check("manifest.executable", "fail",
                                         f"executable is not executable: {exe}",
                                         {"field": "executable", "code": "executable_not_executable"}))
                else:
                    checks.append(_check("manifest.executable", "pass",
                                         f"executable present: {exe}",
                                         {"field": "executable", "path": exe}))
            elif build_system is not None:
                checks.append(_check("manifest.executable", "warn",
                                     f"executable not staged: {exe} (build output is not in the source tree)",
                                     {"field": "executable", "code": "executable_not_staged",
                                      "executable": exe}))
            else:
                checks.append(_check("manifest.executable", "fail",
                                     f"executable missing: {exe}",
                                     {"field": "executable", "code": "executable_missing",
                                      "executable": exe}))

    # 4. paths.safe
    try:
        collected = package.collect_project_files(project)
        checks.append(_check("paths.safe", "pass", "project paths are safe for packaging",
                             {"files": len(collected)}))
    except CliError as exc:
        checks.append(_check("paths.safe", "fail", exc.message,
                             {"code": exc.code}))

    # 5-7. bounded tree scan
    scan = scan_tree(project)
    hygiene = []
    if scan["build_dirs"]:
        hygiene.append("build directories present: " + ", ".join(scan["build_dirs"][:5]))
    if scan["stray_gpk"]:
        hygiene.append("stray package files present: " + ", ".join(scan["stray_gpk"][:5]))
    if scan["large_files"]:
        hygiene.append("large files (>64 MiB): " + ", ".join(
            f"{f['path']} ({f['size']} bytes)" for f in scan["large_files"][:5]))
    if hygiene:
        checks.append(_check("package.hygiene", "warn", "; ".join(hygiene),
                             {"build_dirs": scan["build_dirs"],
                              "stray_gpk": scan["stray_gpk"],
                              "large_files": scan["large_files"]}))
    else:
        checks.append(_check("package.hygiene", "pass", "no package hygiene findings"))

    if scan["secret_files"]:
        checks.append(_check("security.secrets", "fail",
                             "secret-like files present: " + ", ".join(scan["secret_files"][:5]),
                             {"files": scan["secret_files"]}))
    else:
        checks.append(_check("security.secrets", "pass", "no secret-like files found"))

    hard, soft = _forbidden_findings(scan)
    if hard:
        first = hard[0]
        checks.append(_check("source.forbidden_runtime", "fail",
                             f"forbidden runtime access in {first['path']}:{first['line']} "
                             f"({first['marker']})",
                             {"findings": hard}))
    elif soft:
        first = soft[0]
        checks.append(_check("source.forbidden_runtime", "warn",
                             f"raw input access in {first['path']}:{first['line']} "
                             f"({first['marker']})",
                             {"findings": soft}))
    else:
        checks.append(_check("source.forbidden_runtime", "pass",
                             "no forbidden runtime access found"))

    # 8. sdk.api_compatibility
    if not manifest_ok:
        checks.append(_check("sdk.api_compatibility", "skip", "skipped: manifest invalid"))
    else:
        api_ver = man.get("api_version")
        if not isinstance(api_ver, int) or api_ver < 1 or api_ver > max_api:
            checks.append(_check("sdk.api_compatibility", "fail",
                                 f"manifest api_version {api_ver!r} is not compatible "
                                 f"with SDK PLAYOS_API_VERSION {max_api}",
                                 {"manifest_api_version": api_ver,
                                  "sdk_api_version": max_api,
                                  "sdk_api_minor": sdk["api_minor"],
                                  "sdk_exported": sdk["exported"]}))
        else:
            suffix = "" if sdk["exported"] else " (SDK headers not exported; fallback version)"
            checks.append(_check("sdk.api_compatibility", "pass",
                                 f"manifest api_version {api_ver} is supported by "
                                 f"SDK PLAYOS_API_VERSION {max_api}{suffix}",
                                 {"manifest_api_version": api_ver,
                                  "sdk_api_version": max_api,
                                  "sdk_api_minor": sdk["api_minor"],
                                  "sdk_exported": sdk["exported"]}))

    # 9. recipe.valid (Sprint 138): optional data/recipe.json
    recipe_path = project / recipe.RECIPE_REL
    if recipe_path.is_symlink():
        checks.append(_check("recipe.valid", "fail",
                             "recipe path must not be a symlink",
                             {"path": recipe.RECIPE_REL, "code": "symlink_path"}))
    elif not recipe_path.is_file():
        checks.append(_check("recipe.valid", "skip",
                             "no recipe declared (data/recipe.json absent)"))
    else:
        robj, rerrors = recipe.load_project_recipe(project)
        if rerrors:
            first = rerrors[0]
            msg = f"recipe invalid: {first.get('code', 'error')}: {first.get('message', '')}"
            if len(rerrors) > 1:
                msg += f" (+{len(rerrors) - 1} more)"
            checks.append(_check("recipe.valid", "fail", msg,
                                 {"path": recipe.RECIPE_REL, "errors": rerrors}))
        else:
            checks.append(_check(
                "recipe.valid", "pass",
                f"recipe is valid: {robj.get('id')}",
                {"path": recipe.RECIPE_REL, "id": robj.get("id"),
                 "genre": robj.get("genre"),
                 "entities": len(robj.get("entities") or []),
                 "levels": len(robj.get("levels") or [])}))

    checks.sort(key=lambda c: CHECK_IDS.index(c["id"]))
    warnings = [f"{c['id']}: {c['message']}" for c in checks if c["status"] == "warn"]
    parked = [f"{c['id']}: {c['message']}" for c in checks if c["status"] == "parked"]
    ok = not any(c["severity"] == "error" and c["status"] == "fail" for c in checks)
    project_obj = {
        "id": man.get("id") if isinstance(man, dict) else None,
        "name": man.get("name") if isinstance(man, dict) else None,
        "version": man.get("version") if isinstance(man, dict) else None,
        "root": str(project),
        "build_system": build_system,
    }
    static_status = "pass" if ok else "fail"
    return {
        "schema": REPORT_SCHEMA,
        "ok": ok,
        "command": "check",
        "project": project_obj,
        "sdk": sdk,
        "tiers": {"static": static_status, "build": "skip", "host": "skip",
                  "device": "skip"},
        "checks": checks,
        "profiles": [],
        "warnings": warnings,
        "parked": parked,
    }


def write_report(path, report):
    """Write a report JSON file deterministically; '-' writes stdout."""
    text = json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    if str(path) == "-":
        return text
    target = Path(path).expanduser()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(str(tmp), str(target))
    except OSError as exc:
        raise CliError(f"cannot write report {target}: {exc}",
                       code="report_write_failed", exit_code=1)
    return None
