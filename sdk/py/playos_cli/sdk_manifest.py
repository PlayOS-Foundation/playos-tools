# SPDX-License-Identifier: MIT
"""Standalone SDK bundle manifest (`sdk-manifest-v1`) support (Sprint 92)."""

import hashlib
import json
import os
import re
from pathlib import Path

from .sdk_info import api_version_from_header, libplayos_version
from .templates import template_ids

SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "sdk-manifest-v1.json"
SCHEMA_SHA256 = "49862bcd069c3a00c22239ee1b30c034c86cc2138352df9153323971bfc8b63b"

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._+-]{0,63}$")

SOURCE_COMMIT_KEYS = [
    "buildroot", "spec", "platform_api", "runtime", "init", "compositor",
    "shell", "samples", "reference_devices", "cloud", "raylib",
    "playos_tools", "refdistro",
]

MANIFEST_KEYS = {
    "schema_version", "sdk_version", "image_version", "image_channel",
    "playos_api_version", "playos_api_version_minor", "libplayos_version",
    "platform", "architecture", "kernel_version", "mesa_version",
    "raylib_version", "sdl3_version", "cglm_version", "frameworks",
    "templates", "source_commits", "inventory",
}

FRAMEWORKS = ("raylib", "sdl3")
CHECKSUMS_FILE = "checksums.sha256"
CHUNK = 1024 * 1024


def bundled_schema_bytes():
    return SCHEMA_PATH.read_bytes()


def bundled_schema_sha256():
    return hashlib.sha256(bundled_schema_bytes()).hexdigest()


def load_schema():
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def find_manifest(sdk_root):
    """Return (manifest_path|None, searched_paths)."""
    sdk_root = Path(sdk_root)
    candidates = [sdk_root / "sdk-manifest.json",
                  sdk_root.parent / "sdk-manifest.json"]
    for c in candidates:
        if c.is_file():
            return c, [str(x) for x in candidates]
    return None, [str(x) for x in candidates]


def read_manifest_file(path):
    try:
        with open(path, "rb") as f:
            return json.load(f), []
    except OSError as exc:
        return None, [{"code": "manifest_unreadable", "field": None,
                       "message": f"cannot read sdk manifest: {exc}"}]
    except ValueError as exc:
        return None, [{"code": "invalid_json", "field": None,
                       "message": f"invalid sdk manifest JSON: {exc}"}]


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def validate_manifest(m):
    """Validate the manifest object against sdk-manifest-v1; return errors."""
    errors = []

    def err(code, field, message):
        errors.append({"code": code, "field": field, "message": message})

    if not isinstance(m, dict):
        err("invalid_manifest", None, "manifest must be a JSON object")
        return errors
    extra = set(m.keys()) - MANIFEST_KEYS
    if extra:
        err("invalid_manifest", None,
            f"unexpected manifest keys: {sorted(extra)}")
    for key in sorted(MANIFEST_KEYS):
        if key not in m:
            err("invalid_manifest", key, f"missing required field: {key}")

    if "schema_version" in m and (not _is_int(m["schema_version"])
                                  or m["schema_version"] != 1):
        err("invalid_manifest", "schema_version", "schema_version must be 1")
    for key in ("sdk_version", "image_version"):
        if key in m:
            v = m[key]
            if not isinstance(v, str) or not VERSION_RE.match(v):
                err("invalid_manifest", key,
                    f"{key} must match {VERSION_RE.pattern}")
            elif v.lower() == "dev":
                err("invalid_manifest", key, f"{key} must be a concrete version")
    if isinstance(m.get("sdk_version"), str) and isinstance(m.get("image_version"), str) \
            and m["sdk_version"] != m["image_version"]:
        err("invalid_manifest", "image_version",
            "sdk_version must equal image_version in manifest v1")
    if "image_channel" in m and m["image_channel"] not in ("dev", "prod"):
        err("invalid_manifest", "image_channel",
            "image_channel must be dev or prod")
    if "playos_api_version" in m and (not _is_int(m["playos_api_version"])
                                      or m["playos_api_version"] < 1):
        err("invalid_manifest", "playos_api_version",
            "playos_api_version must be an integer >= 1")
    if "playos_api_version_minor" in m and (
            not _is_int(m["playos_api_version_minor"])
            or m["playos_api_version_minor"] < 0):
        err("invalid_manifest", "playos_api_version_minor",
            "playos_api_version_minor must be an integer >= 0")
    for key in ("libplayos_version", "kernel_version", "mesa_version",
                "raylib_version", "sdl3_version", "cglm_version"):
        if key in m and (not isinstance(m[key], str) or not m[key].strip()):
            err("invalid_manifest", key, f"{key} must be a non-empty string")
    if "platform" in m and m["platform"] != "linux-x86_64":
        err("invalid_manifest", "platform", "platform must be linux-x86_64")
    if "architecture" in m and m["architecture"] != "x86_64":
        err("invalid_manifest", "architecture", "architecture must be x86_64")

    if "frameworks" in m:
        fw = m["frameworks"]
        if not isinstance(fw, list):
            err("invalid_manifest", "frameworks", "frameworks must be an array")
        else:
            bad = [x for x in fw if x not in FRAMEWORKS]
            if bad:
                err("invalid_manifest", "frameworks",
                    f"unsupported frameworks: {bad}")
            if len(set(map(str, fw))) != len(fw):
                err("invalid_manifest", "frameworks",
                    "frameworks must not contain duplicates")

    if "templates" in m:
        tpl = m["templates"]
        if not isinstance(tpl, list) or not tpl:
            err("invalid_manifest", "templates",
                "templates must be a non-empty array")
        else:
            if any(not isinstance(t, str) or not t for t in tpl):
                err("invalid_manifest", "templates",
                    "templates entries must be non-empty strings")
            if len(set(map(str, tpl))) != len(tpl):
                err("invalid_manifest", "templates",
                    "templates must not contain duplicates")

    if "source_commits" in m:
        sc = m["source_commits"]
        if not isinstance(sc, dict):
            err("invalid_manifest", "source_commits",
                "source_commits must be an object")
        else:
            extra_sc = set(sc.keys()) - set(SOURCE_COMMIT_KEYS)
            missing_sc = set(SOURCE_COMMIT_KEYS) - set(sc.keys())
            if extra_sc:
                err("invalid_manifest", "source_commits",
                    f"unexpected source_commits keys: {sorted(extra_sc)}")
            if missing_sc:
                err("invalid_manifest", "source_commits",
                    f"missing source_commits keys: {sorted(missing_sc)}")
            for key in SOURCE_COMMIT_KEYS:
                if key in sc and (not isinstance(sc[key], str)
                                  or not HEX40_RE.match(sc[key])):
                    err("invalid_manifest", f"source_commits.{key}",
                        f"source_commits.{key} must be a full lowercase 40-hex SHA")

    if "inventory" in m:
        inv = m["inventory"]
        if not isinstance(inv, dict):
            err("invalid_manifest", "inventory", "inventory must be an object")
        else:
            extra_inv = set(inv.keys()) - {"file_count", "total_bytes",
                                           "checksums_file"}
            if extra_inv:
                err("invalid_manifest", "inventory",
                    f"unexpected inventory keys: {sorted(extra_inv)}")
            fc = inv.get("file_count")
            if not _is_int(fc) or fc < 1:
                err("invalid_manifest", "inventory.file_count",
                    "file_count must be an integer >= 1")
            tb = inv.get("total_bytes")
            if not _is_int(tb) or tb < 1:
                err("invalid_manifest", "inventory.total_bytes",
                    "total_bytes must be an integer >= 1")
            if inv.get("checksums_file") != CHECKSUMS_FILE:
                err("invalid_manifest", "inventory.checksums_file",
                    f"checksums_file must be {CHECKSUMS_FILE}")
    return errors


