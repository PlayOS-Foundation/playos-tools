# SPDX-License-Identifier: MIT
"""Deterministic `.gpk` package writer/verifier/inspector (Sprint 93).

Format: package-format.md (Part X). Canonical JSON (sorted keys, compact
separators, UTF-8, no trailing newline); files sorted byte-wise by path;
Merkle leaves SHA256(path || 0x00 || blob); raw Ed25519 signature over the
bytes before the trailing sig_len field.
"""

import base64
import fnmatch
import hashlib
import json
import os
import re
import secrets
import stat
import struct
import tempfile
from pathlib import Path

from . import ed25519
from .errors import CliError
from .manifest import is_safe_id, validate_manifest
from .sdk_info import api_version_from_header, resolve_sdk_root

MAGIC = b"GPK1"
SIG_LEN = 64
CHUNK = 1024 * 1024
HEADER_MAX = 16 * 1024 * 1024
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"
HEADER_SCHEMA_SHA256 = "692ff3fe9da709438e743482a116368a62d7154a258850301de4c5f1727f6f2b"
CATALOG_SCHEMA_SHA256 = "27bc34fe00d3c5cc343a51dd6ac1785e03f1bc6eb184867993938ad39a4ea008"
GPD_HEADER_SCHEMA_SHA256 = "9545366b447305dcefc210801a60fbd1cd3f256a810f3073f2f1c52ff31c2265"
STORE_DELTAS_SCHEMA_SHA256 = "1e27966f9587a70e3cdd650b5695cb13f83705890fd51f041c5563996a7df1f2"

# Development manifest key embedded in playos-init (src/security/game_key.h) and
# playos-refdistro/keys/dev/manifest-key.pub. Tests assert equality when present.
BUNDLED_DEV_PUBKEY = bytes.fromhex(
    "ac908bc7d69f3a582c2f62c54b231a9ff2b9814983af3355cffc11473e0cc05d")


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def bundled_schema_bytes(name):
    return (SCHEMA_DIR / name).read_bytes()


def bundled_schema_sha256(name):
    return hashlib.sha256(bundled_schema_bytes(name)).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


# ── keys ──────────────────────────────────────────────────────────────────────

def pubkey_b64(pub):
    return base64.b64encode(bytes(pub)).decode("ascii")


def pubkey_fingerprint(pub):
    return hashlib.sha256(bytes(pub)).hexdigest()


def decode_secret_key(raw, *, source="key", exit_code=4):
    if len(raw) == 32:
        return bytes(raw)
    try:
        text = raw.decode("ascii").strip()
    except UnicodeDecodeError:
        text = ""
    if len(text) == 64 and all(c in "0123456789abcdefABCDEF" for c in text):
        seed = bytes.fromhex(text)
        if len(seed) == 32:
            return seed
    raise CliError(
        f"invalid Ed25519 secret key file: {source} (expected 64-hex seed or 32 raw bytes)",
        code="invalid_key", exit_code=exit_code,
    )


def decode_public_key(raw, *, source="key", exit_code=1):
    if len(raw) == 32:
        return bytes(raw)
    try:
        text = raw.decode("ascii").strip()
    except UnicodeDecodeError:
        text = ""
    if len(text) == 64 and all(c in "0123456789abcdefABCDEF" for c in text):
        key = bytes.fromhex(text)
        if len(key) == 32:
            return key
    try:
        key = base64.b64decode(text.encode("ascii"), validate=True)
    except Exception:
        key = b""
    if len(key) == 32:
        return key
    raise CliError(
        f"invalid Ed25519 public key file: {source} "
        "(expected 32 raw bytes, 64 hex chars or base64)",
        code="invalid_key", exit_code=exit_code,
    )


def _write_secret_file(path, seed):
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(seed.hex() + "\n")


