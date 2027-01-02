# SPDX-License-Identifier: MIT
"""Project lockfile (playos.lock.json v1) and compatibility checks (Sprint 128)."""

import hashlib
import json
import os
import re
from pathlib import Path

from . import manifest as manifest_mod
from . import sdk_manifest, sdk_info
from .errors import CliError

LOCKFILE = "playos.lock.json"
SCHEMA_VERSION = 1
SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "playos-lock-v1.json"
SCHEMA_SHA256 = "9065a739c1651c74ae5f87a115374207de41405d6f6370edd477ec1b07f382bb"
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
VERSION_RE = re.compile(r"^(workspace|[0-9A-Za-z][0-9A-Za-z._+-]{0,63})$")
SDK_SOURCES = ("workspace", "explicit", "cache", "bundle")
CHANNELS = ("dev", "prod")
KNOWN_KEYS = {
    "schema_version", "game_id", "manifest_sha256", "sdk_version",
    "image_version", "playos_api_version", "playos_api_version_minor",
    "libplayos_version", "platform", "architecture", "sdk_sha256",
    "sdk_source", "target_channel",
}


def bundled_schema_bytes():
    return SCHEMA_PATH.read_bytes()


def bundled_schema_sha256():
    return hashlib.sha256(bundled_schema_bytes()).hexdigest()


def load_schema():
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _err(code, field, message, hint=None):
    item = {"code": code, "field": field, "message": message}
    if hint:
        item["hint"] = hint
    return item


