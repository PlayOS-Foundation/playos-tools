# SPDX-License-Identifier: MIT
"""Read-only PlayOS asset/audio/shader/localization checks (Sprint 130).

Standard library only: parses headers with struct/zlib and never invokes an
external tool, never decodes pixel data and never modifies project files.
The output is the deterministic ``playos-asset-check-v1`` object documented in
``docs/assets.md``.
"""

import json
import os
import re
import struct
import zlib
from pathlib import Path

from .errors import CliError

REPORT_SCHEMA = "playos-asset-check-v1"
COMMAND = "asset check"
FINDING_IDS = (
    "asset.manifest",
    "asset.path",
    "asset.icon",
    "asset.image",
    "asset.audio",
    "asset.shader",
    "asset.locale",
    "asset.size",
)

MAX_FILES = 2000
MAX_FILE_BYTES = 16 * 1024 * 1024
WARN_FILE_BYTES = 8 * 1024 * 1024
HEADER_SCAN_BYTES = 64 * 1024
MAX_IMAGE_DIM = 8192
ICON_MIN_SIDE = 32
ICON_MAX_SIDE = 1024
ICON_MAX_BYTES = 4 * 1024 * 1024
MAX_SHADER_BYTES = 1024 * 1024
MAX_LOCALE_BYTES = 1024 * 1024
MAX_LOCALE_KEYS = 5000
MAX_LOCALE_KEY_LEN = 128
MAX_LOCALE_VALUE_LEN = 4096
PARITY_KEYS_SHOWN = 10

SCAN_ROOTS = ("assets", "resources", "shaders", "data")
IGNORE_DIRS = {
    ".git", "build", "dist", "out", "target", "zig-out", "node_modules",
    "cmake-build", "__pycache__",
}
LOCALE_DIR = "assets/locales"
LOCALE_RE = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")

_AUDIO_EXTS = {".wav", ".ogg", ".mp3", ".flac"}
_UNSUPPORTED_AUDIO_EXTS = {
    ".aif", ".aiff", ".opus", ".mid", ".midi", ".mod", ".xm", ".it", ".s3m",
    ".m4a", ".aac", ".wma", ".wv", ".ape",
}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg"}
_SHADER_TEXT_EXTS = {
    ".vert", ".frag", ".comp", ".geom", ".tesc", ".tese", ".vs", ".fs", ".glsl",
}
_SHADER_EXTS = _SHADER_TEXT_EXTS | {".spv"}

_PNG_VALID_DEPTHS = {
    0: {1, 2, 4, 8, 16},
    2: {8, 16},
    3: {1, 2, 4, 8},
    4: {8, 16},
    6: {8, 16},
}
_ZLIB = zlib


def _finding(fid, severity, path, message, detail=None, hint=None):
    item = {
        "id": fid,
        "severity": severity,
        "path": path,
        "message": message,
    }
    if detail is not None:
        item["detail"] = detail
    if hint:
        item["hint"] = hint
    return item


def _is_safe_rel(value):
    if not isinstance(value, str) or not value or value.strip() != value:
        return False
    if "\\" in value or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        return False
    return all(p not in ("", ".", "..") for p in value.split("/"))


def _ext(rel):
    return os.path.splitext(rel)[1].lower()


def _has_symlink_component(root, rel):
    cur = root
    for part in rel.split("/"):
        cur = cur / part
        try:
            if cur.is_symlink():
                return True
        except OSError:
            return True
    return False


def _read_limited(path, limit):
    try:
        with open(path, "rb") as fh:
            return fh.read(limit)
    except OSError:
        return None


# ── PNG / JPEG ───────────────────────────────────────────────────────────────

def _parse_png_header(data):
    """Return (info, error_kind) from bounded PNG bytes."""
    if len(data) < 8 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None, "bad_signature"
    if len(data) < 33:
        return None, "truncated"
    length = struct.unpack(">I", data[8:12])[0]
    ctype = data[12:16]
    if ctype != b"IHDR" or length != 13:
        return None, "bad_ihdr"
    stored_crc = struct.unpack(">I", data[29:33])[0]
    calc_crc = _ZLIB.crc32(data[12:29]) & 0xFFFFFFFF
    if stored_crc != calc_crc:
        return None, "bad_crc"
    w, h, bit_depth, color_type, comp, filt, interlace = struct.unpack(
        ">IIBBBBB", data[16:29])
    if color_type not in _PNG_VALID_DEPTHS or bit_depth not in _PNG_VALID_DEPTHS[color_type]:
        return None, "bad_color_type"
    if comp != 0 or filt != 0 or interlace not in (0, 1):
        return None, "bad_ihdr"
    if w == 0 or h == 0:
        return None, "zero_dimensions"
    return {
        "width": w, "height": h, "bit_depth": bit_depth,
        "color_type": color_type, "interlace": interlace,
    }, None


