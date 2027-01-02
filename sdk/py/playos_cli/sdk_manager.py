# SPDX-License-Identifier: MIT
"""Verified standalone SDK bundle install/cache/activation (Sprint 128)."""

import hashlib
import json
import os
import re
import shutil
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import host, sdk_manifest
from .errors import CliError

MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024
MAX_EXTRACT_BYTES = 4 * 1024 * 1024 * 1024
MAX_MEMBERS = 30000
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._+-]{0,63}$")
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
RELEASE_BASE = ("https://github.com/PlayOS-Foundation/playos-refdistro/"
                "releases/download")
BUNDLE_ARCHIVE_RE = re.compile(
    r"^playos-sdk-([0-9A-Za-z][0-9A-Za-z._+-]{0,63})-linux-x86_64\.tar\.xz$")


def cache_root(env=None):
    env = os.environ if env is None else env
    xdg = env.get("XDG_CACHE_HOME")
    base = (Path(xdg).expanduser() if xdg
            else Path.home() / ".cache")
    return base.resolve() / "playos" / "sdk"


def _ensure_dir(path, mode=0o700):
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(str(path), mode)
    except OSError:
        pass
    return path


def active_version(env=None):
    env = os.environ if env is None else env
    try:
        value = (cache_root(env) / "current").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not value or "/" in value or "\\" in value or value in (".", ".."):
        return None
    if value.lower() in ("dev", "workspace"):
        return None
    if not VERSION_RE.match(value):
        return None
    return value


def active_sha256(env=None):
    ver = active_version(env)
    if not ver:
        return None
    meta = _read_meta(cache_root(env) / "meta" / f"{ver}.json")
    if isinstance(meta, dict) and isinstance(meta.get("sha256"), str):
        return meta["sha256"]
    return None


def _read_meta(path):
    try:
        obj = json.loads(Path(path).read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError):
        return None


def _write_meta(cache, version, meta):
    meta_dir = _ensure_dir(cache / "meta")
    tmp = meta_dir / f".{version}.json.tmp.{os.getpid()}"
    tmp.write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n",
                   encoding="utf-8")
    os.replace(str(tmp), str(meta_dir / f"{version}.json"))


def _write_current(cache, version):
    _ensure_dir(cache)
    tmp = cache / f".current.tmp.{os.getpid()}"
    tmp.write_text(version + "\n", encoding="utf-8")
    os.replace(str(tmp), str(cache / "current"))


def _check_version(value, what="version"):
    if (not isinstance(value, str) or not VERSION_RE.match(value)
            or value.lower() in ("dev", "workspace")):
        raise CliError(
            f"invalid {what}: {value!r}", code="invalid_version",
            exit_code=2,
            hint="use a concrete version like 0.3.52",
        )
    return value


def _check_sha(value, flag="--sha256"):
    if not isinstance(value, str) or not SHA_RE.match(value):
        raise CliError(f"{flag} must be 64 lowercase hex characters",
                       code="usage", exit_code=2)
    return value


def _looks_valid_bundle(bundle):
    bundle = Path(bundle)
    if not (bundle / "sdk" / "bin" / "playos").is_file():
        return False
    if not (bundle / "sdk-manifest.json").is_file():
        return False
    if not (bundle / "checksums.sha256").is_file():
        return False
    manifest, errors = sdk_manifest.read_manifest_file(bundle / "sdk-manifest.json")
    if errors or not isinstance(manifest, dict):
        return False
    return not sdk_manifest.validate_manifest(manifest)


def _validate_bundle(bundle, expected_version=None):
    bundle = Path(bundle)
    if not (bundle / "sdk" / "bin" / "playos").is_file():
        raise CliError("SDK bundle lacks sdk/bin/playos",
                       code="invalid_sdk_bundle", exit_code=1)
    mpath = bundle / "sdk-manifest.json"
    manifest, errors = sdk_manifest.read_manifest_file(mpath)
    if errors:
        raise CliError("SDK bundle manifest is unreadable",
                       code="invalid_sdk_bundle", exit_code=1,
                       extra={"errors": errors})
    errors = sdk_manifest.validate_manifest(manifest)
    if errors:
        raise CliError("SDK bundle manifest is invalid",
                       code="invalid_sdk_bundle", exit_code=1,
                       extra={"errors": errors})
    cross = sdk_manifest.cross_check_manifest(
        manifest, bundle / "sdk", bundle,
        templates_dir=bundle / "templates")
    if cross:
        raise CliError("SDK bundle manifest does not match its files",
                       code="invalid_sdk_bundle", exit_code=1,
                       extra={"errors": cross})
    cerrs = sdk_manifest.verify_checksums(manifest, bundle)
    if cerrs:
        code = ("checksum_mismatch"
                if any(e.get("code") == "checksum_mismatch" for e in cerrs)
                else "invalid_sdk_bundle")
        raise CliError("SDK bundle checksums failed verification",
                       code=code, exit_code=1,
                       extra={"errors": cerrs[:40]})
    if manifest.get("platform") != "linux-x86_64" or manifest.get("architecture") != "x86_64":
        raise CliError("SDK bundle platform/architecture is not linux-x86_64",
                       code="unsupported_platform", exit_code=1)
    if expected_version and manifest.get("sdk_version") != expected_version:
        raise CliError(
            f"SDK bundle version {manifest.get('sdk_version')!r} does not "
            f"match requested {expected_version!r}",
            code="version_mismatch", exit_code=1)
    return manifest, mpath