def load_signing_key(explicit=None, env=None):
    """Resolve the signing seed: --key > PLAYOS_DEV_KEY > ~/.playos/dev-key.sec.

    The default key is created on first use (0600 seed + sibling dev-key.pub).
    """
    env = os.environ if env is None else env
    source = "explicit"
    if explicit:
        path = Path(explicit).expanduser()
        must_exist = True
    elif env.get("PLAYOS_DEV_KEY"):
        path = Path(env["PLAYOS_DEV_KEY"]).expanduser()
        source = "PLAYOS_DEV_KEY"
        must_exist = True
    else:
        path = Path.home() / ".playos" / "dev-key.sec"
        source = "default"
        must_exist = False

    created = False
    if not path.is_file():
        if must_exist:
            raise CliError(f"signing key not found: {path}", code="key_not_found",
                           exit_code=4)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.parent.name == ".playos":
                try:
                    os.chmod(str(path.parent), 0o700)
                except OSError:
                    pass
            seed = secrets.token_bytes(32)
            _write_secret_file(path, seed)
            pub = ed25519.public_key(seed)
            pub_path = path.with_name("dev-key.pub")
            pub_path.write_bytes(pub)
            os.chmod(str(pub_path), 0o644)
            created = True
        except OSError as exc:
            raise CliError(f"cannot create dev signing key {path}: {exc}",
                           code="key_create_failed", exit_code=4)
    try:
        seed = decode_secret_key(path.read_bytes(), source=str(path), exit_code=4)
    except OSError as exc:
        raise CliError(f"cannot read signing key {path}: {exc}",
                       code="key_unreadable", exit_code=4)
    pub = ed25519.public_key(seed)
    return {
        "seed": seed,
        "path": str(path),
        "source": source,
        "created": created,
        "public": pub,
        "public_b64": pubkey_b64(pub),
        "fingerprint": pubkey_fingerprint(pub),
    }


def load_public_key(explicit=None, *, exit_code=1):
    """Resolve a verify public key: --key file, else bundled dev public key."""
    if not explicit:
        return BUNDLED_DEV_PUBKEY, "dev key"
    path = Path(explicit).expanduser()
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise CliError(f"cannot read public key {path}: {exc}",
                       code="key_unreadable", exit_code=exit_code)
    pub = decode_public_key(raw, source=str(path), exit_code=exit_code)
    label = "dev key" if pub == BUNDLED_DEV_PUBKEY else f"custom key ({path.name})"
    return pub, label


# ── path safety / collection ──────────────────────────────────────────────────

def _normalize_rel_path(rel):
    if not isinstance(rel, str) or not rel:
        raise CliError("empty or non-string path in package", code="unsafe_path",
                       exit_code=1)
    if "\\" in rel or "\x00" in rel or rel.startswith("/"):
        raise CliError(f"unsafe path in package: {rel!r}", code="unsafe_path",
                       exit_code=1)
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise CliError(f"unsafe path in package: {rel!r}", code="unsafe_path",
                       exit_code=1)
    if any(ord(c) < 0x20 for c in rel):
        raise CliError(f"unsafe control character in path: {rel!r}",
                       code="unsafe_path", exit_code=1)
    return rel


def _load_pkgignore(project):
    path = Path(project) / ".pkgignore"
    if path.is_symlink():
        raise CliError(".pkgignore must not be a symlink", code="unsupported_file",
                       exit_code=3)
    if not path.is_file():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise CliError(f"cannot read .pkgignore: {exc}", code="packaging_error",
                       exit_code=3)
    patterns = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        patterns.append(s)
    return patterns


def _ignored(rel, patterns):
    if fnmatch.fnmatchcase(rel, "*.gpk"):
        return True
    for pat in patterns:
        if pat.endswith("/"):
            d = pat.rstrip("/")
            if not d:
                continue
            if rel == d or rel.startswith(d + "/"):
                return True
        elif fnmatch.fnmatchcase(rel, pat):
            return True
    return False