def iter_regular_files(bundle_root):
    """Return sorted (relative_posix_path, Path) regular files, excluding checksums."""
    root = Path(bundle_root)
    files = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            p = Path(dirpath) / name
            if p.is_symlink() or not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            if rel == CHECKSUMS_FILE:
                continue
            files.append((rel, p))
    files.sort(key=lambda item: item[0].encode("utf-8"))
    return files


def bundle_inventory(bundle_root):
    files = iter_regular_files(bundle_root)
    return len(files), sum(p.stat().st_size for _, p in files)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def cross_check_manifest(manifest, sdk_root, bundle_root, *, templates_dir=None):
    """Cross-check manifest values against the SDK/bundle; return error list."""
    errors = []

    def err(code, field, message):
        errors.append({"code": code, "field": field, "message": message})

    sdk_root = Path(sdk_root)
    bundle_root = Path(bundle_root)
    api_major, api_minor = api_version_from_header(sdk_root)
    if api_major is None:
        err("sdk_files_missing", "playos_api_version",
            "SDK playos.h missing; cannot verify playos_api_version")
    else:
        if manifest.get("playos_api_version") != api_major:
            err("manifest_mismatch", "playos_api_version",
                f"manifest playos_api_version {manifest.get('playos_api_version')} "
                f"!= SDK {api_major}")
        if manifest.get("playos_api_version_minor") != api_minor:
            err("manifest_mismatch", "playos_api_version_minor",
                f"manifest playos_api_version_minor "
                f"{manifest.get('playos_api_version_minor')} != SDK {api_minor}")
    libver = libplayos_version(sdk_root)
    if libver is None:
        err("sdk_files_missing", "libplayos_version",
            "SDK pkgconfig/playos.pc missing; cannot verify libplayos_version")
    elif manifest.get("libplayos_version") != libver:
        err("manifest_mismatch", "libplayos_version",
            f"manifest libplayos_version {manifest.get('libplayos_version')} "
            f"!= SDK {libver}")

    present_fw = sorted(
        name for name in FRAMEWORKS
        if (sdk_root / "frameworks" / name).is_dir())
    manifest_fw = sorted(manifest.get("frameworks", []))
    if present_fw != manifest_fw:
        err("manifest_mismatch", "frameworks",
            f"manifest frameworks {manifest_fw} != SDK present {present_fw}")

    if templates_dir is not None:
        tdir = Path(templates_dir)
        if not tdir.is_dir():
            err("sdk_files_missing", "templates",
                f"templates directory missing: {tdir}")
        else:
            present_tpl = sorted(
                p.name for p in tdir.iterdir() if p.is_dir())
            manifest_tpl = sorted(map(str, manifest.get("templates", [])))
            if present_tpl != manifest_tpl:
                err("manifest_mismatch", "templates",
                    f"manifest templates {manifest_tpl} != present {present_tpl}")
            missing_canon = [t for t in template_ids() if t not in present_tpl]
            if missing_canon:
                err("sdk_files_missing", "templates",
                    f"canonical templates missing: {missing_canon}")
    else:
        err("sdk_files_missing", "templates", "templates directory not resolved")

    inv = manifest.get("inventory", {})
    actual_count, actual_bytes = bundle_inventory(bundle_root)
    if inv.get("file_count") != actual_count:
        err("manifest_mismatch", "inventory.file_count",
            f"manifest file_count {inv.get('file_count')} != actual {actual_count}")
    if inv.get("total_bytes") != actual_bytes:
        err("manifest_mismatch", "inventory.total_bytes",
            f"manifest total_bytes {inv.get('total_bytes')} != actual {actual_bytes}")
    checksums_path = bundle_root / str(inv.get("checksums_file", CHECKSUMS_FILE))
    if not checksums_path.is_file():
        err("sdk_files_missing", "inventory.checksums_file",
            f"checksums file missing: {checksums_path}")
    return errors


