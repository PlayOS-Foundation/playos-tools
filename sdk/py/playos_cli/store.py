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
from pathlib import Path

from . import ed25519
from .errors import CliError
from .manifest import is_safe_id
from .package import (CATALOG_SCHEMA_SHA256, canonical_json, decode_public_key,
                      decode_secret_key, pubkey_b64, pubkey_fingerprint,
                      sha256_file, verify_package)

STORE_KEY_SEC = "store.key.sec"
STORE_KEY_PUB = "store.key.pub"
CATALOG_FILE = "catalog.json"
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


def store_add(store_dir, gpk_path, *, base_url=None, package_key=None,
              generated_at=None, env=None):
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
    return {
        "ok": True,
        "store_dir": str(store_dir.resolve()),
        "app_id": app_id,
        "version": info["version"],
        "filename": filename,
        "item": item,
        "catalog": catalog,
        "generated_at": catalog["generated_at"],
        "public_key_b64": pubkey_b64(ed25519.public_key(seed)),
        "signature_fingerprint": pubkey_fingerprint(ed25519.public_key(seed)),
        "package": info,
    }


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
    return {
        "ok": True,
        "store_dir": str(store_dir.resolve()),
        "store_id": catalog.get("store_id"),
        "generated_at": catalog.get("generated_at"),
        "key": key_label,
        "items": len(catalog.get("items", [])),
        "items_checked": checked,
        "items_skipped": skipped,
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
    "invalid_structure", "invalid_header",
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
        mapped = "package_conflict"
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


def _hosted_upload_file(url, token, gpk_path, timeout=60):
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
    suffix = f"\r\n--{boundary}--\r\n".encode("ascii")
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


def publish_hosted(store_url, gpk_path, token, *, publish=True, env=None,
                   timeout=60):
    """Publish a .gpk to an API-first marketplace (Sprint 117)."""
    token = (token or "").strip()
    if not token:
        raise CliError("hosted publish requires --token (or PLAYOS_MARKETPLACE_TOKEN)",
                       code="usage", exit_code=2,
                       hint="pass --token <keycloak access token> with an http(s) --store URL")
    p = Path(gpk_path).expanduser()
    if not p.is_file():
        raise CliError(f"package file not found: {p}", code="file_not_found",
                       exit_code=1)
    store_root, api_base = hosted_store_base(str(store_url))
    upload = _hosted_upload_file(api_base + "/packages", token, p,
                                 timeout=timeout)
    app_id = upload.get("app_id")
    version = upload.get("version")
    status = upload.get("status", "draft")
    if not isinstance(app_id, str) or not app_id or not isinstance(version, str) or not version:
        raise CliError("marketplace upload response missing app_id/version",
                       code="store_error", exit_code=1)
    if publish and status == "draft":
        quoted_app = urllib.parse.quote(app_id, safe="")
        quoted_ver = urllib.parse.quote(version, safe="")
        pub = _hosted_request_json(
            "POST", f"{api_base}/packages/{quoted_app}/{quoted_ver}/publish",
            token, body=b"", timeout=timeout)
        status = pub.get("status", "published")
    result = {
        "ok": True,
        "store": store_root,
        "app_id": app_id,
        "version": version,
        "sha256": upload.get("sha256"),
        "size": upload.get("size"),
        "status": status,
        "catalog_url": api_base + "/catalog.json",
        "filename": upload.get("filename", f"{app_id}-{version}.gpk"),
        "download_url": upload.get("download_url"),
    }
    if upload.get("duplicate"):
        result["duplicate"] = True
    return result


def publish_package(store_dir, gpk_path, *, base_url=None, package_key=None,
                    generated_at=None, env=None):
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
                       generated_at=generated_at, env=env)
    return result