def manifest_canonical_bytes(manifest_obj):
    return json.dumps(manifest_obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def manifest_digest(manifest_obj):
    return hashlib.sha256(manifest_canonical_bytes(manifest_obj)).hexdigest()


def validate_lock(obj):
    """Return error dicts for a lockfile object; unknown keys are ignored."""
    errors = []
    if not isinstance(obj, dict):
        return [_err("lock_invalid", None, "lockfile must be a JSON object")]
    required = ("schema_version", "game_id", "manifest_sha256", "sdk_version",
                "image_version", "playos_api_version",
                "playos_api_version_minor", "libplayos_version", "platform",
                "architecture")
    for key in required:
        if key not in obj:
            errors.append(_err("lock_invalid", key,
                               f"missing required field: {key}"))
    if "schema_version" in obj and (not _is_int(obj["schema_version"])
                                    or obj["schema_version"] != SCHEMA_VERSION):
        errors.append(_err("lock_invalid", "schema_version",
                           "schema_version must be 1"))
    if "game_id" in obj:
        gid = obj["game_id"]
        if not isinstance(gid, str) or not ID_RE.match(gid) or ".." in gid:
            errors.append(_err("lock_invalid", "game_id",
                               "game_id must be a safe game id"))
    if "manifest_sha256" in obj:
        val = obj["manifest_sha256"]
        if not isinstance(val, str) or not HEX64_RE.match(val):
            errors.append(_err("lock_invalid", "manifest_sha256",
                               "manifest_sha256 must be 64 lowercase hex"))
    for key in ("sdk_version", "image_version"):
        if key in obj:
            val = obj[key]
            if not isinstance(val, str) or not VERSION_RE.match(val):
                errors.append(_err("lock_invalid", key,
                                   f"{key} must be a concrete version or 'workspace'"))
    if "playos_api_version" in obj and (
            not _is_int(obj["playos_api_version"])
            or obj["playos_api_version"] < 1):
        errors.append(_err("lock_invalid", "playos_api_version",
                           "playos_api_version must be an integer >= 1"))
    if "playos_api_version_minor" in obj and (
            not _is_int(obj["playos_api_version_minor"])
            or obj["playos_api_version_minor"] < 0):
        errors.append(_err("lock_invalid", "playos_api_version_minor",
                           "playos_api_version_minor must be an integer >= 0"))
    if "libplayos_version" in obj and (
            not isinstance(obj["libplayos_version"], str)
            or not obj["libplayos_version"].strip()):
        errors.append(_err("lock_invalid", "libplayos_version",
                           "libplayos_version must be a non-empty string"))
    if "platform" in obj and obj["platform"] != "linux-x86_64":
        errors.append(_err("lock_platform_mismatch", "platform",
                           "platform must be linux-x86_64"))
    if "architecture" in obj and obj["architecture"] != "x86_64":
        errors.append(_err("lock_platform_mismatch", "architecture",
                           "architecture must be x86_64"))
    if "sdk_sha256" in obj:
        val = obj["sdk_sha256"]
        if not isinstance(val, str) or not HEX64_RE.match(val):
            errors.append(_err("lock_invalid", "sdk_sha256",
                               "sdk_sha256 must be 64 lowercase hex"))
    if "sdk_source" in obj and obj["sdk_source"] not in SDK_SOURCES:
        errors.append(_err("lock_invalid", "sdk_source",
                           f"sdk_source must be one of {list(SDK_SOURCES)}"))
    if "target_channel" in obj and obj["target_channel"] not in CHANNELS:
        errors.append(_err("lock_invalid", "target_channel",
                           f"target_channel must be one of {list(CHANNELS)}"))
    return errors


def read_lock(project):
    """Return (lock_or_None, path, errors). Missing file returns (None, path, [])."""
    path = Path(project).expanduser() / LOCKFILE
    if not path.exists():
        return None, path, []
    if not path.is_file():
        return None, path, [_err("lock_invalid", None,
                                 f"lock path is not a file: {path}")]
    try:
        raw = path.read_text(encoding="utf-8")
        obj = json.loads(raw)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return None, path, [_err("lock_invalid", None,
                                 f"cannot read lockfile: {exc}")]
    return obj, path, []


def _load_manifest(project):
    path = Path(project).expanduser()
    if path.is_dir():
        mpath = path / "manifest.json"
        root = path
    else:
        mpath = path
        root = path.parent
    obj, errors = manifest_mod.read_manifest(mpath)
    if errors:
        return None, mpath, root
    return obj, mpath, root


def sdk_snapshot(sdk_root, env=None):
    """Collect the fields needed for lock/compatibility from the active SDK."""
    env = os.environ if env is None else env
    sdk_root = Path(sdk_root)
    api_major, api_minor = sdk_info.api_version_from_header(sdk_root)
    libver = sdk_info.libplayos_version(sdk_root)
    manifest_obj = None
    manifest_path = None
    try:
        mpath, _ = sdk_manifest.find_manifest(sdk_root)
        if mpath is not None:
            mobj, errs = sdk_manifest.read_manifest_file(mpath)
            if not errs and isinstance(mobj, dict):
                manifest_obj = mobj
                manifest_path = mpath
    except Exception:
        manifest_obj = None
    if manifest_obj is not None:
        sdk_version = manifest_obj.get("sdk_version")
        image_version = manifest_obj.get("image_version")
        api_major = manifest_obj.get("playos_api_version", api_major)
        api_minor = manifest_obj.get("playos_api_version_minor", api_minor)
        libver = manifest_obj.get("libplayos_version", libver)
        platform = manifest_obj.get("platform")
        architecture = manifest_obj.get("architecture")
        channel = manifest_obj.get("image_channel")
        manifest_sha = sdk_manifest.sha256_file(manifest_path)
    else:
        sdk_version = None
        image_version = None
        platform = "linux-x86_64"
        architecture = "x86_64"
        channel = None
        manifest_sha = None
    source = None
    if manifest_obj is not None:
        source = "bundle"
    elif env.get("PLAYOS_SDK"):
        source = "explicit"
    elif sdk_info.resolve_sdk_root(env)[1] == "sdk_manager":
        source = "cache"
    else:
        source = "workspace"
    return {
        "sdk_root": str(sdk_root),
        "sdk_version": sdk_version,
        "image_version": image_version,
        "playos_api_version": api_major,
        "playos_api_version_minor": api_minor,
        "libplayos_version": libver,
        "platform": platform,
        "architecture": architecture,
        "channel": channel,
        "manifest_present": manifest_obj is not None,
        "manifest_path": str(manifest_path) if manifest_path else None,
        "manifest_sha256": manifest_sha,
        "source": source,
    }


def check_compatibility(lock, sdk, manifest_obj):
    """Pure compatibility check over (lock, sdk_snapshot, manifest object)."""
    errors = []
    warnings = []
    if lock is None:
        warnings.append(
            "lock_missing: no playos.lock.json (legacy project; run "
            "'playos lock update <dir>' to record SDK/API versions)")
        return {"ok": True, "status": "missing", "errors": [],
                "warnings": warnings}
    schema_errors = validate_lock(lock)
    if schema_errors:
        errors.extend(schema_errors)
        return {"ok": False, "status": "invalid", "errors": errors,
                "warnings": warnings}
    if isinstance(manifest_obj, dict):
        gid = manifest_obj.get("id")
        if isinstance(gid, str) and gid != lock.get("game_id"):
            errors.append(_err(
                "lock_game_mismatch", "game_id",
                f"lockfile game_id {lock.get('game_id')!r} != manifest id {gid!r}",
                "run 'playos lock update' for the current manifest"))
        digest = manifest_digest(manifest_obj)
        if digest != lock.get("manifest_sha256"):
            errors.append(_err(
                "lock_manifest_mismatch", "manifest_sha256",
                "manifest.json changed since playos.lock.json was written",
                "run 'playos lock update' after intentional manifest changes"))
    if sdk.get("platform") and sdk["platform"] != lock.get("platform"):
        errors.append(_err(
            "lock_platform_mismatch", "platform",
            f"lock platform {lock.get('platform')!r} != SDK {sdk['platform']!r}",
            "use the locked platform or run 'playos lock update'"))
    if sdk.get("architecture") and sdk["architecture"] != lock.get("architecture"):
        errors.append(_err(
            "lock_platform_mismatch", "architecture",
            f"lock architecture {lock.get('architecture')!r} != SDK "
            f"{sdk['architecture']!r}",
            "use the locked architecture or run 'playos lock update'"))
    api_major = sdk.get("playos_api_version")
    api_minor = sdk.get("playos_api_version_minor")
    if isinstance(api_major, int):
        if lock.get("playos_api_version") != api_major:
            errors.append(_err(
                "lock_api_mismatch", "playos_api_version",
                f"lockfile requires PLAYOS_API_VERSION "
                f"{lock.get('playos_api_version')}, active SDK provides {api_major}",
                "switch to a compatible SDK or run 'playos lock update'"))
        elif isinstance(api_minor, int):
            lock_minor = lock.get("playos_api_version_minor")
            if isinstance(lock_minor, int) and lock_minor > api_minor:
                errors.append(_err(
                    "lock_api_mismatch", "playos_api_version_minor",
                    f"lockfile requires API minor {lock_minor}, active SDK "
                    f"provides minor {api_minor}",
                    "install a newer SDK or run 'playos lock update'"))
            elif isinstance(lock_minor, int) and api_minor > lock_minor:
                warnings.append(
                    f"lock_sdk_newer_minor: active SDK API minor {api_minor} is "
                    f"newer than lock minor {lock_minor}; run 'playos lock update' "
                    "to refresh reproducibility metadata")
    version = sdk.get("sdk_version")
    image_version = sdk.get("image_version")
    if isinstance(version, str):
        if lock.get("sdk_version") != version:
            errors.append(_err(
                "lock_sdk_mismatch", "sdk_version",
                f"lockfile sdk_version {lock.get('sdk_version')!r} != active "
                f"SDK {version!r}",
                "install the locked SDK or run 'playos lock update'"))
        if isinstance(image_version, str) and lock.get("image_version") != image_version:
            errors.append(_err(
                "lock_sdk_mismatch", "image_version",
                f"lockfile image_version {lock.get('image_version')!r} != "
                f"active SDK image {image_version!r}",
                "install the locked SDK or run 'playos lock update'"))
    elif lock.get("sdk_version") not in (None, "workspace"):
        warnings.append(
            f"lock_sdk_unverified: active SDK has no sdk-manifest.json; cannot "
            f"verify locked sdk_version {lock.get('sdk_version')!r}")
    libver = sdk.get("libplayos_version")
    if isinstance(libver, str) and libver:
        if lock.get("libplayos_version") != libver:
            errors.append(_err(
                "lock_sdk_mismatch", "libplayos_version",
                f"lockfile libplayos_version {lock.get('libplayos_version')!r} "
                f"!= active SDK {libver!r}",
                "install the locked SDK or run 'playos lock update'"))
    if errors:
        return {"ok": False, "status": "incompatible", "errors": errors,
                "warnings": warnings}
    return {"ok": True, "status": "warning" if warnings else "ok",
            "errors": [], "warnings": warnings}


def check_project(project, sdk_root=None, env=None):
    env = os.environ if env is None else env
    sdk_root = Path(sdk_root) if sdk_root else sdk_info.resolve_sdk_root(env)[0]
    p = Path(project).expanduser()
    if not p.exists():
        raise CliError(f"project not found: {p}", code="project_missing",
                       exit_code=1)
    root = p if p.is_dir() else p.parent
    manifest_obj, _mpath, _root = _load_manifest(root)
    lock_obj, lock_path, read_errors = read_lock(root)
    sdk = sdk_snapshot(sdk_root, env)
    if read_errors:
        result = {"ok": False, "status": "invalid", "errors": read_errors,
                  "warnings": []}
    else:
        result = check_compatibility(lock_obj, sdk, manifest_obj)
    result.update({
        "lock_path": str(lock_path),
        "lock": lock_obj if isinstance(lock_obj, dict) else None,
        "sdk": sdk,
        "manifest_present": isinstance(manifest_obj, dict),
    })
    return result


def require_compatible(project, sdk_root=None, env=None):
    result = check_project(project, sdk_root=sdk_root, env=env)
    if result.get("errors"):
        first = result["errors"][0]
        hint = first.get("hint") or "run 'playos lock update'"
        raise CliError(
            f"project lockfile is incompatible with the active SDK: "
            f"{first.get('message', 'lock check failed')}",
            code=first.get("code", "lock_invalid"), exit_code=1, hint=hint,
            extra={"errors": result["errors"],
                   "lock_path": result.get("lock_path")},
        )
    return result


def build_lock(project, sdk_root=None, env=None, sdk_sha256=None,
               existing=None):
    env = os.environ if env is None else env
    sdk_root = Path(sdk_root) if sdk_root else sdk_info.resolve_sdk_root(env)[0]
    project_p = Path(project).expanduser()
    manifest_obj, mpath, _root = _load_manifest(project_p)
    if not isinstance(manifest_obj, dict):
        raise CliError("manifest validation failed", code="invalid_manifest",
                       exit_code=1,
                       extra={"errors": [{"code": "manifest_unreadable",
                                          "field": None,
                                          "message": f"cannot read {mpath}"}]})
    m_errors = manifest_mod.validate_manifest(manifest_obj, root=project_p)
    if m_errors:
        raise CliError("manifest validation failed", code="invalid_manifest",
                       exit_code=1, extra={"errors": m_errors})
    sdk = sdk_snapshot(sdk_root, env)
    version = sdk.get("sdk_version") or "workspace"
    image_version = sdk.get("image_version") or "workspace"
    lock = {
        "schema_version": SCHEMA_VERSION,
        "game_id": manifest_obj.get("id"),
        "manifest_sha256": manifest_digest(manifest_obj),
        "sdk_version": version,
        "image_version": image_version,
        "playos_api_version": sdk.get("playos_api_version") or 1,
        "playos_api_version_minor": sdk.get("playos_api_version_minor") or 0,
        "libplayos_version": sdk.get("libplayos_version") or "0.0.0",
        "platform": sdk.get("platform") or "linux-x86_64",
        "architecture": sdk.get("architecture") or "x86_64",
        "sdk_source": sdk.get("source") or "workspace",
    }
    if sdk.get("channel") in CHANNELS:
        lock["target_channel"] = sdk["channel"]
    sha = sdk_sha256
    if sha is None:
        sha = env.get("PLAYOS_SDK_SHA256")
    if sha is None and sdk.get("source") == "cache":
        try:
            from . import sdk_manager
            sha = sdk_manager.active_sha256(env)
        except Exception:
            sha = None
    if sha:
        sha = str(sha).lower()
        if not HEX64_RE.match(sha):
            raise CliError("--sdk-sha256 must be 64 hex characters",
                           code="usage", exit_code=2)
        lock["sdk_sha256"] = sha
    if isinstance(existing, dict):
        for key, val in existing.items():
            if key not in KNOWN_KEYS:
                lock[key] = val
    errors = validate_lock(lock)
    if errors:
        raise CliError("generated lockfile is invalid", code=errors[0]["code"],
                       exit_code=1, extra={"errors": errors})
    return lock


def write_lock(project, sdk_root=None, env=None, sdk_sha256=None):
    project_p = Path(project).expanduser()
    lock_path = project_p / LOCKFILE
    old_obj = None
    old_text = None
    if lock_path.is_file():
        try:
            old_text = lock_path.read_text(encoding="utf-8")
            old_obj = json.loads(old_text)
        except (OSError, ValueError):
            old_obj = None
    lock = build_lock(project_p, sdk_root=sdk_root, env=env,
                      sdk_sha256=sdk_sha256, existing=old_obj)
    text = json.dumps(lock, indent=2, ensure_ascii=False,
                      sort_keys=False) + "\n"
    changed = old_text != text
    if changed:
        tmp = lock_path.with_name(lock_path.name + f".tmp.{os.getpid()}")
        tmp.write_text(text, encoding="utf-8")
        os.replace(str(tmp), str(lock_path))
    return {
        "ok": True,
        "command": "lock update",
        "lock_path": str(lock_path),
        "changed": changed,
        "lock": lock,
    }
