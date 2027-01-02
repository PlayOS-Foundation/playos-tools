# SPDX-License-Identifier: MIT
"""Static PlayOS store v1 tooling (Sprint 93)."""

import base64
import datetime
import functools
import hashlib
import http.client
import http.server
import json
import os
import re
import secrets
import shutil
import ssl
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

from . import delta, ed25519
from .errors import CliError
from .manifest import is_safe_id
from .package import (CATALOG_SCHEMA_SHA256, canonical_json, decode_public_key,
                      decode_secret_key, inspect_package, pubkey_b64,
                      pubkey_fingerprint, sha256_file, verify_package)

STORE_KEY_SEC = "store.key.sec"
STORE_KEY_PUB = "store.key.pub"
CATALOG_FILE = "catalog.json"
DELTAS_FILE = "deltas.json"
DELTAS_DIR = "deltas"
DEFAULT_BASE_URL = "http://127.0.0.1:8080/"

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
URL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://\S+$")
FILENAME_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

CATALOG_KEYS = {"catalog_version", "store_id", "generated_at", "items", "signature"}
ITEM_REQUIRED = {"app_id", "type", "version", "size", "sha256", "url", "min_api"}
ITEM_ALLOWED = ITEM_REQUIRED | {"name", "description", "icon_url"}


def _now_ts(generated_at=None, env=None):
    if generated_at:
        if not TS_RE.match(generated_at):
            raise CliError(
                f"invalid timestamp {generated_at!r} (expected YYYY-MM-DDTHH:MM:SSZ)",
                code="invalid_timestamp", exit_code=2)
        return generated_at
    env = os.environ if env is None else env
    epoch = env.get("SOURCE_DATE_EPOCH")
    if epoch:
        try:
            dt = datetime.datetime.fromtimestamp(int(epoch), tz=datetime.timezone.utc)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except (ValueError, OverflowError, OSError):
            raise CliError(f"invalid SOURCE_DATE_EPOCH: {epoch!r}",
                           code="invalid_timestamp", exit_code=2)
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _atomic_write(path, data, mode=0o644):
    path = Path(path)
    tmp = None
    try:
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent),
                                        prefix=".playos-store-", suffix=".tmp")
        tmp = Path(tmp_name)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(str(tmp), mode)
        os.replace(str(tmp), str(path))
        tmp = None
    except OSError as exc:
        raise CliError(f"cannot write {path}: {exc}", code="store_io_error",
                       exit_code=1)
    finally:
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass


