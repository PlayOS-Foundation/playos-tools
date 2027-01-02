# SPDX-License-Identifier: MIT
"""Signed delta packages (.gpd, gpd-1) and store delta indexes (Sprint 132).

Implements the Part X §7.1 delta container / copy-insert CDC recipes and the
separate store-signed `deltas.json` index (Part XI §7.2). GPK1 packages and
`catalog-v1` are not modified.
"""

import base64
import hashlib
import json
import os
import re
import shutil
import struct
import tempfile
from pathlib import Path

from . import ed25519
from . import package as pkgmod
from .errors import CliError
from .manifest import is_safe_id, validate_manifest

GPD_MAGIC = b"GPD1"
GPD_SIG_LEN = 64
GPD_HEADER_MAX = 16 * 1024 * 1024
GPD_MAX_FILES = 4096
GPD_MAX_OPS = 1_000_000
GPD_MAX_INSERT_BYTES = 4 * 1024 * 1024 * 1024
GPD_CHUNK_MIN = 16384
GPD_CHUNK_AVG = 65536
GPD_CHUNK_MAX = 262144
GPD_CDC_MASK = (1 << 16) - 1
CHUNK = 1024 * 1024
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

GPD_HEADER_SCHEMA_SHA256 = "9545366b447305dcefc210801a60fbd1cd3f256a810f3073f2f1c52ff31c2265"
STORE_DELTAS_SCHEMA_SHA256 = "1e27966f9587a70e3cdd650b5695cb13f83705890fd51f041c5563996a7df1f2"

MASK64 = (1 << 64) - 1


def _make_gear():
    table = []
    for i in range(256):
        h = hashlib.sha256(b"playos-cdc-gear64" + bytes([i])).digest()
        table.append(int.from_bytes(h[:8], "little"))
    return tuple(table)


GEAR = _make_gear()


def _canonical_json(obj):
    return pkgmod.canonical_json(obj)


def _sha256_file(path):
    return pkgmod.sha256_file(path)


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _u32(data):
    return struct.unpack("<I", data)[0]


def _iter_file_chunks(fp, size):
    """Yield (offset, bytes) CDC chunks from an open binary file (exact size)."""
    if size == 0:
        yield 0, b""
        return
    h = 0
    start = 0
    chunk = bytearray()
    left = size
    while left > 0:
        block = fp.read(min(65536, left))
        if not block:
            raise CliError("unexpected EOF while chunking delta input",
                           code="invalid_structure", exit_code=1)
        left -= len(block)
        for b in block:
            chunk.append(b)
            h = ((h << 1) + GEAR[b]) & MASK64
            n = len(chunk)
            if n >= GPD_CHUNK_MAX or (n >= GPD_CHUNK_MIN and (h & GPD_CDC_MASK) == 0):
                yield start, bytes(chunk)
                start += n
                chunk.clear()
                h = 0
    if chunk:
        yield start, bytes(chunk)


class GpkPackage:
    def __init__(self, path, header, file_size, header_len, info):
        self.path = Path(path)
        self.header = header
        self.file_size = file_size
        self.header_len = header_len
        self.info = info
        self.blobs_start = 8 + header_len
        self.files = {}
        offset = self.blobs_start
        for entry in header["files"]:
            self.files[entry["path"]] = {
                "size": entry["size"],
                "sha256": entry["sha256"],
                "offset": offset,
            }
            offset += entry["size"]

    def iter_chunks(self, rel):
        meta = self.files[rel]
        with open(self.path, "rb") as f:
            f.seek(meta["offset"])
            yield from _iter_file_chunks(f, meta["size"])


def _verify_gpk_with_pub(path, pub, *, env=None, sdk_root=None, expected_arch="x86_64"):
    key_arg = None
    tmp = None
    if pub != pkgmod.BUNDLED_DEV_PUBKEY:
        fd, tmp_name = tempfile.mkstemp(prefix=".playos-delta-pub-", suffix=".pub")
        with os.fdopen(fd, "wb") as f:
            f.write(pub)
        key_arg = tmp_name
        tmp = tmp_name
    try:
        info = pkgmod.verify_package(path, key=key_arg, expected_arch=expected_arch,
                                     sdk_root=sdk_root, env=env)
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    p, file_size, header_bytes = pkgmod._read_header_structure(path)
    header = pkgmod._parse_header(header_bytes)
    return GpkPackage(p, header, file_size, len(header_bytes), info)