def _parse_jpeg_header(data):
    """Return (info, error_kind) by scanning bounded JPEG markers to SOF."""
    if len(data) < 2 or data[:2] != b"\xff\xd8":
        return None, "bad_signature"
    pos = 2
    sof_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                   0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    while pos + 1 < len(data):
        if data[pos] != 0xFF:
            return None, "bad_marker"
        while pos < len(data) and data[pos] == 0xFF:
            pos += 1
        if pos >= len(data):
            return None, "truncated"
        marker = data[pos]
        pos += 1
        if marker == 0xD9:
            break
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue
        if marker == 0xDA:
            return None, "no_sof"
        if pos + 2 > len(data):
            return None, "truncated"
        seglen = struct.unpack(">H", data[pos:pos + 2])[0]
        if seglen < 2:
            return None, "bad_segment"
        if marker in sof_markers:
            if seglen < 7 or pos + 7 > len(data):
                return None, "truncated"
            h, w = struct.unpack(">HH", data[pos + 3:pos + 7])
            if w == 0 or h == 0:
                return None, "zero_dimensions"
            return {"width": w, "height": h}, None
        pos += seglen
    return None, "no_sof"


# ── audio ────────────────────────────────────────────────────────────────────

def _check_audio_header(ext, data):
    """Return error_kind or None for a bounded header read."""
    if not data:
        return "empty"
    if ext == ".wav":
        if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
            return "bad_wav"
        pos = 12
        while pos + 8 <= len(data):
            chunk_id = data[pos:pos + 4]
            size = struct.unpack("<I", data[pos + 4:pos + 8])[0]
            if chunk_id == b"fmt ":
                return None if size >= 16 and pos + 8 + 16 <= len(data) else "bad_wav"
            pos += 8 + size + (size & 1)
        return "bad_wav"
    if ext == ".ogg":
        if len(data) < 27 or not data.startswith(b"OggS"):
            return "bad_ogg"
        return None
    if ext == ".mp3":
        if data.startswith(b"ID3"):
            return None if len(data) >= 10 else "bad_mp3"
        if len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0:
            version = (data[1] >> 3) & 0x03
            layer = (data[1] >> 1) & 0x03
            if version != 1 and layer != 0:
                return None
        return "bad_mp3"
    if ext == ".flac":
        if len(data) < 42 or not data.startswith(b"fLaC"):
            return "bad_flac"
        return None
    return "unsupported"


# ── shaders ──────────────────────────────────────────────────────────────────

def _check_shader(rel, path, ext, size):
    findings = []
    if size == 0:
        findings.append(_finding("asset.shader", "error", rel, "shader file is empty"))
        return findings
    if ext == ".spv":
        if size > MAX_SHADER_BYTES:
            findings.append(_finding(
                "asset.shader", "error", rel,
                f"SPIR-V file exceeds {MAX_SHADER_BYTES} bytes",
                {"kind": "oversized", "bytes": size}))
            return findings
        data = _read_limited(path, 20)
        if data is None:
            findings.append(_finding("asset.shader", "error", rel,
                                     "cannot read SPIR-V file"))
        elif size < 20 or size % 4 != 0 or data[:4] != b"\x03\x02\x23\x07":
            findings.append(_finding(
                "asset.shader", "error", rel,
                "SPIR-V file has an invalid header (need magic 03 02 23 07, size >= 20, multiple of 4)",
                {"kind": "bad_spirv"}))
        return findings
    if size > MAX_SHADER_BYTES:
        findings.append(_finding(
            "asset.shader", "error", rel,
            f"shader source exceeds {MAX_SHADER_BYTES} bytes",
            {"kind": "oversized", "bytes": size}))
        return findings
    raw = _read_limited(path, MAX_SHADER_BYTES + 1)
    if raw is None:
        findings.append(_finding("asset.shader", "error", rel, "cannot read shader source"))
        return findings
    if b"\x00" in raw:
        findings.append(_finding("asset.shader", "error", rel,
                                 "shader source contains NUL bytes (not text)",
                                 {"kind": "binary"}))
        return findings
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        findings.append(_finding("asset.shader", "error", rel,
                                 "shader source is not valid UTF-8",
                                 {"kind": "not_utf8"}))
        return findings
    if not text.strip():
        findings.append(_finding("asset.shader", "error", rel,
                                 "shader source is empty/whitespace only",
                                 {"kind": "empty"}))
    return findings


