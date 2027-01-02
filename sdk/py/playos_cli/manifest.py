# SPDX-License-Identifier: MIT
"""PlayOS game manifest validation (single implementation, Sprint 91).

Bundles a copy of playos-spec/schemas/game-manifest-v1.json with a pinned SHA-256;
playos_cli/tests assert the pin and (when the spec sibling exists) byte equality.
"""

import hashlib
import json
import os
import re
from pathlib import Path

SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "game-manifest-v1.json"
SCHEMA_SHA256 = "6df1aedcdb85542a7747ecd4c8a1d334c7c294e21df21bb835944e706cd1610b"

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SLUG_RE = re.compile(r"^[a-z0-9._-]{1,64}$")
SCORE_TYPES = {"integer", "decimal", "duration_ms"}
ORDERS = {"higher", "lower"}
VISIBILITY = {"public", "private"}


def bundled_schema_bytes():
    return SCHEMA_PATH.read_bytes()


def bundled_schema_sha256():
    return hashlib.sha256(bundled_schema_bytes()).hexdigest()


def load_schema():
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def is_safe_id(value):
    """True for a path-safe game id (also accepts reverse-DNS/dotted ids)."""
    if not isinstance(value, str) or not value:
        return False
    if not SAFE_ID_RE.match(value):
        return False
    if ".." in value:
        return False
    return True


def _is_relative_safe_path(value):
    if not isinstance(value, str) or not value or value.strip() != value:
        return False
    if "\\" in value or value.startswith("/"):
        return False
    if re.match(r"^[A-Za-z]:", value):
        return False
    parts = value.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    return True


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def validate_manifest(manifest, *, root=None, max_api_version=1, installed_dir=None):
    """Return a list of error dicts {code, field, message}; empty means valid."""
    errors = []

    def err(code, field, message):
        errors.append({"code": code, "field": field, "message": message})

    if not isinstance(manifest, dict):
        err("manifest_type", None, "manifest must be a JSON object")
        return errors

    schema = load_schema()
    required = schema.get("required", [])
    for key in required:
        if key not in manifest:
            err("missing_field", key, f"missing required field: {key}")

    if "license" in manifest:
        lic = manifest["license"]
        if not isinstance(lic, str):
            err("invalid_license", "license", "license must be a string")
        elif lic != lic.strip() or not lic or len(lic) > 200:
            err("invalid_license", "license", "license must be 1-200 characters without surrounding whitespace")
        elif any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in lic):
            err("invalid_license", "license", "license contains control characters")

    if "id" in manifest:
        mid = manifest["id"]
        if not isinstance(mid, str):
            err("invalid_id", "id", "id must be a string")
        elif not is_safe_id(mid):
            err("invalid_id", "id",
                f"invalid id {mid!r}: use letters/digits/._- (no path separators, '..' or whitespace)")

    for key in ("name", "version", "architecture"):
        if key in manifest:
            v = manifest[key]
            if not isinstance(v, str) or not v.strip():
                err("invalid_field", key, f"{key} must be a non-empty string")

    if "executable" in manifest:
        exe = manifest["executable"]
        if not _is_relative_safe_path(exe):
            err("invalid_path", "executable",
                f"executable must be a relative path without '..': {exe!r}")

    if "api_version" in manifest:
        av = manifest["api_version"]
        if not _is_int(av) or av < 1:
            err("unsupported_api_version", "api_version",
                f"api_version must be an integer >= 1 (got {av!r})")
        elif max_api_version is not None and av > max_api_version:
            err("unsupported_api_version", "api_version",
                f"api_version {av} is greater than SDK PLAYOS_API_VERSION ({max_api_version})")

    for key in ("graphics", "description"):
        if key in manifest and not isinstance(manifest[key], str):
            err("invalid_field", key, f"{key} must be a string")
    for key in ("controllers", "network"):
        if key in manifest and not isinstance(manifest[key], bool):
            err("invalid_field", key, f"{key} must be a boolean")

    if "icon" in manifest:
        icon = manifest["icon"]
        if not _is_relative_safe_path(icon):
            err("invalid_path", "icon",
                f"icon must be a relative path without '..': {icon!r}")
        elif root is not None:
            icon_path = Path(root) / icon
            if not icon_path.is_file():
                err("icon_missing", "icon", f"icon not found: {icon}")

    _validate_cloud(manifest, errors, err)

    if installed_dir is not None:
        installed = Path(installed_dir)
        if "id" in manifest and isinstance(manifest["id"], str):
            if manifest["id"] != installed.name:
                err("id_directory_mismatch", "id",
                    f"manifest id {manifest['id']!r} must equal the game directory name "
                    f"{installed.name!r}")
        exe = manifest.get("executable")
        if _is_relative_safe_path(exe):
            exe_path = installed / exe
            if not exe_path.is_file():
                err("executable_missing", "executable",
                    f"executable not found: {exe}")
            elif not os.access(str(exe_path), os.X_OK):
                err("executable_not_executable", "executable",
                    f"executable is not executable: {exe}")

    return errors