def _safe_rel_path(rel):
    try:
        return pkgmod._normalize_rel_path(rel)
    except CliError:
        raise CliError(f"unsafe path in delta: {rel!r}", code="unsafe_path", exit_code=1)


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _validate_delta_files(files, *, label, with_recipe):
    if not isinstance(files, list) or not files:
        raise CliError(f"delta {label}.files must be a non-empty array",
                       code="invalid_header", exit_code=1)
    if len(files) > GPD_MAX_FILES:
        raise CliError("delta file count exceeds limit", code="invalid_header", exit_code=1)
    seen = set()
    paths = []
    total_ops = 0
    for i, entry in enumerate(files):
        if not isinstance(entry, dict):
            raise CliError(f"delta {label}.files[{i}] must be an object",
                           code="invalid_header", exit_code=1)
        required = {"path", "size", "sha256"} | ({"recipe"} if with_recipe else set())
        if set(entry.keys()) != required:
            raise CliError(f"delta {label}.files[{i}] has missing/extra keys",
                           code="invalid_header", exit_code=1)
        rel = _safe_rel_path(entry["path"])
        if rel in seen:
            raise CliError(f"duplicate delta path: {rel}", code="invalid_header", exit_code=1)
        seen.add(rel)
        paths.append(rel)
        if not _is_int(entry["size"]) or entry["size"] < 0:
            raise CliError(f"invalid size for delta path {rel}", code="invalid_header", exit_code=1)
        if not isinstance(entry["sha256"], str) or not HEX64_RE.match(entry["sha256"]):
            raise CliError(f"invalid sha256 for delta path {rel}", code="invalid_header", exit_code=1)
        if with_recipe:
            recipe = entry["recipe"]
            if not isinstance(recipe, list) or not recipe:
                raise CliError(f"delta recipe for {rel} must be non-empty",
                               code="invalid_header", exit_code=1)
            total = 0
            for j, op in enumerate(recipe):
                total_ops += 1
                if total_ops > GPD_MAX_OPS:
                    raise CliError("delta op count exceeds limit", code="invalid_header", exit_code=1)
                if not isinstance(op, dict) or not isinstance(op.get("op"), str):
                    raise CliError(f"delta recipe op {j} for {rel} invalid",
                                   code="invalid_header", exit_code=1)
                if op["op"] == "copy":
                    if set(op.keys()) != {"op", "source", "offset", "length"}:
                        raise CliError(f"delta copy op {j} has missing/extra keys",
                                       code="invalid_header", exit_code=1)
                    _safe_rel_path(op["source"])
                    if (not _is_int(op["offset"]) or op["offset"] < 0
                            or not _is_int(op["length"]) or op["length"] < 0):
                        raise CliError(f"delta copy op {j} has invalid range",
                                       code="invalid_header", exit_code=1)
                    total += op["length"]
                elif op["op"] == "insert":
                    if set(op.keys()) != {"op", "size", "sha256"}:
                        raise CliError(f"delta insert op {j} has missing/extra keys",
                                       code="invalid_header", exit_code=1)
                    if (not _is_int(op["size"]) or op["size"] < 0
                            or not isinstance(op["sha256"], str)
                            or not HEX64_RE.match(op["sha256"])):
                        raise CliError(f"delta insert op {j} invalid",
                                       code="invalid_header", exit_code=1)
                    total += op["size"]
                else:
                    raise CliError(f"unknown delta op: {op.get('op')!r}",
                                   code="invalid_header", exit_code=1)
            if total != entry["size"]:
                raise CliError(f"delta recipe for {rel} totals {total}, expected {entry['size']}",
                               code="size_mismatch", exit_code=1)
    if paths != sorted(paths, key=lambda s: s.encode("utf-8")):
        raise CliError(f"delta {label}.files are not sorted by path",
                       code="invalid_header", exit_code=1)
    if "manifest.json" not in seen:
        raise CliError("delta has no manifest.json target entry",
                       code="manifest_mismatch", exit_code=1)
    return {e["path"]: e for e in files}