# ── locales ──────────────────────────────────────────────────────────────────

class _DuplicateKey(ValueError):
    def __init__(self, key):
        super().__init__(str(key))
        self.key = key


def _no_duplicate_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise _DuplicateKey(key)
        out[key] = value
    return out


def _check_locale_file(root, rel, path, size, findings):
    """Return (locale, keys) where keys is a set on success or None on failure."""
    locale = os.path.basename(rel)[:-len(".json")]
    if not LOCALE_RE.match(locale):
        findings.append(_finding(
            "asset.locale", "error", rel,
            f"invalid locale filename: {os.path.basename(rel)!r}",
            {"kind": "invalid_locale_name"}))
        return locale, None
    if size > MAX_LOCALE_BYTES:
        findings.append(_finding(
            "asset.locale", "error", rel,
            f"locale file exceeds {MAX_LOCALE_BYTES} bytes",
            {"kind": "file_too_large", "bytes": size}))
        return locale, None
    raw = _read_limited(path, MAX_LOCALE_BYTES + 1)
    if raw is None:
        findings.append(_finding("asset.locale", "error", rel,
                                 "cannot read locale file",
                                 {"kind": "unreadable"}))
        return locale, None
    if raw.startswith(b"\xef\xbb\xbf"):
        findings.append(_finding("asset.locale", "error", rel,
                                 "locale file has a UTF-8 BOM (must be plain UTF-8)",
                                 {"kind": "bad_utf8"}))
        return locale, None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        findings.append(_finding("asset.locale", "error", rel,
                                 "locale file is not valid UTF-8",
                                 {"kind": "bad_utf8"}))
        return locale, None
    try:
        obj = json.loads(text, object_pairs_hook=_no_duplicate_pairs)
    except _DuplicateKey as exc:
        findings.append(_finding(
            "asset.locale", "error", rel,
            f"duplicate locale key: {exc.key!r}",
            {"kind": "duplicate_key", "key": str(exc.key)}))
        return locale, None
    except ValueError as exc:
        findings.append(_finding(
            "asset.locale", "error", rel,
            f"invalid locale JSON: {exc}",
            {"kind": "invalid_json"}))
        return locale, None
    if not isinstance(obj, dict):
        findings.append(_finding(
            "asset.locale", "error", rel,
            "locale file must be a flat JSON object of string values",
            {"kind": "not_object"}))
        return locale, None
    keys = set()
    bad = []
    for key, value in sorted(obj.items(), key=lambda kv: str(kv[0]).encode("utf-8")):
        if (not isinstance(key, str) or not key or len(key) > MAX_LOCALE_KEY_LEN
                or not isinstance(value, str) or len(value) > MAX_LOCALE_VALUE_LEN):
            bad.append(str(key)[:64])
            continue
        keys.add(key)
    if bad:
        findings.append(_finding(
            "asset.locale", "error", rel,
            "locale values must be strings (keys <= 128 chars, values <= 4096 chars)",
            {"kind": "invalid_value", "keys": sorted(bad)[:PARITY_KEYS_SHOWN],
             "count": len(bad)}))
        return locale, None
    if len(keys) > MAX_LOCALE_KEYS:
        findings.append(_finding(
            "asset.locale", "error", rel,
            f"locale has more than {MAX_LOCALE_KEYS} keys",
            {"kind": "too_many_keys", "count": len(keys)}))
        return locale, None
    if not keys:
        findings.append(_finding("asset.locale", "warning", rel,
                                 "locale file is empty",
                                 {"kind": "empty_locale"}))
    return locale, keys