def _validate_url(url):
    parsed = urllib.parse.urlparse(str(url))
    if parsed.scheme == "https":
        return str(url)
    if parsed.scheme == "file":
        return str(url)
    if parsed.scheme == "http" and parsed.hostname in LOOPBACK_HOSTS:
        return str(url)
    raise CliError(
        f"unsupported SDK URL scheme: {parsed.scheme or '?'}",
        code="invalid_url", exit_code=2,
        hint="use https://, file://, or loopback http://127.0.0.1",
    )


def _download_to(url, dest, limit=MAX_DOWNLOAD_BYTES):
    _validate_url(url)
    h = hashlib.sha256()
    total = 0
    try:
        with urllib.request.urlopen(url, timeout=60) as resp:
            length = resp.headers.get("Content-Length")
            if length:
                try:
                    if int(length) > limit:
                        raise CliError(
                            "SDK archive exceeds the 2 GiB download limit",
                            code="download_too_large", exit_code=1)
                except ValueError:
                    pass
            with open(dest, "wb") as out:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > limit:
                        raise CliError(
                            "SDK archive exceeds the 2 GiB download limit",
                            code="download_too_large", exit_code=1)
                    h.update(chunk)
                    out.write(chunk)
    except CliError:
        raise
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise CliError(f"failed to download SDK archive: {exc}",
                       code="download_failed", exit_code=1)
    return h.hexdigest(), total


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _sidecar_sha(source, is_url):
    if is_url:
        url = _validate_url(source) + ".sha256"
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                data = resp.read(4096)
        except (urllib.error.URLError, OSError, ValueError):
            return None
        text = data.decode("utf-8", errors="replace")
    else:
        side = Path(str(source) + ".sha256")
        if not side.is_file():
            return None
        try:
            text = side.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
    first = text.strip().split()
    if not first or not SHA_RE.match(first[0]):
        return None
    return first[0]


def _safe_extract(archive, dest):
    try:
        tf = tarfile.open(str(archive), "r:*")
    except (tarfile.TarError, OSError) as exc:
        raise CliError(f"invalid SDK archive: {exc}",
                       code="invalid_sdk_bundle", exit_code=1)
    with tf:
        try:
            members = tf.getmembers()
        except (tarfile.TarError, OSError) as exc:
            raise CliError(f"invalid SDK archive: {exc}",
                           code="invalid_sdk_bundle", exit_code=1)
        if len(members) > MAX_MEMBERS:
            raise CliError("SDK archive has too many entries",
                           code="invalid_sdk_bundle", exit_code=1)
        total = 0
        for member in members:
            name = member.name
            if (not name or name.startswith("/") or "\\" in name
                    or re.match(r"^[A-Za-z]:", name)):
                raise CliError(f"unsafe path in SDK archive: {name}",
                               code="unsafe_path", exit_code=1)
            parts = [p for p in name.split("/") if p not in ("", ".")]
            if any(part == ".." for part in parts):
                raise CliError(f"unsafe path in SDK archive: {name}",
                               code="unsafe_path", exit_code=1)
            if member.issym() or member.islnk():
                raise CliError(f"SDK archive contains a link: {name}",
                               code="unsafe_path", exit_code=1)
            if not (member.isdir() or member.isfile()):
                raise CliError(f"unsupported SDK archive entry: {name}",
                               code="unsafe_path", exit_code=1)
            total += member.size
            if total > MAX_EXTRACT_BYTES:
                raise CliError("SDK archive expands beyond 4 GiB",
                               code="invalid_sdk_bundle", exit_code=1)
        try:
            try:
                tf.extractall(str(dest), filter="data")
            except TypeError:
                tf.extractall(str(dest))
        except (tarfile.TarError, OSError, ValueError) as exc:
            raise CliError(f"failed to extract SDK archive: {exc}",
                           code="invalid_sdk_bundle", exit_code=1)