def _parse_delta_header(header_bytes, *, check_limits=True):
    try:
        header = json.loads(header_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise CliError(f"invalid delta header JSON: {exc}", code="invalid_header", exit_code=1)
    if not isinstance(header, dict):
        raise CliError("delta header must be a JSON object", code="invalid_header", exit_code=1)
    allowed_top = {"format", "sig_alg", "app_id", "api_version", "architecture",
                   "base", "target", "chunking"}
    if set(header.keys()) != allowed_top:
        raise CliError("delta header has missing/extra keys", code="invalid_header", exit_code=1)
    if header["format"] != "gpd-1":
        raise CliError(f"unsupported delta format: {header['format']!r}",
                       code="unsupported_format", exit_code=1)
    if header["sig_alg"] != "ed25519":
        raise CliError(f"unsupported delta sig_alg: {header['sig_alg']!r}",
                       code="invalid_header", exit_code=1)
    if not isinstance(header["app_id"], str) or not is_safe_id(header["app_id"]):
        raise CliError("invalid app_id in delta header", code="invalid_header", exit_code=1)
    if not _is_int(header["api_version"]) or header["api_version"] < 1:
        raise CliError("invalid api_version in delta header", code="invalid_header", exit_code=1)
    if not isinstance(header["architecture"], str) or not header["architecture"]:
        raise CliError("invalid architecture in delta header", code="invalid_header", exit_code=1)
    base = header["base"]
    target = header["target"]
    if not isinstance(base, dict) or set(base.keys()) != {
            "version", "package_sha256", "merkle_root", "files"}:
        raise CliError("delta base object invalid", code="invalid_header", exit_code=1)
    if not isinstance(target, dict) or set(target.keys()) - {"graphics"} != {
            "version", "package_sha256", "payload_size", "merkle_root",
            "installed_manifest", "files"}:
        raise CliError("delta target object invalid", code="invalid_header", exit_code=1)
    for obj, label in ((base, "base"), (target, "target")):
        if not isinstance(obj["version"], str) or not obj["version"]:
            raise CliError(f"delta {label}.version invalid", code="invalid_header", exit_code=1)
        for k in ("package_sha256", "merkle_root"):
            if not isinstance(obj[k], str) or not HEX64_RE.match(obj[k]):
                raise CliError(f"delta {label}.{k} invalid", code="invalid_header", exit_code=1)
    if not _is_int(target["payload_size"]) or target["payload_size"] < 1:
        raise CliError("delta target.payload_size invalid", code="invalid_header", exit_code=1)
    if "graphics" in target and not isinstance(target["graphics"], str):
        raise CliError("delta target.graphics invalid", code="invalid_header", exit_code=1)
    installed = target["installed_manifest"]
    if not isinstance(installed, dict):
        raise CliError("delta installed_manifest invalid", code="invalid_manifest", exit_code=1)
    if installed.get("id") != header["app_id"]:
        raise CliError("delta installed_manifest id != app_id", code="manifest_mismatch", exit_code=1)
    base_files = _validate_delta_files(base["files"], label="base", with_recipe=False)
    target_files = _validate_delta_files(target["files"], label="target", with_recipe=True)
    if sum(e["size"] for e in target["files"]) != target["payload_size"]:
        raise CliError("delta target.payload_size mismatch", code="size_mismatch", exit_code=1)
    for entry in target["files"]:
        for op in entry["recipe"]:
            if op["op"] == "copy":
                src = base_files.get(op["source"])
                if src is None or op["offset"] + op["length"] > src["size"]:
                    raise CliError(
                        f"delta copy source/range invalid for {entry['path']}",
                        code="base_mismatch", exit_code=1)
    chunk = header["chunking"]
    if not isinstance(chunk, dict) or set(chunk.keys()) != {"algorithm", "min", "avg", "max"}:
        raise CliError("delta chunking object invalid", code="invalid_header", exit_code=1)
    if chunk["algorithm"] != "cdc-gear64" or not all(
            _is_int(chunk[k]) and chunk[k] >= 1024 for k in ("min", "avg", "max")):
        raise CliError("delta chunking parameters invalid", code="invalid_header", exit_code=1)
    insert_total = 0
    for entry in target["files"]:
        for op in entry["recipe"]:
            if op["op"] == "insert":
                insert_total += op["size"]
    if insert_total > GPD_MAX_INSERT_BYTES:
        raise CliError("delta insert payload exceeds limit", code="size_mismatch", exit_code=1)
    return header, base_files, target_files, insert_total


def _read_delta_structure(path):
    p = Path(path).expanduser()
    try:
        file_size = p.stat().st_size
    except OSError as exc:
        raise CliError(f"cannot read delta {p}: {exc}", code="file_not_found", exit_code=1)
    try:
        with open(p, "rb") as f:
            magic = f.read(4)
            if magic != GPD_MAGIC:
                raise CliError("unsupported delta format (bad magic)",
                               code="unsupported_format", exit_code=1)
            raw_len = f.read(4)
            if len(raw_len) != 4:
                raise CliError("truncated delta header length", code="invalid_structure", exit_code=1)
            header_len = _u32(raw_len)
            if header_len == 0 or header_len > GPD_HEADER_MAX or 8 + header_len > file_size:
                raise CliError("invalid delta header length", code="invalid_structure", exit_code=1)
            header_bytes = f.read(header_len)
            if len(header_bytes) != header_len:
                raise CliError("truncated delta header", code="invalid_structure", exit_code=1)
    except CliError:
        raise
    except OSError as exc:
        raise CliError(f"cannot read delta {p}: {exc}", code="file_not_found", exit_code=1)
    trailer_start = file_size - (4 + GPD_SIG_LEN)
    blobs_start = 8 + header_len
    if trailer_start < blobs_start:
        raise CliError("delta truncated", code="invalid_structure", exit_code=1)
    with open(p, "rb") as f:
        f.seek(trailer_start)
        raw_siglen = f.read(4)
        if len(raw_siglen) != 4 or _u32(raw_siglen) != GPD_SIG_LEN:
            raise CliError("invalid delta signature length", code="invalid_structure", exit_code=1)
        signature = f.read(GPD_SIG_LEN)
        if len(signature) != GPD_SIG_LEN:
            raise CliError("truncated delta signature", code="invalid_structure", exit_code=1)
        if f.read(1):
            raise CliError("trailing bytes after delta signature", code="invalid_structure", exit_code=1)
    return p, file_size, header_bytes, blobs_start, trailer_start, signature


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


def _verify_delta_signature(path, blobs_start, trailer_start, signature, pub):
    signed_len = trailer_start
    factory = _file_range_factory(path, 0, signed_len)
    if not ed25519.verify_stream(pub, signature, factory):
        raise CliError("delta signature verification failed",
                       code="invalid_signature", exit_code=1)


def generate_delta(from_gpk, to_gpk, out_path, *, key=None, env=None, sdk_root=None):
    env = os.environ if env is None else env
    signing = pkgmod.load_signing_key(key, env)
    pub = signing["public"]
    base = _verify_gpk_with_pub(from_gpk, pub, env=env, sdk_root=sdk_root)
    target = _verify_gpk_with_pub(to_gpk, pub, env=env, sdk_root=sdk_root)
    if base.header["app_id"] != target.header["app_id"]:
        raise CliError("delta packages have different app_id",
                       code="invalid_header", exit_code=2)
    if base.header["architecture"] != target.header["architecture"]:
        raise CliError("delta packages have different architecture",
                       code="arch_mismatch", exit_code=2)
    if base.header["version"] == target.header["version"]:
        raise CliError("delta base and target versions are identical",
                       code="invalid_header", exit_code=2)

    # Base chunk index: hash -> (source path, offset, length).
    base_index = {}
    for entry in base.header["files"]:
        rel = entry["path"]
        if entry["size"] == 0:
            continue
        for off, data in base.iter_chunks(rel):
            h = _sha256_bytes(data)
            if h not in base_index:
                base_index[h] = (rel, off, len(data))

    base_meta = {
        "version": base.header["version"],
        "package_sha256": _sha256_file(base.path),
        "merkle_root": base.header["merkle_root"],
        "files": [{"path": e["path"], "size": e["size"], "sha256": e["sha256"]}
                  for e in base.header["files"]],
    }

    out = Path(out_path).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, ins_tmp_name = tempfile.mkstemp(dir=str(out.parent), prefix=".playos-gpd-blobs-", suffix=".tmp")
    os.close(fd)
    ins_tmp = Path(ins_tmp_name)
    target_files = []
    insert_total = 0
    total_ops = 0
    try:
        with open(ins_tmp, "wb") as ins_f:
            for entry in target.header["files"]:
                rel = entry["path"]
                size = entry["size"]
                recipe = []
                b_entry = next((e for e in base.header["files"] if e["path"] == rel), None)
                if (b_entry is not None and b_entry["size"] == size
                        and b_entry["sha256"] == entry["sha256"]):
                    recipe.append({"op": "copy", "source": rel, "offset": 0, "length": size})
                elif size == 0:
                    recipe.append({"op": "insert", "size": 0, "sha256": _sha256_bytes(b"")})
                else:
                    for off, data in target.iter_chunks(rel):
                        h = _sha256_bytes(data)
                        match = base_index.get(h)
                        if match is not None:
                            recipe.append({"op": "copy", "source": match[0],
                                           "offset": match[1], "length": match[2]})
                        else:
                            recipe.append({"op": "insert", "size": len(data), "sha256": h})
                            ins_f.write(data)
                            insert_total += len(data)
                        total_ops += 1
                        if total_ops > GPD_MAX_OPS:
                            raise CliError("delta op count exceeds limit",
                                           code="invalid_header", exit_code=1)
                if not recipe:
                    raise CliError(f"empty delta recipe for {rel}", code="invalid_header", exit_code=1)
                target_files.append({"path": rel, "size": size,
                                     "sha256": entry["sha256"], "recipe": recipe})
            ins_f.flush()
            os.fsync(ins_f.fileno())
        if insert_total > GPD_MAX_INSERT_BYTES:
            raise CliError("delta insert payload exceeds limit", code="size_mismatch", exit_code=1)
        target_meta = {
            "version": target.header["version"],
            "package_sha256": _sha256_file(target.path),
            "payload_size": sum(e["size"] for e in target.header["files"]),
            "merkle_root": target.header["merkle_root"],
            "installed_manifest": target.header["installed_manifest"],
            "files": target_files,
        }
        if isinstance(target.header.get("graphics"), str):
            target_meta["graphics"] = target.header["graphics"]
        header = {
            "format": "gpd-1",
            "sig_alg": "ed25519",
            "app_id": target.header["app_id"],
            "api_version": target.header["api_version"],
            "architecture": target.header["architecture"],
            "base": base_meta,
            "target": target_meta,
            "chunking": {"algorithm": "cdc-gear64", "min": GPD_CHUNK_MIN,
                         "avg": GPD_CHUNK_AVG, "max": GPD_CHUNK_MAX},
        }
        header_bytes = _canonical_json(header)
        if len(header_bytes) > GPD_HEADER_MAX:
            raise CliError("delta header exceeds size limit", code="invalid_header", exit_code=3)
        signed_len = 4 + 4 + len(header_bytes) + insert_total
        fd2, tmp_name = tempfile.mkstemp(dir=str(out.parent), prefix=".playos-gpd-", suffix=".tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd2, "wb") as f:
                f.write(GPD_MAGIC)
                f.write(struct.pack("<I", len(header_bytes)))
                f.write(header_bytes)
                with open(ins_tmp, "rb") as ins_r:
                    while True:
                        chunk = ins_r.read(CHUNK)
                        if not chunk:
                            break
                        f.write(chunk)
                f.flush()
                os.fsync(f.fileno())
            if tmp_path.stat().st_size != signed_len:
                raise CliError("internal delta size mismatch", code="invalid_header", exit_code=3)
            sig = ed25519.sign_stream(signing["seed"],
                                      _file_range_factory(tmp_path, 0, signed_len))
            with open(tmp_path, "ab") as f:
                f.write(struct.pack("<I", GPD_SIG_LEN))
                f.write(sig)
                f.flush()
                os.fsync(f.fileno())
            os.replace(str(tmp_path), str(out))
            os.chmod(str(out), 0o644)
            tmp_path = None
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
        size = out.stat().st_size
        sha = _sha256_file(out)
        full_size = target.file_size
        savings = max(0.0, 100.0 * (1.0 - size / full_size)) if full_size else 0.0
        return {
            "ok": True,
            "from": str(base.path),
            "to": str(target.path),
            "output": str(out),
            "size": size,
            "sha256": sha,
            "from_version": base.header["version"],
            "to_version": target.header["version"],
            "from_sha256": base_meta["package_sha256"],
            "to_sha256": target_meta["package_sha256"],
            "files": len(target_files),
            "ops": total_ops,
            "inserts": insert_total,
            "savings_percent": round(savings, 2),
            "signing_key": signing["path"],
            "signing_key_source": signing["source"],
            "public_key_b64": signing["public_b64"],
            "public_key_fingerprint": signing["fingerprint"],
        }
    except CliError:
        raise
    except OSError as exc:
        raise CliError(f"delta generation I/O error: {exc}",
                       code="invalid_structure", exit_code=3)
    finally:
        try:
            ins_tmp.unlink()
        except OSError:
            pass


def _validate_base_dir(base_dir, base_files):
    base_path = Path(base_dir)
    if not base_path.is_dir():
        raise CliError(f"base directory not found: {base_path}",
                       code="base_mismatch", exit_code=1)
    seen = set()
    for root, dirs, files in os.walk(base_path):
        for d in dirs:
            p = Path(root) / d
            if p.is_symlink():
                raise CliError(f"symlink in base directory: {p}",
                               code="base_mismatch", exit_code=1)
        for fn in files:
            p = Path(root) / fn
            rel = p.relative_to(base_path).as_posix()
            if p.is_symlink() or not p.is_file():
                raise CliError(f"non-regular base file: {rel}",
                               code="base_mismatch", exit_code=1)
            if rel not in base_files:
                raise CliError(f"extra base file not in delta: {rel}",
                               code="base_mismatch", exit_code=1)
            seen.add(rel)
            entry = base_files[rel]
            st = p.stat()
            if st.st_size != entry["size"]:
                raise CliError(f"base file size mismatch: {rel}",
                               code="base_mismatch", exit_code=1)
            if _sha256_file(p) != entry["sha256"]:
                raise CliError(f"base file hash mismatch: {rel}",
                               code="base_mismatch", exit_code=1)
    if seen != set(base_files.keys()):
        missing = sorted(set(base_files.keys()) - seen)[:3]
        raise CliError(f"base directory missing files: {missing}",
                       code="base_mismatch", exit_code=1)


def _apply_delta_files(delta_path, delta_file_size, header, base_dir, dest_dir,
                       blobs_start, insert_total, pub, expected_arch, max_api,
                       target_files, base_files, env=None, sdk_root=None):
    if header["architecture"] != expected_arch:
        raise CliError(f"delta architecture {header['architecture']!r} != {expected_arch!r}",
                       code="arch_mismatch", exit_code=1)
    if max_api is None:
        root = Path(sdk_root) if sdk_root else pkgmod.resolve_sdk_root(env)[0]
        max_api = pkgmod.api_version_from_header(root)[0] or 1
    if header["api_version"] > max_api:
        raise CliError(f"delta requires api_version {header['api_version']} > supported {max_api}",
                       code="api_too_new", exit_code=1)
    errors = validate_manifest(header["target"]["installed_manifest"],
                               max_api_version=max_api)
    if errors:
        raise CliError("delta installed_manifest is invalid", code="invalid_manifest",
                       exit_code=1, extra={"errors": errors})
    _validate_base_dir(base_dir, base_files)
    dest = Path(dest_dir).expanduser()
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    base_path = Path(base_dir)
    exe = header["target"]["installed_manifest"].get("executable")
    insert_blobs_required = insert_total
    insert_pos = blobs_start
    files_done = 0
    try:
        with open(delta_path, "rb") as df:
            for entry in header["target"]["files"]:
                rel = _safe_rel_path(entry["path"])
                out = dest / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                if out.is_symlink():
                    raise CliError(f"unsafe delta output path: {rel}",
                                   code="unsafe_path", exit_code=1)
                h = hashlib.sha256()
                written = 0
                with open(out, "wb") as wf:
                    for op in entry["recipe"]:
                        if op["op"] == "copy":
                            src = base_path / _safe_rel_path(op["source"])
                            with open(src, "rb") as sf:
                                sf.seek(op["offset"])
                                left = op["length"]
                                while left > 0:
                                    chunk = sf.read(min(CHUNK, left))
                                    if not chunk:
                                        raise CliError(f"base copy EOF for {rel}",
                                                       code="base_mismatch", exit_code=1)
                                    wf.write(chunk)
                                    h.update(chunk)
                                    written += len(chunk)
                                    left -= len(chunk)
                        else:
                            left = op["size"]
                            op_hash = hashlib.sha256()
                            df.seek(insert_pos)
                            while left > 0:
                                chunk = df.read(min(CHUNK, left))
                                if not chunk:
                                    raise CliError(f"truncated delta insert for {rel}",
                                                   code="invalid_structure", exit_code=1)
                                wf.write(chunk)
                                h.update(chunk)
                                op_hash.update(chunk)
                                written += len(chunk)
                                left -= len(chunk)
                                insert_pos += len(chunk)
                            if op_hash.hexdigest() != op["sha256"]:
                                raise CliError(f"delta insert hash mismatch for {rel}",
                                               code="hash_mismatch", exit_code=1)
                if written != entry["size"]:
                    raise CliError(f"delta target size mismatch for {rel}",
                                   code="size_mismatch", exit_code=1)
                if h.hexdigest() != entry["sha256"]:
                    raise CliError(f"delta target hash mismatch for {rel}",
                                   code="hash_mismatch", exit_code=1)
                os.chmod(out, 0o755 if rel == exe else 0o644)
                files_done += 1
        if insert_pos - blobs_start != insert_blobs_required:
            raise CliError("delta insert stream has trailing/missing bytes",
                           code="size_mismatch", exit_code=1)
        # Target Merkle root and canonical manifest.
        leaves = []
        manifest_blob = None
        for entry in header["target"]["files"]:
            rel = entry["path"]
            data = (dest / rel).read_bytes()
            leaf = hashlib.sha256(rel.encode("utf-8") + b"\x00" + data).digest()
            leaves.append(leaf)
            if rel == "manifest.json":
                manifest_blob = data
        root = pkgmod.merkle_root(leaves)
        if root != header["target"]["merkle_root"]:
            raise CliError("delta target Merkle root mismatch", code="bad_merkle", exit_code=1)
        expected_manifest = _canonical_json(header["target"]["installed_manifest"])
        if manifest_blob != expected_manifest:
            raise CliError("delta manifest.json differs from installed_manifest",
                           code="manifest_mismatch", exit_code=1)
        return files_done
    except CliError:
        shutil.rmtree(dest, ignore_errors=True)
        raise


def verify_delta(path, *, key=None, base_dir=None, target_dir=None,
                 expected_arch="x86_64", max_api=None, env=None, sdk_root=None):
    env = os.environ if env is None else env
    p, file_size, header_bytes, blobs_start, trailer_start, signature = \
        _read_delta_structure(path)
    header, base_files, target_files, insert_total = _parse_delta_header(header_bytes)
    pub, key_label = pkgmod.load_public_key(key, exit_code=1)
    _verify_delta_signature(p, blobs_start, trailer_start, signature, pub)
    if trailer_start - blobs_start != insert_total:
        raise CliError("delta payload size does not match recipes",
                       code="size_mismatch", exit_code=1)
    if header["architecture"] != expected_arch:
        raise CliError(f"delta architecture {header['architecture']!r} != {expected_arch!r}",
                       code="arch_mismatch", exit_code=1)
    check_sdk_root = Path(sdk_root) if sdk_root else pkgmod.resolve_sdk_root(env)[0]
    check_max_api = max_api if max_api is not None else (
        pkgmod.api_version_from_header(check_sdk_root)[0] or 1)
    if header["api_version"] > check_max_api:
        raise CliError(f"delta requires api_version {header['api_version']} > supported {check_max_api}",
                       code="api_too_new", exit_code=1)
    errors = validate_manifest(header["target"]["installed_manifest"],
                               max_api_version=check_max_api)
    if errors:
        raise CliError("delta installed_manifest is invalid", code="invalid_manifest",
                       exit_code=1, extra={"errors": errors})
    # Verify insert blob hashes without a base directory.
    insert_pos = blobs_start
    with open(p, "rb") as df:
        df.seek(blobs_start)
        for entry in header["target"]["files"]:
            for op in entry["recipe"]:
                if op["op"] != "insert":
                    continue
                left = op["size"]
                op_h = hashlib.sha256()
                while left > 0:
                    chunk = df.read(min(CHUNK, left))
                    if not chunk:
                        raise CliError("truncated delta insert blob",
                                       code="invalid_structure", exit_code=1)
                    op_h.update(chunk)
                    left -= len(chunk)
                    insert_pos += len(chunk)
                if op_h.hexdigest() != op["sha256"]:
                    raise CliError("delta insert blob hash mismatch",
                                   code="hash_mismatch", exit_code=1)
    checks = [
        {"name": "structure", "ok": True, "detail": "GPD1 header+blobs+sig"},
        {"name": "header", "ok": True, "detail": f"format=gpd-1 ops={len(target_files)}"},
        {"name": "signature", "ok": True, "detail": key_label},
        {"name": "inserts", "ok": True, "detail": f"{insert_total} bytes verified"},
    ]
    applied = False
    target_files_checked = 0
    if base_dir is not None:
        tmp_target = None
        if target_dir is None:
            tmp_target = tempfile.mkdtemp(prefix=".playos-gpd-target-")
            dest = Path(tmp_target)
        else:
            dest = Path(target_dir).expanduser()
        try:
            target_files_checked = _apply_delta_files(
                p, file_size, header, base_dir, dest, blobs_start, insert_total,
                pub, expected_arch, max_api, target_files, base_files,
                env=env, sdk_root=sdk_root)
            applied = True
            checks.append({"name": "base", "ok": True, "detail": f"{len(base_files)} files verified"})
            checks.append({"name": "target", "ok": True,
                           "detail": f"{target_files_checked} files + merkle + manifest verified"})
        finally:
            if tmp_target is not None:
                shutil.rmtree(tmp_target, ignore_errors=True)
    return {
        "ok": True,
        "file": str(p),
        "size": file_size,
        "sha256": _sha256_file(p),
        "key": key_label,
        "app_id": header["app_id"],
        "from_version": header["base"]["version"],
        "to_version": header["target"]["version"],
        "from_sha256": header["base"]["package_sha256"],
        "to_sha256": header["target"]["package_sha256"],
        "api_version": header["api_version"],
        "architecture": header["architecture"],
        "files": len(target_files),
        "inserts": insert_total,
        "base_verified": applied,
        "checks": checks,
    }


def apply_delta(path, base_dir, dest_dir, *, key=None, expected_arch="x86_64",
                max_api=None, env=None, sdk_root=None):
    return verify_delta(path, key=key, base_dir=base_dir, target_dir=dest_dir,
                        expected_arch=expected_arch, max_api=max_api, env=env,
                        sdk_root=sdk_root)


# ── store-signed deltas.json index (deltas-v1) ──────────────────────────────

DELTAS_KEYS = {"deltas_version", "store_id", "generated_at", "items", "signature"}
DELTA_ITEM_KEYS = {"app_id", "from_version", "from_sha256", "to_version",
                   "to_sha256", "format", "size", "sha256", "url"}


def _validate_url(url):
    return isinstance(url, str) and bool(re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://\S+$", url))


def validate_deltas_index(doc):
    errors = []

    def err(code, field, message):
        errors.append({"code": code, "field": field, "message": message})

    if not isinstance(doc, dict):
        err("invalid_deltas_index", None, "deltas index must be a JSON object")
        return errors
    extra = set(doc.keys()) - DELTAS_KEYS
    if extra:
        err("invalid_deltas_index", None, f"unexpected keys: {sorted(extra)}")
    for key in ("deltas_version", "store_id", "generated_at", "items", "signature"):
        if key not in doc:
            err("invalid_deltas_index", key, f"missing required field: {key}")
    if "deltas_version" in doc and (not isinstance(doc["deltas_version"], int)
                                    or isinstance(doc["deltas_version"], bool)
                                    or doc["deltas_version"] != 1):
        err("invalid_deltas_index", "deltas_version", "deltas_version must be 1")
    if "store_id" in doc and (not isinstance(doc["store_id"], str) or not doc["store_id"]):
        err("invalid_deltas_index", "store_id", "store_id required")
    if "generated_at" in doc and (not isinstance(doc["generated_at"], str)
                                  or not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$",
                                                  doc["generated_at"])):
        err("invalid_deltas_index", "generated_at", "generated_at invalid")
    if "signature" in doc and not isinstance(doc["signature"], str):
        err("invalid_deltas_index", "signature", "signature must be a string")
    items = doc.get("items")
    if "items" in doc and not isinstance(items, list):
        err("invalid_deltas_index", "items", "items must be an array")
        items = []
    for i, item in enumerate(items or []):
        field = f"items[{i}]"
        if not isinstance(item, dict):
            err("invalid_deltas_index", field, "item must be an object")
            continue
        extra = set(item.keys()) - DELTA_ITEM_KEYS
        if extra:
            err("invalid_deltas_index", field, f"unexpected keys: {sorted(extra)}")
        for k in DELTA_ITEM_KEYS:
            if k not in item:
                err("invalid_deltas_index", f"{field}.{k}", f"{k} required")
        if item.get("format") != "gpd-1":
            err("invalid_deltas_index", f"{field}.format", "format must be gpd-1")
        for k in ("from_sha256", "to_sha256", "sha256"):
            v = item.get(k)
            if not isinstance(v, str) or not HEX64_RE.match(v):
                err("invalid_deltas_index", f"{field}.{k}", f"{k} must be 64 hex")
        if not isinstance(item.get("size"), int) or isinstance(item.get("size"), bool) \
                or item.get("size", 0) < 1:
            err("invalid_deltas_index", f"{field}.size", "size must be >= 1")
        if not _validate_url(item.get("url")):
            err("invalid_deltas_index", f"{field}.url", "url must be an absolute URI")
        for k in ("app_id", "from_version", "to_version"):
            if not isinstance(item.get(k), str) or not item.get(k):
                err("invalid_deltas_index", f"{field}.{k}", f"{k} required")
    return errors


def deltas_signing_bytes(doc):
    body = {k: v for k, v in doc.items() if k != "signature"}
    return _canonical_json(body)


def sign_deltas_index(doc, seed):
    errors = validate_deltas_index({**doc, "signature": doc.get("signature", "")})
    if errors:
        raise CliError("deltas index validation failed", code="invalid_deltas_index",
                       exit_code=1, extra={"errors": errors})
    body = {k: v for k, v in doc.items() if k != "signature"}
    sig = ed25519.sign(seed, _canonical_json(body))
    out = dict(body)
    out["signature"] = base64.b64encode(sig).decode("ascii")
    return out


def verify_deltas_index(doc, public_key):
    errors = validate_deltas_index(doc)
    if errors:
        raise CliError("deltas index validation failed", code="invalid_deltas_index",
                       exit_code=1, extra={"errors": errors})
    sig_b64 = doc.get("signature")
    if not isinstance(sig_b64, str) or not sig_b64:
        raise CliError("deltas index is unsigned", code="invalid_deltas_signature",
                       exit_code=1)
    try:
        sig = base64.b64decode(sig_b64, validate=True)
    except Exception:
        raise CliError("deltas index signature is not valid base64",
                       code="invalid_deltas_signature", exit_code=1)
    if len(sig) != 64:
        raise CliError("deltas index signature must be 64 bytes",
                       code="invalid_deltas_signature", exit_code=1)
    body = {k: v for k, v in doc.items() if k != "signature"}
    if not ed25519.verify(public_key, sig, _canonical_json(body)):
        raise CliError("deltas index signature verification failed",
                       code="invalid_deltas_signature", exit_code=1)
    return doc