def _check_locales(project, findings, state, max_files):
    """Check assets/locales/. Returns locale entries processed (count)."""
    locale_dir = project / "assets" / "locales"
    if not locale_dir.exists() and not locale_dir.is_symlink():
        return 0
    if locale_dir.is_symlink() or not locale_dir.is_dir():
        findings.append(_finding("asset.path", "error", LOCALE_DIR,
                                 "assets/locales must be a directory (symlinks are not followed)"))
        return 0
    try:
        entries = sorted(os.scandir(locale_dir),
                         key=lambda e: e.name.encode("utf-8"))
    except OSError:
        findings.append(_finding("asset.locale", "error", LOCALE_DIR,
                                 "cannot read assets/locales",
                                 {"kind": "unreadable"}))
        return 0
    files = []
    for entry in entries:
        if entry.name.startswith("."):
            continue
        rel = f"{LOCALE_DIR}/{entry.name}"
        if entry.is_symlink():
            findings.append(_finding("asset.path", "error", rel,
                                     "symlinks are not allowed in the project"))
            continue
        if entry.is_dir(follow_symlinks=False):
            findings.append(_finding(
                "asset.locale", "error", rel,
                "locale files must be direct children of assets/locales",
                {"kind": "invalid_locale_name"}))
            continue
        if not entry.is_file(follow_symlinks=False):
            continue
        if not entry.name.endswith(".json"):
            findings.append(_finding(
                "asset.locale", "error", rel,
                "locale files must be named <locale>.json",
                {"kind": "invalid_locale_name"}))
            continue
        files.append((rel, Path(entry.path), entry.stat(follow_symlinks=False).st_size))
    files.sort(key=lambda item: item[0].encode("utf-8"))
    locales = {}
    for rel, path, size in files:
        state["files"] += 1
        if state["files"] > max_files:
            if not state["too_many"]:
                state["too_many"] = True
                findings.append(_finding(
                    "asset.size", "error", ".",
                    f"too many files scanned (limit {max_files})",
                    {"kind": "too_many_files", "limit": max_files}))
            break
        locale, keys = _check_locale_file(project, rel, path, size, findings)
        if keys is not None:
            locales[locale] = (rel, keys)
    if "en" not in locales:
        if not any(f["id"] == "asset.locale" and f["path"].startswith(LOCALE_DIR + "/en.json")
                   for f in findings):
            findings.append(_finding(
                "asset.locale", "error", f"{LOCALE_DIR}/en.json",
                "assets/locales exists but en.json (baseline locale) is missing",
                {"kind": "missing_baseline"}))
        return len(files)
    en_rel, en_keys = locales["en"]
    for locale in sorted(locales):
        if locale == "en":
            continue
        rel, keys = locales[locale]
        missing = sorted(en_keys - keys)
        extra = sorted(keys - en_keys)
        if missing:
            findings.append(_finding(
                "asset.locale", "warning", rel,
                f"locale {locale} is missing {len(missing)} key(s) present in en.json",
                {"kind": "missing_keys", "locale": locale,
                 "missing_keys": missing[:PARITY_KEYS_SHOWN],
                 "missing_count": len(missing)}))
        if extra:
            findings.append(_finding(
                "asset.locale", "warning", rel,
                f"locale {locale} has {len(extra)} key(s) not in en.json",
                {"kind": "extra_keys", "locale": locale,
                 "extra_keys": extra[:PARITY_KEYS_SHOWN],
                 "extra_count": len(extra)}))
    return len(files)


# ── scanning and checks ──────────────────────────────────────────────────────

def _walk_scan_roots(project, findings, state, max_files):
    """Walk the scan roots; returns list of (rel, path, size) sorted by rel."""
    entries = []
    stack = []
    for name in SCAN_ROOTS:
        d = project / name
        if d.is_dir() and not d.is_symlink():
            stack.append((name, d))
        elif d.is_symlink():
            findings.append(_finding("asset.path", "error", name,
                                     "symlinks are not allowed in the project"))
    stack.sort(key=lambda item: item[0].encode("utf-8"))
    while stack:
        rel_dir, dirpath = stack.pop(0)
        try:
            children = sorted(os.scandir(dirpath),
                              key=lambda e: e.name.encode("utf-8"))
        except OSError:
            continue
        subdirs = []
        for entry in children:
            if entry.name.startswith("."):
                continue
            rel = f"{rel_dir}/{entry.name}"
            if entry.name in IGNORE_DIRS or entry.name.startswith("build-"):
                continue
            try:
                if entry.is_symlink():
                    findings.append(_finding("asset.path", "error", rel,
                                             "symlinks are not allowed in the project"))
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if rel == LOCALE_DIR:
                        continue
                    subdirs.append((rel, Path(entry.path)))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                size = entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
            state["files"] += 1
            if state["files"] > max_files:
                if not state["too_many"]:
                    state["too_many"] = True
                    findings.append(_finding(
                        "asset.size", "error", ".",
                        f"too many files scanned (limit {max_files})",
                        {"kind": "too_many_files", "limit": max_files}))
                return entries
            entries.append((rel, Path(entry.path), size))
        subdirs.sort(key=lambda item: item[0].encode("utf-8"))
        stack = subdirs + stack
    entries.sort(key=lambda item: item[0].encode("utf-8"))
    return entries