def _find_bundle_root(extract_dir):
    candidates = [extract_dir] + [p for p in extract_dir.iterdir()
                                  if p.is_dir()]
    for cand in candidates:
        if ((cand / "sdk-manifest.json").is_file()
                and (cand / "checksums.sha256").is_file()
                and (cand / "sdk" / "bin" / "playos").is_file()):
            return cand
    raise CliError(
        "SDK archive payload lacks sdk-manifest.json, checksums.sha256 or "
        "sdk/bin/playos",
        code="invalid_sdk_bundle", exit_code=1)


def _default_url(version, channel, env):
    base = env.get("PLAYOS_SDK_BASE_URL")
    fname = f"playos-sdk-{version}-linux-x86_64.tar.xz"
    if base:
        return base.rstrip("/") + "/" + fname
    tag = f"v{version}" if channel == "prod" else "dev-latest"
    return f"{RELEASE_BASE}/{tag}/{fname}"


def _parse_local_version(path):
    m = BUNDLE_ARCHIVE_RE.match(Path(path).name)
    return m.group(1) if m else None


def _result(command, version, dest, sha256, cached, manifest_sha256=None):
    out = {
        "ok": True,
        "command": command,
        "version": version,
        "sdk_version": version,
        "status": "unchanged" if cached else "installed",
        "cached": bool(cached),
        "cache_dir": str(dest),
        "sdk_root": str(Path(dest) / "sdk"),
        "sha256": sha256,
    }
    if manifest_sha256:
        out["manifest_sha256"] = manifest_sha256
    return out


def install(target, *, url=None, sha256=None, channel="dev", force=False,
            env=None, platform_name=None, machine=None):
    env = os.environ if env is None else env
    host.require_supported(platform_name=platform_name, machine=machine,
                           env=env)
    if channel not in ("dev", "prod"):
        raise CliError("--channel must be dev or prod", code="usage",
                       exit_code=2)
    if sha256 is not None:
        sha256 = _check_sha(sha256)
    if target is None or str(target) == "":
        raise CliError("sdk install needs a version, bundle path or URL",
                       code="usage", exit_code=2)
    target_s = str(target)
    parsed = urllib.parse.urlparse(target_s)
    is_url_target = bool(parsed.scheme)
    expected_version = None
    is_url = False
    source = None
    if is_url_target:
        if url:
            raise CliError("pass either a URL target or --url, not both",
                           code="usage", exit_code=2)
        source = _validate_url(target_s)
        is_url = True
    else:
        local = Path(target_s).expanduser()
        if local.is_file():
            if url:
                raise CliError("--url is only valid with a version target",
                               code="usage", exit_code=2)
            source = local.resolve()
            expected_version = _parse_local_version(source)
        elif "/" in target_s or target_s.endswith((".tar.xz", ".tar.gz", ".tgz")):
            raise CliError(f"SDK bundle not found: {local}",
                           code="source_missing", exit_code=1)
        else:
            expected_version = _check_version(target_s, "SDK version")
            if url:
                source = _validate_url(url)
            else:
                source = _default_url(expected_version, channel, env)
            is_url = True

    expected_sha = sha256
    if expected_sha is None:
        expected_sha = _sidecar_sha(source, is_url)
        if expected_sha is None:
            raise CliError(
                "SDK archive checksum is required: pass --sha256 or provide "
                "a sibling .sha256 sidecar",
                code="checksum_required", exit_code=2)
    expected_sha = _check_sha(expected_sha)

    cache = _ensure_dir(cache_root(env))
    meta_dir = _ensure_dir(cache / "meta")
    tmp_dir = Path(tempfile.mkdtemp(prefix=".install-", dir=str(cache)))
    staging = None
    try:
        if is_url:
            archive = tmp_dir / "playos-sdk.tar.xz"
            actual_sha, _size = _download_to(source, archive)
        else:
            archive = Path(source)
            try:
                size = os.path.getsize(archive)
            except OSError as exc:
                raise CliError(f"cannot read SDK archive: {exc}",
                               code="source_missing", exit_code=1)
            if size > MAX_DOWNLOAD_BYTES:
                raise CliError("SDK archive exceeds the 2 GiB limit",
                               code="download_too_large", exit_code=1)
            actual_sha = _sha256_file(archive)
        if actual_sha != expected_sha:
            raise CliError(
                f"SDK archive checksum mismatch: expected {expected_sha}, "
                f"got {actual_sha}",
                code="checksum_mismatch", exit_code=1)
        extract_dir = tmp_dir / "extract"
        extract_dir.mkdir()
        _safe_extract(archive, extract_dir)
        root = _find_bundle_root(extract_dir)
        manifest, manifest_path = _validate_bundle(
            root, expected_version=expected_version)
        version = manifest["sdk_version"]
        manifest_sha = sdk_manifest.sha256_file(manifest_path)
        dest = cache / version
        meta_file = meta_dir / f"{version}.json"
        old_meta = _read_meta(meta_file)
        if dest.exists() and _looks_valid_bundle(dest):
            if old_meta and old_meta.get("sha256") == actual_sha:
                if not force:
                    return _result("sdk install", version, dest, actual_sha,
                                   True, manifest_sha)
            elif old_meta and old_meta.get("sha256") != actual_sha and not force:
                raise CliError(
                    f"SDK version {version} is already installed with a "
                    f"different checksum",
                    code="version_conflict", exit_code=1,
                    hint="pass --force to replace the installed version")
        staging = cache / f".new-{os.getpid()}-{int(os.urandom(4).hex(), 16)}"
        os.replace(str(root), str(staging))
        try:
            os.chmod(str(staging), 0o700)
        except OSError:
            pass
        if dest.exists():
            shutil.rmtree(dest)
        os.replace(str(staging), str(dest))
        staging = None
        meta = {
            "schema_version": 1,
            "version": version,
            "sdk_version": version,
            "sha256": actual_sha,
            "source": "url" if is_url else "local-bundle",
            "manifest_sha256": manifest_sha,
        }
        _write_meta(cache, version, meta)
        return _result("sdk install", version, dest, actual_sha, False,
                       manifest_sha)
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(tmp_dir, ignore_errors=True)