def verify_checksums(manifest, bundle_root):
    """Verify checksums.sha256 against bundle files; return error list."""
    errors = []

    def err(code, field, message):
        errors.append({"code": code, "field": field, "message": message})

    bundle_root = Path(bundle_root)
    rel_checksums = manifest.get("inventory", {}).get("checksums_file",
                                                      CHECKSUMS_FILE)
    if rel_checksums != CHECKSUMS_FILE:
        err("invalid_manifest", "inventory.checksums_file",
            f"unsupported checksums file: {rel_checksums!r}")
        return errors
    checksums_path = bundle_root / CHECKSUMS_FILE
    if not checksums_path.is_file():
        err("checksums_missing", "checksums_file",
            f"missing checksums file: {checksums_path}")
        return errors
    entries = {}
    try:
        lines = checksums_path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        err("checksums_unreadable", "checksums_file",
            f"cannot read checksums file: {exc}")
        return errors
    for lineno, line in enumerate(lines, 1):
        if not line.strip():
            continue
        parts = line.split("  ", 1)
        if len(parts) != 2 or not re.match(r"^[0-9a-f]{64}$", parts[0]):
            err("checksums_invalid", "checksums_file",
                f"malformed checksums line {lineno}: {line!r}")
            continue
        digest, rel = parts[0], parts[1]
        if not rel or rel.startswith("/") or "\\" in rel:
            err("checksums_invalid", "checksums_file",
                f"unsafe path in checksums line {lineno}: {rel!r}")
            continue
        if any(p in ("", ".", "..") for p in rel.split("/")):
            err("checksums_invalid", "checksums_file",
                f"unsafe path in checksums line {lineno}: {rel!r}")
            continue
        if rel in entries:
            err("checksums_invalid", "checksums_file",
                f"duplicate path in checksums: {rel}")
            continue
        entries[rel] = digest

    actual = {rel: p for rel, p in iter_regular_files(bundle_root)}
    listed = set(entries.keys())
    actual_set = set(actual.keys())
    for rel in sorted(listed - actual_set):
        err("checksum_missing_file", rel,
            f"file listed in checksums but missing: {rel}")
    for rel in sorted(actual_set - listed):
        err("checksum_unlisted_file", rel,
            f"file present but not listed in checksums: {rel}")
    for rel in sorted(listed & actual_set):
        try:
            digest = sha256_file(actual[rel])
        except OSError as exc:
            err("checksum_unreadable", rel, f"cannot read {rel}: {exc}")
            continue
        if digest != entries[rel]:
            err("checksum_mismatch", rel,
                f"SHA-256 mismatch for {rel}: expected {entries[rel]}, got {digest}")
    return errors


def load_bundle_manifest(sdk_root):
    """Return manifest info dict for `sdk info` (null-safe when absent)."""
    path, searched = find_manifest(sdk_root)
    if path is None:
        return {
            "manifest": None,
            "manifest_path": None,
            "manifest_valid": None,
            "manifest_errors": [],
            "manifest_searched": searched,
        }
    manifest, errors = read_manifest_file(path)
    if not errors:
        errors = validate_manifest(manifest)
    return {
        "manifest": manifest if isinstance(manifest, dict) else None,
        "manifest_path": str(path),
        "manifest_valid": not errors,
        "manifest_errors": errors,
        "manifest_searched": searched,
    }