def _check_image(rel, path, ext, size, findings, *, icon):
    fid = "asset.icon" if icon else "asset.image"
    if icon and ext != ".png":
        findings.append(_finding(
            "asset.icon", "error", rel,
            f"manifest icon must be a PNG file (got {ext or 'no extension'})",
            {"kind": "not_png"}))
        return
    if icon and size > ICON_MAX_BYTES:
        findings.append(_finding(
            "asset.icon", "error", rel,
            f"icon exceeds {ICON_MAX_BYTES} bytes (got {size})",
            {"kind": "too_large", "bytes": size}))
        return
    if size > MAX_FILE_BYTES:
        return
    data = _read_limited(path, HEADER_SCAN_BYTES)
    if data is None:
        findings.append(_finding(fid, "error", rel, "cannot read image file",
                                 {"kind": "unreadable"}))
        return
    if ext == ".png":
        info, err = _parse_png_header(data)
    else:
        info, err = _parse_jpeg_header(data)
    if err is not None:
        findings.append(_finding(fid, "error", rel,
                                 f"invalid {ext[1:].upper()} header ({err})",
                                 {"kind": err}))
        return
    w, h = info.get("width", 0), info.get("height", 0)
    if w > MAX_IMAGE_DIM or h > MAX_IMAGE_DIM:
        findings.append(_finding(
            fid, "error", rel,
            f"image dimensions exceed {MAX_IMAGE_DIM}px ({w}x{h})",
            {"kind": "too_large_dims", "width": w, "height": h}))
        return
    if icon:
        if w != h:
            findings.append(_finding(
                "asset.icon", "error", rel,
                f"icon must be square (got {w}x{h})",
                {"kind": "not_square", "width": w, "height": h}))
        elif not (ICON_MIN_SIDE <= w <= ICON_MAX_SIDE):
            findings.append(_finding(
                "asset.icon", "error", rel,
                f"icon side must be {ICON_MIN_SIDE}..{ICON_MAX_SIDE}px (got {w})",
                {"kind": "bad_dimensions", "width": w, "height": h}))


def _check_audio(rel, path, ext, size, findings):
    if size == 0:
        findings.append(_finding("asset.audio", "error", rel,
                                 "audio file is empty", {"kind": "empty"}))
        return
    if size > MAX_FILE_BYTES:
        return
    data = _read_limited(path, min(size, HEADER_SCAN_BYTES))
    if data is None:
        findings.append(_finding("asset.audio", "error", rel,
                                 "cannot read audio file", {"kind": "unreadable"}))
        return
    err = _check_audio_header(ext, data)
    if err is not None:
        findings.append(_finding(
            "asset.audio", "error", rel,
            f"invalid audio header ({err})", {"kind": err, "format": ext[1:]}))