def collect_project_files(project, exclude_path=None):
    """Collect regular project files (excluding dotfiles, *.gpk, .pkgignore)."""
    project = Path(project).resolve()
    patterns = _load_pkgignore(project)
    exclude = Path(exclude_path).resolve() if exclude_path else None
    collected = []

    def walk(dirpath, rel_prefix):
        try:
            entries = sorted(os.scandir(dirpath),
                             key=lambda e: e.name.encode("utf-8"))
        except OSError as exc:
            raise CliError(f"cannot scan project directory {dirpath}: {exc}",
                           code="packaging_error", exit_code=3)
        for entry in entries:
            if entry.name.startswith("."):
                continue
            rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
            if entry.is_symlink():
                raise CliError(f"symlink not supported in package: {rel}",
                               code="unsupported_file", exit_code=3)
            if entry.is_dir(follow_symlinks=False):
                walk(Path(entry.path), rel)
                continue
            if not entry.is_file(follow_symlinks=False):
                raise CliError(f"non-regular file not supported in package: {rel}",
                               code="unsupported_file", exit_code=3)
            if rel == "manifest.json":
                continue
            if _ignored(rel, patterns):
                continue
            p = Path(entry.path)
            if exclude is not None and p.resolve() == exclude:
                continue
            _normalize_rel_path(rel)
            collected.append((rel, p))

    walk(project, "")
    collected.sort(key=lambda item: item[0].encode("utf-8"))
    return collected


# ── hashes / Merkle ───────────────────────────────────────────────────────────

def _hash_blob_pair_bytes(rel, data):
    h = hashlib.sha256()
    leaf = hashlib.sha256()
    leaf.update(rel.encode("utf-8"))
    leaf.update(b"\x00")
    h.update(data)
    leaf.update(data)
    return len(data), h.hexdigest(), leaf.digest()


def _hash_blob_pair_file(rel, path):
    h = hashlib.sha256()
    leaf = hashlib.sha256()
    leaf.update(rel.encode("utf-8"))
    leaf.update(b"\x00")
    total = 0
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                h.update(chunk)
                leaf.update(chunk)
    except OSError as exc:
        raise CliError(f"cannot read project file {path}: {exc}",
                       code="packaging_error", exit_code=3)
    return total, h.hexdigest(), leaf.digest()


def merkle_root(leaves):
    if not leaves:
        raise ValueError("merkle tree requires at least one leaf")
    level = list(leaves)
    while len(level) > 1:
        nxt = []
        for i in range(0, len(level) - 1, 2):
            nxt.append(hashlib.sha256(level[i] + level[i + 1]).digest())
        if len(level) % 2 == 1:
            nxt.append(level[-1])
        level = nxt
    return level[0].hex()


# ── package writer ────────────────────────────────────────────────────────────