def use(version=None, *, unset=False, env=None):
    env = os.environ if env is None else env
    cache = _ensure_dir(cache_root(env))
    if unset:
        try:
            (cache / "current").unlink()
        except FileNotFoundError:
            pass
        return {"ok": True, "command": "sdk use", "unset": True,
                "active": None, "cache_dir": str(cache)}
    if not version:
        raise CliError("sdk use needs a version or --unset", code="usage",
                       exit_code=2)
    version = _check_version(version)
    dest = cache / version
    if not dest.is_dir():
        raise CliError(f"SDK version {version} is not installed",
                       code="sdk_not_installed", exit_code=1,
                       hint="run 'playos sdk install " + version + "'")
    if not _looks_valid_bundle(dest):
        raise CliError(f"installed SDK {version} is invalid or incomplete",
                       code="invalid_sdk_bundle", exit_code=1,
                       hint="reinstall with 'playos sdk install " + version + " --force'")
    _write_current(cache, version)
    meta = _read_meta(cache / "meta" / f"{version}.json") or {}
    return {
        "ok": True,
        "command": "sdk use",
        "active": version,
        "version": version,
        "cache_dir": str(dest),
        "sdk_root": str(dest / "sdk"),
        "sha256": meta.get("sha256"),
    }


def sdk_list(env=None):
    env = os.environ if env is None else env
    cache = cache_root(env)
    active = active_version(env)
    sdks = []
    if cache.is_dir():
        for entry in sorted(cache.iterdir(), key=lambda p: p.name):
            if not entry.is_dir() or entry.name.startswith(".") or entry.name == "meta":
                continue
            if not (entry / "sdk" / "bin" / "playos").is_file():
                continue
            meta = _read_meta(cache / "meta" / f"{entry.name}.json") or {}
            sdks.append({
                "version": entry.name,
                "path": str(entry),
                "sdk_root": str(entry / "sdk"),
                "sha256": meta.get("sha256"),
                "source": meta.get("source"),
                "manifest_sha256": meta.get("manifest_sha256"),
                "valid": _looks_valid_bundle(entry),
                "active": entry.name == active,
            })
    return {"ok": True, "command": "sdk list", "cache_dir": str(cache),
            "current": active, "sdks": sdks}


def update(target=None, *, url=None, sha256=None, channel="dev", force=False,
           env=None, platform_name=None, machine=None):
    env = os.environ if env is None else env
    channel_arg = channel
    sha_arg = sha256
    if target is None or str(target) == "":
        from . import lock as lock_mod
        lock_obj, _path, _errs = lock_mod.read_lock(Path.cwd())
        if isinstance(lock_obj, dict):
            lv = lock_obj.get("sdk_version")
            if isinstance(lv, str) and lv not in ("", "workspace"):
                target = lv
                if channel == "dev" and lock_obj.get("target_channel") in ("dev", "prod"):
                    channel_arg = lock_obj["target_channel"]
                if sha_arg is None and isinstance(lock_obj.get("sdk_sha256"), str):
                    sha_arg = lock_obj["sdk_sha256"]
        if target is None:
            target = active_version(env)
    if target is None:
        raise CliError(
            "sdk update needs a version, bundle path, active SDK or cwd lockfile",
            code="update_target_missing", exit_code=2)
    result = install(target, url=url, sha256=sha_arg, channel=channel_arg,
                     force=True, env=env, platform_name=platform_name,
                     machine=machine)
    result["command"] = "sdk update"
    result["active"] = active_version(env)
    return result