def run_asset_check(path=".", *, env=None, max_files=MAX_FILES):
    """Run the read-only asset check and return a playos-asset-check-v1 dict."""
    project = Path(path).expanduser()
    if not project.exists() or not project.is_dir():
        raise CliError(f"project directory not found: {project}",
                       code="project_missing", exit_code=1)

    findings = []
    manifest_obj = None
    manifest_path = project / "manifest.json"
    if manifest_path.is_symlink():
        findings.append(_finding("asset.path", "error", "manifest.json",
                                 "symlinks are not allowed in the project"))
    elif not manifest_path.is_file():
        findings.append(_finding("asset.manifest", "error", "manifest.json",
                                 "manifest.json not found", {"kind": "missing"}))
    else:
        raw = _read_limited(manifest_path, MAX_FILE_BYTES)
        if raw is None:
            findings.append(_finding("asset.manifest", "error", "manifest.json",
                                     "cannot read manifest.json", {"kind": "unreadable"}))
        else:
            try:
                manifest_obj = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                findings.append(_finding(
                    "asset.manifest", "error", "manifest.json",
                    f"manifest.json is not valid JSON: {exc}", {"kind": "invalid_json"}))
        if manifest_obj is not None and not isinstance(manifest_obj, dict):
            findings.append(_finding(
                "asset.manifest", "error", "manifest.json",
                "manifest.json must be a JSON object", {"kind": "not_object"}))
            manifest_obj = None

    project_info = {
        "id": None, "name": None, "version": None,
    }
    icon_rel = None
    if isinstance(manifest_obj, dict):
        for key in ("id", "name", "version"):
            val = manifest_obj.get(key)
            project_info[key] = val if isinstance(val, str) else None
        icon_val = manifest_obj.get("icon")
        if isinstance(icon_val, str) and icon_val:
            icon_rel = icon_val

    state = {"files": 0, "too_many": False}
    entries = _walk_scan_roots(project, findings, state, max_files)
    locale_count = _check_locales(project, findings, state, max_files)
    del locale_count

    if icon_rel is None:
        findings.append(_finding(
            "asset.icon", "error", "manifest.json",
            "icon is not declared in manifest.json", {"kind": "missing"}))
    elif not _is_safe_rel(icon_rel):
        findings.append(_finding(
            "asset.icon", "error", "manifest.json",
            f"icon path is not a safe project-relative path: {icon_rel!r}",
            {"kind": "invalid_path"}))
        icon_rel = None
    elif _has_symlink_component(project, icon_rel):
        findings.append(_finding("asset.path", "error", icon_rel,
                                 "symlinks are not allowed in the project"))
        icon_rel = None
    elif not (project / icon_rel).is_file():
        findings.append(_finding("asset.icon", "error", icon_rel,
                                 f"icon not found: {icon_rel}",
                                 {"kind": "missing"}))
        icon_rel = None

    seen = {rel for rel, _, _ in entries}
    work = list(entries)
    if icon_rel is not None and icon_rel not in seen:
        try:
            st = (project / icon_rel).stat()
        except OSError:
            st = None
        if st is not None:
            state["files"] += 1
            work.append((icon_rel, project / icon_rel, st.st_size))
            seen.add(icon_rel)
    work.sort(key=lambda item: item[0].encode("utf-8"))

    for rel, fpath, size in work:
        ext = _ext(rel)
        if size > WARN_FILE_BYTES:
            findings.append(_finding(
                "asset.size", "warning", rel,
                f"file is larger than {WARN_FILE_BYTES} bytes ({size} bytes)",
                {"kind": "large_file", "bytes": size}))
        if size > MAX_FILE_BYTES:
            findings.append(_finding(
                "asset.size", "warning", rel,
                f"file is larger than {MAX_FILE_BYTES} bytes; deep parse skipped",
                {"kind": "skipped_deep_parse", "bytes": size}))
            continue
        if rel == icon_rel:
            if ext in (".png", ".jpg", ".jpeg"):
                _check_image(rel, fpath, ext, size, findings, icon=True)
            else:
                _check_image(rel, fpath, ext, size, findings, icon=True)
            continue
        if ext in _IMAGE_EXTS:
            _check_image(rel, fpath, ext, size, findings, icon=False)
        elif ext in _AUDIO_EXTS:
            _check_audio(rel, fpath, ext, size, findings)
        elif ext in _UNSUPPORTED_AUDIO_EXTS:
            findings.append(_finding(
                "asset.audio", "warning", rel,
                f"unsupported audio format: {ext}",
                {"kind": "unsupported_extension", "extension": ext}))
        elif ext in _SHADER_TEXT_EXTS or ext == ".spv":
            findings.extend(_check_shader(rel, fpath, ext, size))
        elif rel.startswith("shaders/"):
            findings.append(_finding(
                "asset.shader", "warning", rel,
                "unknown file in shaders/",
                {"kind": "unknown_file", "extension": ext}))

    findings.sort(key=lambda f: (
        f.get("path", ""), f["id"], f["message"],
        json.dumps(f.get("detail"), sort_keys=True, ensure_ascii=False)
        if "detail" in f else "",
    ))
    errors = sum(1 for f in findings if f["severity"] == "error")
    warnings = sum(1 for f in findings if f["severity"] == "warning")
    return {
        "schema": REPORT_SCHEMA,
        "ok": errors == 0,
        "command": COMMAND,
        "project": project_info,
        "findings": findings,
        "summary": {
            "errors": errors,
            "warnings": warnings,
            "files_scanned": state["files"],
        },
        "warnings": [f["message"] for f in findings if f["severity"] == "warning"],
        "parked": [],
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