def _write_store_key_pair(store_dir, *, force=False):
    store_dir = Path(store_dir)
    sec_path = store_dir / STORE_KEY_SEC
    pub_path = store_dir / STORE_KEY_PUB
    if sec_path.exists() and not force:
        raise CliError(
            f"store key already exists: {sec_path}", code="key_exists",
            exit_code=1, hint="pass --force to replace the store key")
    try:
        store_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CliError(f"cannot create store directory {store_dir}: {exc}",
                       code="store_io_error", exit_code=1)
    seed = secrets.token_bytes(32)
    pub = ed25519.public_key(seed)
    if force:
        for p in (sec_path, pub_path):
            try:
                p.unlink()
            except FileNotFoundError:
                pass
    try:
        fd = os.open(str(sec_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(seed.hex() + "\n")
        pub_path.write_bytes(pub)
        os.chmod(str(pub_path), 0o644)
    except FileExistsError:
        raise CliError(f"store key already exists: {sec_path}", code="key_exists",
                       exit_code=1)
    except OSError as exc:
        raise CliError(f"cannot write store key files: {exc}", code="store_io_error",
                       exit_code=1)
    return seed, pub


def _load_store_secret(store_dir, explicit=None, *, exit_code=1):
    if explicit:
        path = Path(explicit).expanduser()
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise CliError(f"cannot read store key {path}: {exc}",
                           code="key_unreadable", exit_code=exit_code)
        return decode_secret_key(raw, source=str(path), exit_code=exit_code)
    path = Path(store_dir) / STORE_KEY_SEC
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise CliError(f"store key missing: {path}", code="key_missing",
                       exit_code=exit_code,
                       hint=f"run: playos store keygen {store_dir}")
    return decode_secret_key(raw, source=str(path), exit_code=exit_code)


def _load_store_public(store_dir, explicit=None, *, exit_code=1):
    if explicit:
        path = Path(explicit).expanduser()
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise CliError(f"cannot read public key {path}: {exc}",
                           code="key_unreadable", exit_code=exit_code)
        pub = decode_public_key(raw, source=str(path), exit_code=exit_code)
        return pub, f"custom key ({path.name})"
    pub_path = Path(store_dir) / STORE_KEY_PUB
    if pub_path.is_file():
        return decode_public_key(pub_path.read_bytes(), source=str(pub_path),
                                 exit_code=exit_code), "store key"
    try:
        seed = _load_store_secret(store_dir, exit_code=exit_code)
        return ed25519.public_key(seed), "store key"
    except CliError:
        raise CliError(f"store public key missing: {pub_path}", code="key_missing",
                       exit_code=exit_code,
                       hint=f"run: playos store keygen {store_dir}")


# ── catalog ───────────────────────────────────────────────────────────────────

def validate_catalog(catalog):
    errors = []

    def err(code, field, message):
        errors.append({"code": code, "field": field, "message": message})

    if not isinstance(catalog, dict):
        err("invalid_catalog", None, "catalog must be a JSON object")
        return errors
    extra = set(catalog.keys()) - CATALOG_KEYS
    if extra:
        err("invalid_catalog", None, f"unexpected catalog keys: {sorted(extra)}")
    for key in ("catalog_version", "store_id", "generated_at", "items", "signature"):
        if key not in catalog:
            err("invalid_catalog", key, f"missing required field: {key}")
    if "catalog_version" in catalog and (
            not isinstance(catalog["catalog_version"], int)
            or isinstance(catalog["catalog_version"], bool)
            or catalog["catalog_version"] != 1):
        err("invalid_catalog", "catalog_version", "catalog_version must be 1")
    if "store_id" in catalog and (not isinstance(catalog["store_id"], str)
                                  or not catalog["store_id"]):
        err("invalid_catalog", "store_id", "store_id must be a non-empty string")
    if "generated_at" in catalog and (
            not isinstance(catalog["generated_at"], str)
            or not TS_RE.match(catalog["generated_at"])):
        err("invalid_catalog", "generated_at",
            "generated_at must be YYYY-MM-DDTHH:MM:SSZ")
    if "signature" in catalog and not isinstance(catalog["signature"], str):
        err("invalid_catalog", "signature", "signature must be a string")
    items = catalog.get("items")
    if "items" in catalog:
        if not isinstance(items, list):
            err("invalid_catalog", "items", "items must be an array")
        else:
            for i, item in enumerate(items):
                field = f"items[{i}]"
                if not isinstance(item, dict):
                    err("invalid_catalog", field, "each item must be an object")
                    continue
                extra_item = set(item.keys()) - ITEM_ALLOWED
                if extra_item:
                    err("invalid_catalog", field,
                        f"unexpected item keys: {sorted(extra_item)}")
                missing = ITEM_REQUIRED - set(item.keys())
                if missing:
                    err("invalid_catalog", field,
                        f"item missing keys: {sorted(missing)}")
                if not isinstance(item.get("app_id"), str) or not item.get("app_id"):
                    err("invalid_catalog", field + ".app_id", "app_id required")
                if item.get("type") not in ("game", "theme"):
                    err("invalid_catalog", field + ".type", "type must be game/theme")
                if not isinstance(item.get("version"), str) or not item.get("version"):
                    err("invalid_catalog", field + ".version", "version required")
                size = item.get("size")
                if (not isinstance(size, int) or isinstance(size, bool) or size < 1):
                    err("invalid_catalog", field + ".size", "size must be >= 1")
                sha = item.get("sha256")
                if not isinstance(sha, str) or not HEX64_RE.match(sha):
                    err("invalid_catalog", field + ".sha256", "sha256 must be 64 hex")
                url = item.get("url")
                if not isinstance(url, str) or not URL_RE.match(url):
                    err("invalid_catalog", field + ".url", "url must be an absolute URI")
                min_api = item.get("min_api")
                if (not isinstance(min_api, int) or isinstance(min_api, bool)
                        or min_api < 1):
                    err("invalid_catalog", field + ".min_api", "min_api must be >= 1")
                for opt in ("name", "description", "icon_url"):
                    if opt in item and not isinstance(item[opt], str):
                        err("invalid_catalog", field + "." + opt,
                            f"{opt} must be a string")
                if "icon_url" in item and isinstance(item["icon_url"], str) \
                        and not URL_RE.match(item["icon_url"]):
                    err("invalid_catalog", field + ".icon_url",
                        "icon_url must be an absolute URI")
    return errors


def _catalog_signing_bytes(catalog):
    body = {k: v for k, v in catalog.items() if k != "signature"}
    return canonical_json(body)


def _sign_catalog_document(catalog, seed):
    sig = ed25519.sign(seed, _catalog_signing_bytes(catalog))
    out = dict(catalog)
    out["signature"] = base64.b64encode(sig).decode("ascii")
    return out


def _verify_catalog_signature(catalog, pub):
    sig_b64 = catalog.get("signature")
    if not isinstance(sig_b64, str) or not sig_b64:
        raise CliError("catalog is unsigned", code="invalid_catalog_signature",
                       exit_code=1)
    try:
        sig = base64.b64decode(sig_b64.encode("ascii"), validate=True)
    except Exception:
        raise CliError("catalog signature is not valid base64",
                       code="invalid_catalog_signature", exit_code=1)
    if len(sig) != 64:
        raise CliError("catalog signature must be 64 bytes",
                       code="invalid_catalog_signature", exit_code=1)
    if not ed25519.verify(pub, sig, _catalog_signing_bytes(catalog)):
        raise CliError("catalog signature verification failed",
                       code="invalid_catalog_signature", exit_code=1)


def _load_catalog(store_dir):
    path = Path(store_dir) / CATALOG_FILE
    if not path.is_file():
        raise CliError(
            f"store catalog not found: {path}", code="store_not_initialized",
            exit_code=1, hint=f"run: playos store init {store_dir}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise CliError(f"cannot read catalog {path}: {exc}", code="invalid_catalog",
                       exit_code=1)


def _write_catalog(store_dir, catalog):
    errors = validate_catalog(catalog)
    if errors:
        raise CliError("catalog validation failed", code="invalid_catalog",
                       exit_code=1, extra={"errors": errors})
    _atomic_write(Path(store_dir) / CATALOG_FILE, canonical_json(catalog))


# ── commands ──────────────────────────────────────────────────────────────────

def store_keygen(store_dir, *, force=False):
    seed, pub = _write_store_key_pair(store_dir, force=force)
    return {
        "ok": True,
        "store_dir": str(Path(store_dir).resolve()),
        "public_key_b64": pubkey_b64(pub),
        "public_key_fingerprint": pubkey_fingerprint(pub),
        "sec_path": str((Path(store_dir) / STORE_KEY_SEC).resolve()),
        "pub_path": str((Path(store_dir) / STORE_KEY_PUB).resolve()),
    }


def store_init(store_dir, *, store_id=None, generated_at=None, env=None):
    store_dir = Path(store_dir)
    if (store_dir / CATALOG_FILE).exists():
        raise CliError(f"store catalog already exists: {store_dir / CATALOG_FILE}",
                       code="catalog_exists", exit_code=1,
                       hint="use `playos store add`/`store sign-catalog` on an existing store")
    key_created = False
    if not (store_dir / STORE_KEY_SEC).exists():
        _write_store_key_pair(store_dir)
        key_created = True
    pub, _ = _load_store_public(store_dir, exit_code=1)
    sid = store_id if store_id else store_dir.resolve().name
    if not isinstance(sid, str) or not is_safe_id(sid):
        raise CliError(f"invalid store id: {sid!r}", code="invalid_store_id",
                       exit_code=2,
                       hint="use letters/digits/._- (pass --store-id)")
    ts = _now_ts(generated_at, env)
    catalog = {
        "catalog_version": 1,
        "store_id": sid,
        "generated_at": ts,
        "items": [],
        "signature": "",
    }
    _write_catalog(store_dir, catalog)
    return {
        "ok": True,
        "store_dir": str(store_dir.resolve()),
        "store_id": sid,
        "generated_at": ts,
        "public_key_b64": pubkey_b64(pub),
        "public_key_fingerprint": pubkey_fingerprint(pub),
        "key_created": key_created,
    }


def _safe_version_component(version):
    if not isinstance(version, str) or not FILENAME_VERSION_RE.match(version):
        raise CliError(f"unsafe package version for store filename: {version!r}",
                       code="invalid_manifest", exit_code=2)
    return version


def _infer_base_url(catalog):
    for item in catalog.get("items", []):
        url = item.get("url")
        if isinstance(url, str) and "/" in url:
            prefix = url.rsplit("/", 1)[0] + "/"
            if URL_RE.match(prefix):
                return prefix
    return DEFAULT_BASE_URL


def _version_cmp(a, b):
    """Dotted numeric version comparison matching libplayos ps_version_cmp."""
    pa = a.split(".") if a else []
    pb = b.split(".") if b else []
    i = 0
    while i < len(pa) or i < len(pb):
        xa = pa[i] if i < len(pa) else ""
        xb = pb[i] if i < len(pb) else ""
        if xa.isdigit() and xb.isdigit():
            ia, ib = int(xa), int(xb)
            if ia != ib:
                return -1 if ia < ib else 1
        else:
            if xa != xb:
                return -1 if xa < xb else 1
        i += 1
    return 0


def _delta_rel_path(app_id, from_version, to_version):
    return f"{DELTAS_DIR}/{app_id}/{from_version}-to-{to_version}.gpd"


def _load_deltas_doc(store_dir):
    path = Path(store_dir) / DELTAS_FILE
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise CliError(f"cannot read {path}: {exc}", code="invalid_deltas_index",
                       exit_code=1)
    errors = delta.validate_deltas_index(doc)
    if errors:
        raise CliError("deltas index validation failed", code="invalid_deltas_index",
                       exit_code=1, extra={"errors": errors})
    return doc


def _generate_store_deltas(store_dir, gpk_path, app_id, version, base_url,
                           store_seed, store_id, *, delta_from=None,
                           delta_key=None, no_delta=False, generated_at=None,
                           env=None):
    if no_delta:
        return {"deltas": [], "delta_skipped": None}
    explicit = [Path(x).expanduser() for x in (delta_from or [])]
    skipped = None
    candidates = []
    if explicit:
        for path in explicit:
            if not path.is_file():
                raise CliError(f"delta base package not found: {path}",
                               code="file_not_found", exit_code=1)
            candidates.append((path, True))
    else:
        target_ver = version
        prev = []
        for path in Path(store_dir).glob(f"{app_id}-*.gpk"):
            name = path.name
            prefix = f"{app_id}-"
            if not name.startswith(prefix) or not name.endswith(".gpk"):
                continue
            ver = name[len(prefix):-4]
            if ver == target_ver:
                continue
            prev.append((ver, path))
        prev.sort(key=functools.cmp_to_key(lambda x, y: _version_cmp(x[0], y[0])),
                  reverse=True)
        for ver, path in prev[:3]:
            candidates.append((path, False))
        if not candidates:
            skipped = "no previous version"
    target_path = Path(gpk_path)
    target_size = target_path.stat().st_size
    generated = []
    new_entries = []
    for base_path, is_explicit in candidates:
        fd, tmp_name = tempfile.mkstemp(dir=str(target_path.parent),
                                        prefix=".playos-store-delta-", suffix=".gpd")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            info = delta.generate_delta(base_path, target_path, tmp_path,
                                        key=delta_key, env=env)
            if not is_explicit and target_size and info["size"] > 0.9 * target_size:
                skipped = "delta not smaller than 90% of package"
                continue
            rel = _delta_rel_path(app_id, info["from_version"], info["to_version"])
            dest = Path(store_dir) / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp_store = dest.with_name(dest.name + ".tmp")
            shutil.copyfile(str(tmp_path), str(tmp_store))
            os.replace(str(tmp_store), str(dest))
            os.chmod(str(dest), 0o644)
            url = base_url + rel
            entry = {
                "app_id": app_id,
                "from_version": info["from_version"],
                "from_sha256": info["from_sha256"],
                "to_version": info["to_version"],
                "to_sha256": info["to_sha256"],
                "format": "gpd-1",
                "size": info["size"],
                "sha256": info["sha256"],
                "url": url,
            }
            new_entries.append(entry)
            generated.append({"from_version": info["from_version"],
                              "to_version": info["to_version"],
                              "sha256": info["sha256"], "size": info["size"],
                              "status": "stored", "url": url})
        except CliError as exc:
            skipped = f"delta skipped: {exc.message}"
        finally:
            try:
                tmp_path.unlink()
            except OSError:
                pass
    if new_entries:
        doc = _load_deltas_doc(store_dir)
        if doc is None:
            doc = {"deltas_version": 1, "store_id": store_id,
                   "generated_at": _now_ts(generated_at, env), "items": []}
        items = [it for it in doc.get("items", [])
                 if not (it.get("app_id") == app_id and
                         it.get("to_version") == version)]
        items.extend(new_entries)
        items.sort(key=lambda it: (it.get("app_id", ""), it.get("from_version", ""),
                                   it.get("to_version", "")))
        doc = dict(doc)
        doc["deltas_version"] = 1
        doc["store_id"] = store_id
        doc["generated_at"] = _now_ts(generated_at, env)
        doc["items"] = items
        signed = delta.sign_deltas_index(doc, store_seed)
        _atomic_write(Path(store_dir) / DELTAS_FILE, canonical_json(signed))
    return {"deltas": generated, "delta_skipped": skipped}


def store_add(store_dir, gpk_path, *, base_url=None, package_key=None,
              generated_at=None, env=None, delta_from=None, delta_key=None,
              no_delta=False):
    store_dir = Path(store_dir)
    catalog = _load_catalog(store_dir)
    errors = validate_catalog(catalog)
    if errors:
        raise CliError("catalog validation failed", code="invalid_catalog",
                       exit_code=1, extra={"errors": errors})
    seed = _load_store_secret(store_dir, exit_code=1)

    if base_url is None:
        base_url = _infer_base_url(catalog)
    if not isinstance(base_url, str) or not URL_RE.match(base_url):
        raise CliError(f"invalid base URL: {base_url!r}", code="invalid_base_url",
                       exit_code=2)
    if not base_url.endswith("/"):
        base_url += "/"

    info = verify_package(gpk_path, key=package_key, env=env)
    app_id = info["app_id"]
    version = _safe_version_component(info["version"])
    filename = f"{app_id}-{version}.gpk"
    dest = store_dir / filename
    src = Path(gpk_path).expanduser().resolve()
    try:
        if src != dest.resolve():
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".tmp")
            shutil.copyfile(str(src), str(tmp))
            os.replace(str(tmp), str(dest))
            os.chmod(str(dest), 0o644)
    except OSError as exc:
        raise CliError(f"cannot stage package into store: {exc}",
                       code="store_io_error", exit_code=1)
    size = dest.stat().st_size
    sha = sha256_file(dest)

    item = {
        "app_id": app_id,
        "type": info["type"],
        "version": info["version"],
        "size": size,
        "sha256": sha,
        "url": base_url + filename,
        "min_api": info["api_version"],
    }
    if isinstance(info.get("name"), str) and info["name"]:
        item["name"] = info["name"]
    if isinstance(info.get("description"), str) and info["description"]:
        item["description"] = info["description"]

    items = [it for it in catalog.get("items", [])
             if isinstance(it, dict) and it.get("app_id") != app_id]
    items.append(item)
    items.sort(key=lambda it: (it.get("app_id", ""), it.get("version", "")))
    catalog = dict(catalog)
    catalog["items"] = items
    catalog["generated_at"] = _now_ts(generated_at, env)
    catalog = _sign_catalog_document(catalog, seed)
    _write_catalog(store_dir, catalog)
    delta_res = _generate_store_deltas(
        store_dir, dest, app_id, info["version"], base_url, seed,
        catalog.get("store_id", ""), delta_from=delta_from,
        delta_key=delta_key, no_delta=no_delta, generated_at=generated_at,
        env=env)
    result = {
        "ok": True,
        "store_dir": str(store_dir.resolve()),
        "app_id": app_id,
        "version": info["version"],
        "filename": filename,
        "item": item,
        "catalog": catalog,
        "deltas": delta_res["deltas"],
        "generated_at": catalog["generated_at"],
        "public_key_b64": pubkey_b64(ed25519.public_key(seed)),
        "signature_fingerprint": pubkey_fingerprint(ed25519.public_key(seed)),
        "package": info,
    }
    if delta_res.get("delta_skipped"):
        result["delta_skipped"] = delta_res["delta_skipped"]
    return result


def store_sign_catalog(store_dir, *, generated_at=None, env=None):
    store_dir = Path(store_dir)
    catalog = _load_catalog(store_dir)
    errors = validate_catalog(catalog)
    if errors:
        raise CliError("catalog validation failed", code="invalid_catalog",
                       exit_code=1, extra={"errors": errors})
    seed = _load_store_secret(store_dir, exit_code=1)
    catalog = dict(catalog)
    catalog["generated_at"] = _now_ts(generated_at, env)
    catalog = _sign_catalog_document(catalog, seed)
    _write_catalog(store_dir, catalog)
    deltas_path = store_dir / DELTAS_FILE
    if deltas_path.is_file():
        deltas_doc = _load_deltas_doc(store_dir)
        deltas_doc = dict(deltas_doc)
        deltas_doc["generated_at"] = _now_ts(generated_at, env)
        signed_deltas = delta.sign_deltas_index(deltas_doc, seed)
        _atomic_write(deltas_path, canonical_json(signed_deltas))
    pub = ed25519.public_key(seed)
    return {
        "ok": True,
        "store_dir": str(store_dir.resolve()),
        "store_id": catalog.get("store_id"),
        "generated_at": catalog["generated_at"],
        "items": len(catalog.get("items", [])),
        "public_key_b64": pubkey_b64(pub),
        "public_key_fingerprint": pubkey_fingerprint(pub),
        "catalog": catalog,
    }


def store_verify(store_dir, *, key=None):
    store_dir = Path(store_dir)
    catalog = _load_catalog(store_dir)
    errors = validate_catalog(catalog)
    if errors:
        raise CliError("catalog validation failed", code="invalid_catalog",
                       exit_code=1, extra={"errors": errors})
    pub, key_label = _load_store_public(store_dir, explicit=key, exit_code=1)
    _verify_catalog_signature(catalog, pub)

    checks = [
        {"name": "catalog_schema", "ok": True, "detail": "catalog-v1 valid"},
        {"name": "catalog_signature", "ok": True, "detail": key_label},
    ]
    checked = 0
    skipped = 0
    for item in catalog.get("items", []):
        filename = item["url"].rsplit("/", 1)[-1]
        local = store_dir / filename
        if not local.is_file():
            skipped += 1
            checks.append({"name": f"item {item['app_id']}", "ok": True,
                           "detail": "package not present locally (skipped)"})
            continue
        size = local.stat().st_size
        if size != item["size"]:
            raise CliError(
                f"item {item['app_id']} size mismatch: catalog {item['size']} != {size}",
                code="size_mismatch", exit_code=1)
        sha = sha256_file(local)
        if sha != item["sha256"]:
            raise CliError(
                f"item {item['app_id']} SHA-256 mismatch", code="hash_mismatch",
                exit_code=1)
        checked += 1
        checks.append({"name": f"item {item['app_id']}", "ok": True,
                       "detail": f"size+sha256 ok ({filename})"})
    deltas_count = 0
    deltas_checked = 0
    deltas_skipped = 0
    deltas_path = store_dir / DELTAS_FILE
    if deltas_path.is_file():
        try:
            deltas_doc = json.loads(deltas_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise CliError(f"cannot read {deltas_path}: {exc}",
                           code="invalid_deltas_index", exit_code=1)
        delta.verify_deltas_index(deltas_doc, pub)
        checks.append({"name": "deltas_schema", "ok": True,
                       "detail": "store-deltas-v1 valid"})
        checks.append({"name": "deltas_signature", "ok": True, "detail": key_label})
        for item in deltas_doc.get("items", []):
            deltas_count += 1
            rel = _delta_rel_path(item["app_id"], item["from_version"],
                                  item["to_version"])
            local = store_dir / rel
            if not local.is_file():
                deltas_skipped += 1
                checks.append({"name": f"delta {item['app_id']}", "ok": True,
                               "detail": "delta file not present locally (skipped)"})
                continue
            size = local.stat().st_size
            if size != item["size"]:
                raise CliError(f"delta {item['app_id']} size mismatch: "
                               f"catalog {item['size']} != {size}",
                               code="size_mismatch", exit_code=1)
            sha = sha256_file(local)
            if sha != item["sha256"]:
                raise CliError(f"delta {item['app_id']} SHA-256 mismatch",
                               code="hash_mismatch", exit_code=1)
            deltas_checked += 1
            checks.append({"name": f"delta {item['app_id']}", "ok": True,
                           "detail": f"size+sha256 ok ({rel})"})
    return {
        "ok": True,
        "store_dir": str(store_dir.resolve()),
        "store_id": catalog.get("store_id"),
        "generated_at": catalog.get("generated_at"),
        "key": key_label,
        "items": len(catalog.get("items", [])),
        "items_checked": checked,
        "items_skipped": skipped,
        "deltas": deltas_count,
        "deltas_checked": deltas_checked,
        "deltas_skipped": deltas_skipped,
        "checks": checks,
    }


def store_serve(store_dir, *, host="0.0.0.0", port=8080, json_mode=False):
    store_dir = Path(store_dir).resolve()
    if not (store_dir / CATALOG_FILE).is_file():
        raise CliError(f"store catalog not found: {store_dir / CATALOG_FILE}",
                       code="store_not_initialized", exit_code=1,
                       hint=f"run: playos store init {store_dir}")
    pub, _ = _load_store_public(store_dir, exit_code=1)
    try:
        port = int(port)
    except (TypeError, ValueError):
        raise CliError(f"invalid port: {port!r}", code="usage", exit_code=2)
    if not (0 <= port <= 65535):
        raise CliError(f"invalid port: {port}", code="usage", exit_code=2)

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(store_dir), **kwargs)

        def log_message(self, fmt, *args):
            print(f"serve: {fmt % args}", file=sys.stderr)

    try:
        server = http.server.ThreadingHTTPServer((host, port), Handler)
    except OSError as exc:
        raise CliError(f"cannot bind {host}:{port}: {exc}", code="serve_failed",
                       exit_code=1)
    actual_port = server.server_address[1]
    display_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    catalog_url = f"http://{display_host}:{actual_port}/catalog.json"
    startup = {
        "ok": True,
        "store_dir": str(store_dir),
        "host": host,
        "port": actual_port,
        "catalog_url": catalog_url,
        "public_key_b64": pubkey_b64(pub),
        "public_key_fingerprint": pubkey_fingerprint(pub),
    }
    if json_mode:
        sys.stdout.write(json.dumps(startup) + "\n")
        sys.stdout.flush()
    else:
        print(f"serving store {store_dir} at http://{host}:{actual_port}/")
        print(f"catalog_url: {catalog_url}")
        print(f"public_key: {pubkey_b64(pub)}")
        sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return {
        "ok": True,
        "stopped": True,
        "store_dir": str(store_dir),
        "port": actual_port,
    }


HOSTED_RESPONSE_MAX = 1024 * 1024
HOSTED_ERROR_CODES = {
    "invalid_package", "invalid_signature", "invalid_manifest",
    "manifest_mismatch", "manifest_missing", "unsupported_format",
    "unsupported_type", "api_too_new", "arch_mismatch", "size_mismatch",
    "hash_mismatch", "bad_merkle", "unsafe_path", "duplicate_path",
    "invalid_structure", "invalid_header", "delta_target_mismatch",
    "delta_base_missing", "delta_conflict", "delta_too_large",
}


def hosted_store_base(store_url):
    """Return (store_root, api_base) for an http(s) marketplace URL."""
    parts = urllib.parse.urlsplit(store_url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise CliError(f"invalid hosted store URL: {store_url!r}",
                       code="usage", exit_code=2,
                       hint="use https://store.playos.dev or an explicit http(s) URL")
    path = parts.path.rstrip("/")
    root = f"{parts.scheme}://{parts.netloc}"
    suffix = "/api/v1/marketplace"
    if path.endswith(suffix):
        store_root = root + path[:-len(suffix)]
    else:
        store_root = root + path
    if store_root.endswith("/"):
        store_root = store_root.rstrip("/")
    return store_root, store_root + suffix


def _hosted_connection(parts, timeout):
    if parts.scheme == "https":
        return http.client.HTTPSConnection(
            parts.hostname, parts.port, timeout=timeout,
            context=ssl.create_default_context())
    return http.client.HTTPConnection(parts.hostname, parts.port, timeout=timeout)


def _hosted_error(status, body):
    code = None
    message = None
    try:
        doc = json.loads(body.decode("utf-8")) if body else None
    except (ValueError, UnicodeDecodeError):
        doc = None
    if isinstance(doc, dict):
        err = doc.get("error")
        if isinstance(err, dict):
            code = err.get("code")
            message = err.get("message")
    if status == 401:
        mapped = "unauthorized"
    elif status == 403:
        mapped = "forbidden_publisher"
    elif status == 404:
        mapped = "not_found"
    elif status == 409:
        mapped = code if code == "delta_conflict" else "package_conflict"
    elif status == 413:
        mapped = "payload_too_large"
    elif status in (400, 422):
        mapped = code if code in HOSTED_ERROR_CODES else "invalid_package"
    else:
        mapped = "store_error"
    detail = message or code or f"HTTP {status}"
    if code and mapped != code:
        detail = f"{code}: {detail}" if message else code
    return CliError(detail, code=mapped, exit_code=1,
                    extra={"http_status": status,
                           "server_code": code} if code else {"http_status": status})


def _hosted_request_json(method, url, token, *, body=None, timeout=60):
    parts = urllib.parse.urlsplit(url)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
        headers["Content-Length"] = str(len(body))
    conn = _hosted_connection(parts, timeout)
    try:
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read(HOSTED_RESPONSE_MAX)
    except (OSError, http.client.HTTPException) as exc:
        raise CliError(f"marketplace store unreachable: {exc}",
                       code="store_error", exit_code=1)
    finally:
        conn.close()
    if resp.status < 200 or resp.status >= 300:
        raise _hosted_error(resp.status, data)
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise CliError(f"invalid marketplace response: {exc}",
                       code="store_error", exit_code=1)
    if not isinstance(doc, dict) or doc.get("ok") is not True:
        raise CliError("marketplace store rejected the request",
                       code="store_error", exit_code=1)
    return doc


def _hosted_upload_file(url, token, gpk_path, timeout=60, fields=None):
    parts = urllib.parse.urlsplit(url)
    path = parts.path or "/"
    p = Path(gpk_path)
    try:
        size = p.stat().st_size
    except OSError as exc:
        raise CliError(f"cannot read package {p}: {exc}", code="file_not_found",
                       exit_code=1)
    boundary = "----playos-publish-" + secrets.token_hex(16)
    filename = p.name.replace('"', "_").replace("\\", "_")
    prefix = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8")
    extra = b""
    for key, value in (fields or {}).items():
        if value is None or value == "":
            continue
        extra += (
            f"\r\n--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{key}"\r\n\r\n'
            f"{value}"
        ).encode("utf-8")
    suffix = extra + f"\r\n--{boundary}--\r\n".encode("ascii")
    conn = _hosted_connection(parts, timeout)
    try:
        conn.putrequest("POST", path)
        conn.putheader("Authorization", f"Bearer {token}")
        conn.putheader("Accept", "application/json")
        conn.putheader("Content-Type",
                       f"multipart/form-data; boundary={boundary}")
        conn.putheader("Content-Length", str(len(prefix) + size + len(suffix)))
        conn.endheaders()
        conn.send(prefix)
        with open(p, "rb") as f:
            while True:
                chunk = f.read(256 * 1024)
                if not chunk:
                    break
                conn.send(chunk)
        conn.send(suffix)
        resp = conn.getresponse()
        data = resp.read(HOSTED_RESPONSE_MAX)
    except (OSError, http.client.HTTPException) as exc:
        raise CliError(f"marketplace store unreachable: {exc}",
                       code="store_error", exit_code=1)
    finally:
        conn.close()
    if resp.status < 200 or resp.status >= 300:
        raise _hosted_error(resp.status, data)
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise CliError(f"invalid marketplace response: {exc}",
                       code="store_error", exit_code=1)
    if not isinstance(doc, dict) or doc.get("ok") is not True:
        raise CliError("marketplace store rejected the upload",
                       code="store_error", exit_code=1)
    return doc


def _hosted_get_bytes(url, timeout=60):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise CliError(f"unsupported URL: {url}", code="store_error", exit_code=1)
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            if resp.status < 200 or resp.status >= 300:
                raise CliError(f"HTTP {resp.status} fetching {url}",
                               code="store_error", exit_code=1)
            return resp.read(HOSTED_RESPONSE_MAX * 16)
    except CliError:
        raise
    except Exception as exc:
        raise CliError(f"cannot fetch {url}: {exc}", code="store_error", exit_code=1)


def _manifest_license_from_gpk(gpk_path):
    """Return a valid optional license string from the package manifest, if any."""
    try:
        info = inspect_package(gpk_path)
    except CliError:
        return None
    manifest = (info.get("header") or {}).get("installed_manifest") or {}
    lic = manifest.get("license") if isinstance(manifest, dict) else None
    if not isinstance(lic, str):
        return None
    lic = lic.strip()
    if not lic or len(lic) > 200:
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in lic):
        return None
    return lic


def publish_hosted(store_url, gpk_path, token, *, publish=True, env=None,
                   timeout=60, delta_from=None, delta_key=None, no_delta=False,
                   channels=None, release_notes=None, categories=None):
    """Publish a .gpk to an API-first marketplace (Sprint 117/126)."""
    token = (token or "").strip()
    if not token:
        raise CliError("hosted publish requires --token (or PLAYOS_MARKETPLACE_TOKEN)",
                       code="usage", exit_code=2,
                       hint="pass --token <keycloak access token> with an http(s) --store URL")
    p = Path(gpk_path).expanduser()
    if not p.is_file():
        raise CliError(f"package file not found: {p}", code="file_not_found",
                       exit_code=1)
    selected = []
    for ch in (channels or ["prod"]):
        if ch not in ("dev", "beta", "prod"):
            raise CliError(f"invalid channel: {ch!r}", code="invalid_channel", exit_code=2)
        if ch not in selected:
            selected.append(ch)
    store_root, api_base = hosted_store_base(str(store_url))
    fields = {}
    if release_notes:
        fields["release_notes"] = release_notes
    if categories:
        fields["categories"] = ",".join(categories)
    upload = _hosted_upload_file(api_base + "/packages", token, p,
                                 timeout=timeout, fields=fields)
    app_id = upload.get("app_id")
    version = upload.get("version")
    status = upload.get("status", "draft")
    if not isinstance(app_id, str) or not app_id or not isinstance(version, str) or not version:
        raise CliError("marketplace upload response missing app_id/version",
                       code="store_error", exit_code=1)
    # Sprint 154: propagate manifest license to app metadata when not already set.
    manifest_license = _manifest_license_from_gpk(p)
    license_metadata = None
    if manifest_license:
        quoted_meta_app = urllib.parse.quote(app_id, safe="")
        current = _hosted_request_json("GET", api_base + "/apps/" + quoted_meta_app,
                                       token, timeout=timeout)
        meta_doc = current.get("metadata") if isinstance(current, dict) else None
        existing_license = ""
        if isinstance(meta_doc, dict) and isinstance(meta_doc.get("license"), str):
            existing_license = meta_doc.get("license").strip()
        if not existing_license:
            body = json.dumps({"license": manifest_license}, separators=(",", ":")).encode("utf-8")
            _hosted_request_json("PUT", api_base + "/apps/" + quoted_meta_app + "/meta",
                                 token, body=body, timeout=timeout)
            license_metadata = manifest_license
        else:
            license_metadata = existing_license
    active_channels = []
    if publish:
        quoted_app = urllib.parse.quote(app_id, safe="")
        quoted_ver = urllib.parse.quote(version, safe="")
        for ch in selected:
            if ch == "prod":
                url = f"{api_base}/packages/{quoted_app}/{quoted_ver}/publish"
            else:
                url = (f"{api_base}/packages/{quoted_app}/{quoted_ver}"
                       f"/channels/{urllib.parse.quote(ch, safe='')}/publish")
            pub = _hosted_request_json("POST", url, token, body=b"", timeout=timeout)
            status = pub.get("status", "published")
            reported = pub.get("channels") or [ch]
            for name in reported:
                if name not in active_channels:
                    active_channels.append(name)
        if not active_channels:
            active_channels = selected
    result = {
        "ok": True,
        "store": store_root,
        "app_id": app_id,
        "version": version,
        "sha256": upload.get("sha256"),
        "size": upload.get("size"),
        "status": status,
        "channels": active_channels,
        "catalog_url": api_base + "/catalog.json",
        "channel_catalog_urls": {
            ch: api_base + "/catalog.json" + ("" if ch == "prod" else "?channel=" + ch)
            for ch in active_channels
        },
        "filename": upload.get("filename", f"{app_id}-{version}.gpk"),
        "download_url": upload.get("download_url"),
    }
    if release_notes:
        result["release_notes"] = release_notes
    if categories:
        result["categories"] = list(categories)
    if upload.get("duplicate"):
        result["duplicate"] = True
    if manifest_license:
        result["license"] = manifest_license
        if license_metadata:
            result["license_metadata"] = license_metadata

    deltas_summary = []
    delta_skipped = None
    if no_delta:
        pass
    elif not publish:
        delta_skipped = "draft publish"
    else:
        auto = not bool(delta_from)
        tmp_files = []
        bases = []
        try:
            if delta_from:
                for item in delta_from:
                    bp = Path(item).expanduser()
                    if not bp.is_file():
                        delta_skipped = f"delta base not found: {bp}"
                        continue
                    bases.append((bp, True))
            else:
                try:
                    cat = json.loads(_hosted_get_bytes(
                        api_base + "/catalog.json", timeout=timeout).decode("utf-8"))
                    items = cat.get("items", []) if isinstance(cat, dict) else []
                    prev = []
                    for it in items:
                        if not isinstance(it, dict) or it.get("app_id") != app_id:
                            continue
                        if not isinstance(it.get("version"), str):
                            continue
                        if it.get("version") == version:
                            continue
                        prev.append((it["version"], it.get("url")))
                    prev.sort(key=functools.cmp_to_key(
                        lambda x, y: _version_cmp(x[0], y[0])), reverse=True)
                    for ver, url in prev[:3]:
                        if not isinstance(url, str) or not url:
                            continue
                        data = _hosted_get_bytes(url, timeout=timeout)
                        fd, tmp_name = tempfile.mkstemp(prefix=".playos-prev-gpk-",
                                                        suffix=".gpk")
                        with os.fdopen(fd, "wb") as f:
                            f.write(data)
                        tmp_files.append(Path(tmp_name))
                        bases.append((Path(tmp_name), False))
                except CliError as exc:
                    delta_skipped = f"previous versions unavailable: {exc.message}"
                except Exception as exc:
                    delta_skipped = f"previous versions unavailable: {exc}"
            if bases:
                try:
                    target_pkg = Path(gpk_path).expanduser()
                    target_size = target_pkg.stat().st_size
                    quoted_app = urllib.parse.quote(app_id, safe="")
                    quoted_ver = urllib.parse.quote(version, safe="")
                    for base_path, is_explicit in bases:
                        fd, tmp_name = tempfile.mkstemp(prefix=".playos-delta-",
                                                        suffix=".gpd")
                        os.close(fd)
                        tmp_delta = Path(tmp_name)
                        try:
                            info = delta.generate_delta(base_path, target_pkg,
                                                        tmp_delta,
                                                        key=delta_key, env=env)
                            if auto and target_size and info["size"] > 0.9 * target_size:
                                delta_skipped = "delta not smaller than 90% of package"
                                continue
                            up = _hosted_upload_file(
                                f"{api_base}/packages/{quoted_app}/{quoted_ver}/deltas",
                                token, tmp_delta, timeout=timeout)
                            deltas_summary.append({
                                "from_version": info["from_version"],
                                "to_version": info["to_version"],
                                "sha256": info["sha256"],
                                "size": info["size"],
                                "status": up.get("status", "stored"),
                                "download_url": up.get("download_url"),
                            })
                        except CliError as exc:
                            delta_skipped = f"delta skipped: {exc.message}"
                        finally:
                            try:
                                tmp_delta.unlink()
                            except OSError:
                                pass
                except CliError as exc:
                    delta_skipped = f"delta skipped: {exc.message}"
        finally:
            for tf in tmp_files:
                try:
                    tf.unlink()
                except OSError:
                    pass
    if deltas_summary:
        result["deltas"] = deltas_summary
    if delta_skipped:
        result["delta_skipped"] = delta_skipped
    return result


def publish_package(store_dir, gpk_path, *, base_url=None, package_key=None,
                    generated_at=None, env=None, delta_from=None,
                    delta_key=None, no_delta=False):
    raw = str(store_dir)
    if "://" in raw or raw.startswith("git@") or raw.startswith("ssh:"):
        raise CliError(
            f"publish --store expects a local store directory, got {raw!r}",
            code="unsupported_store_url", exit_code=2,
            hint="clone the git-backed store checkout locally and publish into it")
    sdir = Path(store_dir).expanduser()
    if not sdir.is_dir():
        raise CliError(f"store directory not found: {sdir}",
                       code="store_not_initialized", exit_code=1,
                       hint=f"run: playos store init {sdir}")
    if not (sdir / CATALOG_FILE).is_file():
        raise CliError(f"store catalog not found: {sdir / CATALOG_FILE}",
                       code="store_not_initialized", exit_code=1,
                       hint=f"run: playos store init {sdir}")
    result = store_add(sdir, gpk_path, base_url=base_url, package_key=package_key,
                       generated_at=generated_at, env=env,
                       delta_from=delta_from, delta_key=delta_key,
                       no_delta=no_delta)
    return result