def _validate_cloud(manifest, errors, err):
    boards = manifest.get("leaderboards")
    if boards is not None:
        if not isinstance(boards, list):
            err("invalid_cloud", "leaderboards", "leaderboards must be an array")
        elif len(boards) > 32:
            err("invalid_cloud", "leaderboards", "leaderboards: at most 32 boards")
        else:
            seen = set()
            for i, b in enumerate(boards):
                field = f"leaderboards[{i}]"
                if not isinstance(b, dict):
                    err("invalid_cloud", field, "each leaderboard must be an object")
                    continue
                bid = b.get("id")
                if not isinstance(bid, str) or not SLUG_RE.match(bid):
                    err("invalid_cloud", field + ".id",
                        f"leaderboard id must match [a-z0-9._-]{{1,64}}: {bid!r}")
                elif bid in seen:
                    err("invalid_cloud", field + ".id", f"duplicate leaderboard id: {bid}")
                else:
                    seen.add(bid)
                name = b.get("name")
                if not isinstance(name, str) or not name or len(name) > 80:
                    err("invalid_cloud", field + ".name",
                        f"leaderboard {bid!r}: name is required (1..80 chars)")
                if "description" in b and (not isinstance(b["description"], str)
                                           or len(b["description"]) > 240):
                    err("invalid_cloud", field + ".description",
                        f"leaderboard {bid!r}: description must be <= 240 chars")
                if b.get("score_type") not in SCORE_TYPES:
                    err("invalid_cloud", field + ".score_type",
                        f"leaderboard {bid!r}: score_type must be one of {sorted(SCORE_TYPES)}")
                if b.get("order") not in ORDERS:
                    err("invalid_cloud", field + ".order",
                        f"leaderboard {bid!r}: order must be higher or lower")
                if "visibility" in b and b["visibility"] not in VISIBILITY:
                    err("invalid_cloud", field + ".visibility",
                        f"leaderboard {bid!r}: visibility must be public or private")
                for k in ("min", "max"):
                    if k not in b:
                        err("invalid_cloud", field + "." + k,
                            f"leaderboard {bid!r}: {k} is required")
                    elif not _is_number(b[k]):
                        err("invalid_cloud", field + "." + k,
                            f"leaderboard {bid!r}: {k} must be a number")
                if _is_number(b.get("min")) and _is_number(b.get("max")) \
                        and b["min"] > b["max"]:
                    err("invalid_cloud", field, f"leaderboard {bid!r}: min must be <= max")
                if "unit" in b and (not isinstance(b["unit"], str) or len(b["unit"]) > 16):
                    err("invalid_cloud", field + ".unit",
                        f"leaderboard {bid!r}: unit must be <= 16 chars")

    achs = manifest.get("achievements")
    if achs is not None:
        if not isinstance(achs, list):
            err("invalid_cloud", "achievements", "achievements must be an array")
        elif len(achs) > 128:
            err("invalid_cloud", "achievements", "achievements: at most 128 entries")
        else:
            seen = set()
            for i, a in enumerate(achs):
                field = f"achievements[{i}]"
                if not isinstance(a, dict):
                    err("invalid_cloud", field, "each achievement must be an object")
                    continue
                aid = a.get("id")
                if not isinstance(aid, str) or not SLUG_RE.match(aid):
                    err("invalid_cloud", field + ".id",
                        f"achievement id must match [a-z0-9._-]{{1,64}}: {aid!r}")
                elif aid in seen:
                    err("invalid_cloud", field + ".id", f"duplicate achievement id: {aid}")
                else:
                    seen.add(aid)
                name = a.get("name")
                if not isinstance(name, str) or not name or len(name) > 80:
                    err("invalid_cloud", field + ".name",
                        f"achievement {aid!r}: name is required (1..80 chars)")
                desc = a.get("description")
                if not isinstance(desc, str) or len(desc) > 240:
                    err("invalid_cloud", field + ".description",
                        f"achievement {aid!r}: description is required (<= 240 chars)")
                if "icon" in a and (not isinstance(a["icon"], str) or len(a["icon"]) > 128):
                    err("invalid_cloud", field + ".icon",
                        f"achievement {aid!r}: icon must be <= 128 chars")
                if "hidden" in a and not isinstance(a["hidden"], bool):
                    err("invalid_cloud", field + ".hidden",
                        f"achievement {aid!r}: hidden must be a boolean")
                if "points" not in a:
                    err("invalid_cloud", field + ".points",
                        f"achievement {aid!r}: points is required")
                else:
                    p = a["points"]
                    if not _is_int(p) or p < 0 or p > 1000:
                        err("invalid_cloud", field + ".points",
                            f"achievement {aid!r}: points must be an integer 0..1000")
                if "target" not in a:
                    err("invalid_cloud", field + ".target",
                        f"achievement {aid!r}: target is required")
                else:
                    t = a["target"]
                    if not _is_number(t) or t <= 0:
                        err("invalid_cloud", field + ".target",
                            f"achievement {aid!r}: target must be > 0")


def read_manifest(path):
    """Return (manifest_or_None, errors) for a manifest file path."""
    try:
        with open(path, "rb") as f:
            return json.load(f), []
    except OSError as exc:
        return None, [{"code": "manifest_unreadable", "field": None,
                       "message": f"cannot read manifest: {exc}"}]
    except ValueError as exc:
        return None, [{"code": "invalid_json", "field": None,
                       "message": f"invalid JSON: {exc}"}]


def validate_project(path, *, installed=False, max_api_version=1):
    """Validate a project directory (or manifest.json file) and return a CLI payload."""
    p = Path(path).expanduser()
    if p.is_dir():
        manifest_path = p / "manifest.json"
        root = p
    else:
        manifest_path = p
        root = p.parent
    manifest, errors = read_manifest(manifest_path)
    if manifest is not None and not errors:
        errors = validate_manifest(
            manifest, root=root, max_api_version=max_api_version,
            installed_dir=(root if installed else None),
        )
    summary = None
    if isinstance(manifest, dict):
        summary = {k: manifest.get(k) for k in
                   ("id", "name", "version", "api_version", "architecture", "graphics")}
    return {
        "ok": not errors,
        "root": str(root.resolve()),
        "manifest_path": str(manifest_path.resolve()),
        "mode": "installed" if installed else "source",
        "manifest": summary,
        "errors": errors,
    }