def _file_range_factory(path, start, length):
    def factory():
        remaining = length
        with open(path, "rb") as f:
            f.seek(start)
            while remaining > 0:
                chunk = f.read(min(CHUNK, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk
    return factory


def package_project(project, out_path, *, key=None, env=None, sdk_root=None):
    env = os.environ if env is None else env
    project = Path(project).expanduser().resolve()
    if not project.is_dir():
        raise CliError(f"project directory not found: {project}",
                       code="invalid_project", exit_code=2)
    manifest_path = project / "manifest.json"
    if not manifest_path.is_file():
        raise CliError(f"manifest.json not found in {project}",
                       code="invalid_manifest", exit_code=2)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise CliError(f"cannot read manifest.json: {exc}", code="invalid_manifest",
                       exit_code=2)

    sdk_root_path = (Path(sdk_root) if sdk_root
                     else resolve_sdk_root(env)[0])
    max_api = api_version_from_header(sdk_root_path)[0] or 1
    errors = validate_manifest(manifest, root=project, max_api_version=max_api)
    if errors:
        raise CliError("manifest validation failed", code="invalid_manifest",
                       exit_code=2, extra={"errors": errors})
    app_id = manifest["id"]
    if not is_safe_id(app_id):
        raise CliError(f"unsafe app id: {app_id!r}", code="invalid_manifest",
                       exit_code=2)

    out = Path(out_path).expanduser().resolve()
    if out.is_dir():
        raise CliError(f"output path is a directory: {out}",
                       code="packaging_error", exit_code=3)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CliError(f"cannot create output directory {out.parent}: {exc}",
                       code="packaging_error", exit_code=3)

    signing = load_signing_key(key, env)

    files = collect_project_files(project, exclude_path=out)
    available = {rel for rel, _ in files} | {"manifest.json"}
    exe = manifest.get("executable")
    if isinstance(exe, str) and exe not in available:
        raise CliError(
            f"manifest executable not found in project files: {exe}",
            code="missing_executable", exit_code=3,
            hint="build/stage the executable (e.g. bin/game) before packaging")
    icon = manifest.get("icon")
    if isinstance(icon, str) and icon not in available:
        raise CliError(
            f"manifest icon not found in project files: {icon}",
            code="missing_icon", exit_code=3,
            hint="keep the icon path outside .pkgignore / ignored dotfiles")
    manifest_blob = canonical_json(manifest)
    all_items = list(files) + [("manifest.json", None)]
    all_items.sort(key=lambda item: item[0].encode("utf-8"))

    entries = []
    leaves = []
    for rel, path in all_items:
        if rel == "manifest.json":
            size, sha_hex, leaf = _hash_blob_pair_bytes(rel, manifest_blob)
        else:
            size, sha_hex, leaf = _hash_blob_pair_file(rel, path)
        entries.append({"path": rel, "size": size, "sha256": sha_hex})
        leaves.append(leaf)
    root = merkle_root(leaves)

    header = {
        "format": "gpk-1",
        "app_id": app_id,
        "type": "game",
        "version": manifest["version"],
        "api_version": manifest["api_version"],
        "architecture": manifest["architecture"],
        "installed_manifest": manifest,
        "files": entries,
        "merkle_root": root,
        "data_version": 1,
        "sig_alg": "ed25519",
    }
    if isinstance(manifest.get("name"), str):
        header["name"] = manifest["name"]
    if isinstance(manifest.get("graphics"), str):
        header["graphics"] = manifest["graphics"]
    header_bytes = canonical_json(header)
    if len(header_bytes) > HEADER_MAX:
        raise CliError("package header exceeds size limit", code="packaging_error",
                       exit_code=3)

    tmp_path = None
    try:
        fd, tmp_name = tempfile.mkstemp(dir=str(out.parent),
                                        prefix=".playos-pkg-", suffix=".tmp")
        tmp_path = Path(tmp_name)
        signed_len = 4 + 4 + len(header_bytes) + sum(e["size"] for e in entries)
        with os.fdopen(fd, "wb") as f:
            f.write(MAGIC)
            f.write(struct.pack("<I", len(header_bytes)))
            f.write(header_bytes)
            for (rel, path), entry in zip(all_items, entries):
                if rel == "manifest.json":
                    f.write(manifest_blob)
                    continue
                h = hashlib.sha256()
                total = 0
                with open(path, "rb") as src:
                    while True:
                        chunk = src.read(CHUNK)
                        if not chunk:
                            break
                        total += len(chunk)
                        h.update(chunk)
                        f.write(chunk)
                if total != entry["size"] or h.hexdigest() != entry["sha256"]:
                    raise CliError(
                        f"project file changed during packaging: {rel}",
                        code="packaging_error", exit_code=3)
            f.flush()
            os.fsync(f.fileno())
        if tmp_path.stat().st_size != signed_len:
            raise CliError("internal package size mismatch", code="packaging_error",
                           exit_code=3)
        factory = _file_range_factory(tmp_path, 0, signed_len)
        try:
            signature = ed25519.sign_stream(signing["seed"], factory)
        except Exception as exc:
            raise CliError(f"Ed25519 signing failed: {exc}", code="signing_error",
                           exit_code=4)
        if len(signature) != SIG_LEN:
            raise CliError("internal signing length error", code="signing_error",
                           exit_code=4)
        with open(tmp_path, "ab") as f:
            f.write(struct.pack("<I", SIG_LEN))
            f.write(signature)
            f.flush()
            os.fsync(f.fileno())
        os.replace(str(tmp_path), str(out))
        tmp_path = None
        try:
            os.chmod(str(out), 0o644)
        except OSError:
            pass
    except CliError:
        raise
    except OSError as exc:
        raise CliError(f"packaging I/O error: {exc}", code="packaging_error",
                       exit_code=3)
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass

    pkg_sha = sha256_file(out)
    return {
        "ok": True,
        "project": str(project),
        "output": str(out),
        "app_id": app_id,
        "version": manifest["version"],
        "size": out.stat().st_size,
        "sha256": pkg_sha,
        "merkle_root": root,
        "files": len(entries),
        "header_len": len(header_bytes),
        "signing_key": signing["path"],
        "signing_key_source": signing["source"],
        "signing_key_created": signing["created"],
        "public_key_b64": signing["public_b64"],
        "public_key_fingerprint": signing["fingerprint"],
    }


# ── parser / verifier / inspector ────────────────────────────────────────────

def _read_header_structure(path):
    p = Path(path).expanduser()
    try:
        file_size = p.stat().st_size
    except OSError as exc:
        raise CliError(f"cannot read package {p}: {exc}", code="file_not_found",
                       exit_code=1)
    try:
        with open(p, "rb") as f:
            magic = f.read(4)
            if magic != MAGIC:
                raise CliError("unsupported package format (bad magic)",
                               code="unsupported_format", exit_code=1)
            raw_len = f.read(4)
            if len(raw_len) != 4:
                raise CliError("truncated package header length",
                               code="invalid_structure", exit_code=1)
            header_len = struct.unpack("<I", raw_len)[0]
            if header_len == 0 or header_len > HEADER_MAX:
                raise CliError("invalid package header length",
                               code="invalid_structure", exit_code=1)
            if 8 + header_len > file_size:
                raise CliError("truncated package header",
                               code="invalid_structure", exit_code=1)
            header_bytes = f.read(header_len)
            if len(header_bytes) != header_len:
                raise CliError("truncated package header",
                               code="invalid_structure", exit_code=1)
    except CliError:
        raise
    except OSError as exc:
        raise CliError(f"cannot read package {p}: {exc}", code="file_not_found",
                       exit_code=1)
    return p, file_size, header_bytes


def _parse_header(header_bytes):
    try:
        header = json.loads(header_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise CliError(f"invalid package header JSON: {exc}", code="invalid_header",
                       exit_code=1)
    if not isinstance(header, dict):
        raise CliError("package header must be a JSON object", code="invalid_header",
                       exit_code=1)
    if header.get("format") != "gpk-1":
        raise CliError(f"unsupported package format: {header.get('format')!r}",
                       code="unsupported_format", exit_code=1)
    required = ("format", "app_id", "type", "version", "api_version",
                "architecture", "installed_manifest", "files", "merkle_root",
                "sig_alg")
    for key in required:
        if key not in header:
            raise CliError(f"package header missing field: {key}",
                           code="invalid_header", exit_code=1)
    if not isinstance(header["app_id"], str) or not is_safe_id(header["app_id"]):
        raise CliError("invalid app_id in package header", code="invalid_header",
                       exit_code=1)
    if header["type"] != "game":
        raise CliError(f"unsupported package type: {header['type']!r}",
                       code="unsupported_type", exit_code=1)
    if not isinstance(header["version"], str) or not header["version"]:
        raise CliError("invalid version in package header", code="invalid_header",
                       exit_code=1)
    if (not isinstance(header["api_version"], int)
            or isinstance(header["api_version"], bool)
            or header["api_version"] < 1):
        raise CliError("invalid api_version in package header",
                       code="invalid_header", exit_code=1)
    if not isinstance(header["architecture"], str) or not header["architecture"]:
        raise CliError("invalid architecture in package header",
                       code="invalid_header", exit_code=1)
    if header["sig_alg"] != "ed25519":
        raise CliError(f"unsupported sig_alg: {header['sig_alg']!r}",
                       code="invalid_header", exit_code=1)
    if not isinstance(header["merkle_root"], str) \
            or not HEX64_RE.match(header["merkle_root"]):
        raise CliError("invalid merkle_root in package header",
                       code="invalid_header", exit_code=1)
    if "data_version" in header and (
            not isinstance(header["data_version"], int)
            or isinstance(header["data_version"], bool)
            or header["data_version"] < 1):
        raise CliError("invalid data_version in package header",
                       code="invalid_header", exit_code=1)
    for key in ("name", "graphics"):
        if key in header and not isinstance(header[key], str):
            raise CliError(f"invalid {key} in package header", code="invalid_header",
                           exit_code=1)

    files = header["files"]
    if not isinstance(files, list) or not files:
        raise CliError("package files must be a non-empty array",
                       code="invalid_header", exit_code=1)
    seen = set()
    paths = []
    for i, entry in enumerate(files):
        if not isinstance(entry, dict):
            raise CliError(f"package files[{i}] must be an object",
                           code="invalid_header", exit_code=1)
        if set(entry.keys()) != {"path", "size", "sha256"}:
            raise CliError(f"package files[{i}] has missing/extra keys",
                           code="invalid_header", exit_code=1)
        rel = _normalize_rel_path(entry["path"])
        if rel in seen:
            raise CliError(f"duplicate path in package: {rel}",
                           code="duplicate_path", exit_code=1)
        seen.add(rel)
        if (not isinstance(entry["size"], int) or isinstance(entry["size"], bool)
                or entry["size"] < 0):
            raise CliError(f"invalid size for {rel}", code="invalid_header",
                           exit_code=1)
        if not isinstance(entry["sha256"], str) or not HEX64_RE.match(entry["sha256"]):
            raise CliError(f"invalid sha256 for {rel}", code="invalid_header",
                           exit_code=1)
        paths.append(rel)
    if paths != sorted(paths, key=lambda s: s.encode("utf-8")):
        raise CliError("package files are not sorted by path", code="invalid_header",
                       exit_code=1)
    if "manifest.json" not in seen:
        raise CliError("package has no manifest.json entry", code="manifest_missing",
                       exit_code=1)
    if sum(1 for e in files if e["path"] == "manifest.json") != 1:
        raise CliError("package has duplicate manifest.json entries",
                       code="duplicate_path", exit_code=1)

    installed = header["installed_manifest"]
    if not isinstance(installed, dict):
        raise CliError("installed_manifest must be an object",
                       code="invalid_manifest", exit_code=1)
    if installed.get("id") != header["app_id"]:
        raise CliError("installed_manifest id must equal app_id",
                       code="manifest_mismatch", exit_code=1)
    return header


def verify_package(path, *, key=None, expected_arch="x86_64", max_api=None,
                   sdk_root=None, env=None):
    env = os.environ if env is None else env
    p, file_size, header_bytes = _read_header_structure(path)
    header = _parse_header(header_bytes)

    if max_api is None:
        root = Path(sdk_root) if sdk_root else resolve_sdk_root(env)[0]
        max_api = api_version_from_header(root)[0] or 1
    if header["api_version"] > max_api:
        raise CliError(
            f"package requires api_version {header['api_version']} > supported {max_api}",
            code="api_too_new", exit_code=1)
    if header["architecture"] != expected_arch:
        raise CliError(
            f"package architecture {header['architecture']!r} != {expected_arch!r}",
            code="arch_mismatch", exit_code=1)
    errors = validate_manifest(header["installed_manifest"], max_api_version=max_api)
    if errors:
        raise CliError("installed_manifest is invalid", code="invalid_manifest",
                       exit_code=1, extra={"errors": errors})

    files = header["files"]
    blobs_start = 8 + len(header_bytes)
    blobs_size = sum(e["size"] for e in files)
    trailer_start = file_size - (4 + SIG_LEN)
    if trailer_start < blobs_start:
        raise CliError("package is truncated (payload/signature)",
                       code="invalid_structure", exit_code=1)
    with open(p, "rb") as f:
        f.seek(trailer_start)
        raw_sig_len = f.read(4)
        if len(raw_sig_len) != 4:
            raise CliError("package is truncated (sig_len)",
                           code="invalid_structure", exit_code=1)
        sig_len = struct.unpack("<I", raw_sig_len)[0]
        if sig_len != SIG_LEN:
            raise CliError(f"invalid signature length: {sig_len}",
                           code="invalid_structure", exit_code=1)
        signature = f.read(sig_len)
        if len(signature) != SIG_LEN:
            raise CliError("package is truncated (signature)",
                           code="invalid_structure", exit_code=1)
    actual_blob_bytes = trailer_start - blobs_start
    if actual_blob_bytes != blobs_size:
        raise CliError(
            f"size mismatch: header files total {blobs_size}, "
            f"payload {actual_blob_bytes}", code="size_mismatch", exit_code=1)

    pub, key_label = load_public_key(key, exit_code=1)
    signed_len = trailer_start
    factory = _file_range_factory(p, 0, signed_len)
    if not ed25519.verify_stream(pub, signature, factory):
        raise CliError("package signature verification failed",
                       code="invalid_signature", exit_code=1)

    leaves = []
    manifest_blob = None
    offset = blobs_start
    try:
        with open(p, "rb") as f:
            for entry in files:
                rel = entry["path"]
                size = entry["size"]
                f.seek(offset)
                h_file = hashlib.sha256()
                h_leaf = hashlib.sha256()
                h_leaf.update(rel.encode("utf-8"))
                h_leaf.update(b"\x00")
                read_total = 0
                keep = []
                while read_total < size:
                    chunk = f.read(min(CHUNK, size - read_total))
                    if not chunk:
                        break
                    read_total += len(chunk)
                    h_file.update(chunk)
                    h_leaf.update(chunk)
                    if rel == "manifest.json":
                        keep.append(chunk)
                if read_total != size:
                    raise CliError(f"size mismatch for {rel}: expected {size}, "
                                   f"read {read_total}", code="size_mismatch",
                                   exit_code=1)
                if h_file.hexdigest() != entry["sha256"]:
                    raise CliError(f"SHA-256 mismatch for {rel}",
                                   code="hash_mismatch", exit_code=1)
                if rel == "manifest.json":
                    manifest_blob = b"".join(keep)
                leaves.append(h_leaf.digest())
                offset += size
    except CliError:
        raise
    except OSError as exc:
        raise CliError(f"cannot read package payload: {exc}",
                       code="invalid_structure", exit_code=1)

    root = merkle_root(leaves)
    if root != header["merkle_root"]:
        raise CliError("Merkle root mismatch", code="bad_merkle", exit_code=1)

    installed = header["installed_manifest"]
    expected_blob = canonical_json(installed)
    if manifest_blob != expected_blob:
        raise CliError("manifest.json in package differs from installed_manifest",
                       code="manifest_mismatch", exit_code=1)
    paths = {e["path"] for e in files}
    exe = installed.get("executable")
    if isinstance(exe, str) and exe not in paths:
        raise CliError(f"manifest executable not in package: {exe}",
                       code="invalid_manifest", exit_code=1)
    icon = installed.get("icon")
    if isinstance(icon, str) and icon not in paths:
        raise CliError(f"manifest icon not in package: {icon}",
                       code="invalid_manifest", exit_code=1)

    pkg_sha = sha256_file(p)
    checks = [
        {"name": "structure", "ok": True, "detail": "GPK1 header+blobs+sig"},
        {"name": "header", "ok": True, "detail": f"format=gpk-1 files={len(files)}"},
        {"name": "compatibility", "ok": True,
         "detail": f"api={header['api_version']} arch={header['architecture']}"},
        {"name": "signature", "ok": True, "detail": key_label},
        {"name": f"sha256×{len(files)}", "ok": True, "detail": "all files"},
        {"name": "merkle", "ok": True, "detail": root},
        {"name": "manifest", "ok": True, "detail": "canonical + matches entries"},
    ]
    return {
        "ok": True,
        "file": str(p),
        "size": file_size,
        "sha256": pkg_sha,
        "key": key_label,
        "app_id": header["app_id"],
        "version": header["version"],
        "type": header["type"],
        "api_version": header["api_version"],
        "architecture": header["architecture"],
        "name": installed.get("name"),
        "description": installed.get("description"),
        "graphics": header.get("graphics"),
        "files": len(files),
        "merkle_root": root,
        "data_version": header.get("data_version", 1),
        "checks": checks,
    }


def extract_package(path, dest, *, key=None, expected_arch="x86_64",
                    max_api=None, sdk_root=None, env=None):
    """Verify a `.gpk` and extract its files into `dest` (Sprint 94).

    Runs `verify_package()` first, then re-reads each blob while hashing and
    writing it (aborting on mismatch). Regular files only; the manifest
    executable is written 0755 and every other file 0644 (GPK1 has no modes).
    Returns the extraction summary (not a secret-bearing structure).
    """
    info = verify_package(path, key=key, expected_arch=expected_arch,
                          max_api=max_api, sdk_root=sdk_root, env=env)
    p, _file_size, header_bytes = _read_header_structure(path)
    header = _parse_header(header_bytes)
    files = header["files"]
    installed = header["installed_manifest"]
    exe = installed.get("executable") if isinstance(installed, dict) else None
    dest_path = Path(dest).expanduser()
    try:
        dest_path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CliError(f"cannot create extraction directory {dest_path}: {exc}",
                       code="packaging_error", exit_code=1)
    blobs_start = 8 + len(header_bytes)
    offset = blobs_start
    written = 0
    try:
        with open(p, "rb") as f:
            for entry in files:
                rel = _normalize_rel_path(entry["path"])
                out = dest_path / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                if out.is_symlink():
                    raise CliError(f"unsafe extraction target: {rel}",
                                   code="unsafe_path", exit_code=1)
                f.seek(offset)
                h = hashlib.sha256()
                left = entry["size"]
                with open(out, "wb") as wf:
                    while left > 0:
                        chunk = f.read(min(CHUNK, left))
                        if not chunk:
                            raise CliError(f"size mismatch for {rel}",
                                           code="size_mismatch", exit_code=1)
                        h.update(chunk)
                        wf.write(chunk)
                        left -= len(chunk)
                if h.hexdigest() != entry["sha256"]:
                    raise CliError(f"SHA-256 mismatch while extracting {rel}",
                                   code="hash_mismatch", exit_code=1)
                os.chmod(out, 0o755 if rel == exe else 0o644)
                offset += entry["size"]
                written += 1
    except CliError:
        raise
    except OSError as exc:
        raise CliError(f"package extraction failed: {exc}",
                       code="packaging_error", exit_code=1)
    return {
        "ok": True,
        "file": str(p),
        "dest": str(dest_path),
        "files": written,
        "app_id": info["app_id"],
        "version": info["version"],
        "architecture": info["architecture"],
        "api_version": info["api_version"],
        "installed_manifest": installed,
        "sha256": info["sha256"],
        "merkle_root": info["merkle_root"],
    }


def inspect_package(path):
    p, file_size, header_bytes = _read_header_structure(path)
    header = _parse_header(header_bytes)
    blobs_size = sum(e["size"] for e in header["files"])
    return {
        "ok": True,
        "file": str(p),
        "size": file_size,
        "header_len": len(header_bytes),
        "blobs_size": blobs_size,
        "header": header,
        "files": header["files"],
    }
