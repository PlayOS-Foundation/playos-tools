# SPDX-License-Identifier: MIT
"""Verified emulator payload fetch/cache and resolution (Sprint 123)."""

import hashlib
import json
import os
import re
import shutil
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .errors import CliError
from .sdk_info import resolve_refdistro_dir

MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024
MAX_EXTRACT_BYTES = 4 * 1024 * 1024 * 1024
MAX_MEMBERS = 20000
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def cache_root(env=None):
    env = os.environ if env is None else env
    override = env.get("PLAYOS_EMULATOR_CACHE")
    if override:
        return Path(override).expanduser().resolve()
    xdg = env.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg).expanduser().resolve() / "playos" / "emulator"
    return Path.home() / ".cache" / "playos" / "emulator"


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _source_info(source):
    parsed = urllib.parse.urlparse(source)
    if not parsed.scheme:
        path = Path(source).expanduser()
        if not path.is_file():
            raise CliError(f"emulator archive not found: {source}",
                           code="source_missing", exit_code=1)
        return path.resolve().as_uri(), path.stat().st_size
    if parsed.scheme == "file":
        return source, None
    if parsed.scheme == "https":
        return source, None
    if parsed.scheme == "http" and parsed.hostname in LOOPBACK_HOSTS:
        return source, None
    raise CliError(
        f"unsupported emulator URL scheme: {parsed.scheme or '?'}",
        code="invalid_url", exit_code=2,
        hint="use https://, file://, a local archive path, or loopback http://127.0.0.1",
    )


def _download(source, dest):
    url, _known_size = _source_info(source)
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            length = resp.headers.get("Content-Length")
            if length:
                try:
                    if int(length) > MAX_DOWNLOAD_BYTES:
                        raise CliError(
                            "emulator archive exceeds the 2 GiB download limit",
                            code="download_too_large", exit_code=1)
                except ValueError:
                    pass
            total = 0
            with open(dest, "wb") as out:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_BYTES:
                        raise CliError(
                            "emulator archive exceeds the 2 GiB download limit",
                            code="download_too_large", exit_code=1)
                    out.write(chunk)
    except CliError:
        raise
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise CliError(f"failed to download emulator archive: {exc}",
                       code="download_failed", exit_code=1)
    return _sha256_file(dest), os.path.getsize(dest)


def _safe_extract(archive, dest):
    try:
        tf = tarfile.open(str(archive), "r:*")
    except (tarfile.TarError, OSError) as exc:
        raise CliError(f"invalid emulator archive: {exc}",
                       code="invalid_emulator_bundle", exit_code=1)
    with tf:
        try:
            members = tf.getmembers()
        except (tarfile.TarError, OSError) as exc:
            raise CliError(f"invalid emulator archive: {exc}",
                           code="invalid_emulator_bundle", exit_code=1)
        if len(members) > MAX_MEMBERS:
            raise CliError("emulator archive has too many entries",
                           code="invalid_emulator_bundle", exit_code=1)
        total = 0
        for member in members:
            name = member.name
            if (not name or name.startswith("/") or "\\" in name
                    or re.match(r"^[A-Za-z]:", name)):
                raise CliError(f"unsafe emulator archive path: {name}",
                               code="unsafe_path", exit_code=1)
            parts = [p for p in name.split("/") if p not in ("", ".")]
            if any(part == ".." for part in parts):
                raise CliError(f"unsafe emulator archive path: {name}",
                               code="unsafe_path", exit_code=1)
            if member.issym() or member.islnk():
                raise CliError(f"emulator archive contains a link: {name}",
                               code="unsafe_path", exit_code=1)
            if not (member.isdir() or member.isfile()):
                raise CliError(f"unsupported emulator archive entry: {name}",
                               code="unsafe_path", exit_code=1)
            total += member.size
            if total > MAX_EXTRACT_BYTES:
                raise CliError("emulator archive expands beyond 4 GiB",
                               code="invalid_emulator_bundle", exit_code=1)
        try:
            try:
                tf.extractall(str(dest), filter="data")
            except TypeError:
                tf.extractall(str(dest))
        except (tarfile.TarError, OSError, ValueError) as exc:
            raise CliError(f"failed to extract emulator archive: {exc}",
                           code="invalid_emulator_bundle", exit_code=1)


def _valid_payload(root):
    runner = root / "scripts" / "emulator-run.sh"
    bz = root / "output" / "emulator" / "images" / "bzImage"
    cpio = root / "output" / "emulator" / "images" / "rootfs.cpio"
    return (runner.is_file() and not runner.is_symlink()
            and bz.is_file() and not bz.is_symlink()
            and cpio.is_file() and not cpio.is_symlink())


def _payload_root(extract_dir):
    if _valid_payload(extract_dir):
        return extract_dir
    entries = list(extract_dir.iterdir())
    if len(entries) == 1 and entries[0].is_dir() and _valid_payload(entries[0]):
        return entries[0]
    raise CliError(
        "emulator archive lacks scripts/emulator-run.sh or "
        "output/emulator/images/{bzImage,rootfs.cpio}",
        code="invalid_emulator_bundle", exit_code=1,
    )


def _entry_valid(dest, sha256):
    try:
        meta = json.loads((dest / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return meta.get("sha256") == sha256 and _valid_payload(dest)


def _write_current(cache, version):
    tmp = cache / f".current.tmp.{os.getpid()}"
    tmp.write_text(version + "\n", encoding="utf-8")
    os.replace(str(tmp), str(cache / "current"))


def _derive_version(source, sha256, version):
    if version:
        if not VERSION_RE.match(version):
            raise CliError(f"invalid emulator payload version: {version}",
                           code="usage", exit_code=2)
        return version
    parsed = urllib.parse.urlparse(source)
    base = os.path.basename(parsed.path if parsed.scheme else source)
    base = re.sub(r"\.(?:tar\.xz|tar\.gz|tgz|tar)$", "", base)
    cleaned = re.sub(r"[^A-Za-z0-9._+-]", "-", base).strip("-")
    return cleaned[:64] or sha256[:12]


def _result(dest, version, sha256, cached):
    return {
        "ok": True,
        "command": "sdk fetch-emulator",
        "version": version,
        "sha256": sha256,
        "cached": bool(cached),
        "cache_dir": str(dest),
        "runner": str(dest / "scripts" / "emulator-run.sh"),
        "images_dir": str(dest / "output" / "emulator" / "images"),
    }


def fetch_emulator(source, sha256, *, version=None, force=False, env=None):
    env = os.environ if env is None else env
    if not isinstance(sha256, str) or not SHA256_RE.match(sha256):
        raise CliError("--sha256 must be 64 hex characters",
                       code="usage", exit_code=2)
    sha256 = sha256.lower()
    ver = _derive_version(source, sha256, version)
    cache = cache_root(env)
    cache.mkdir(parents=True, exist_ok=True)
    dest = cache / ver
    if _entry_valid(dest, sha256) and not force:
        _write_current(cache, ver)
        return _result(dest, ver, sha256, True)

    tmp_dir = Path(tempfile.mkdtemp(prefix=".fetch-", dir=str(cache)))
    staging = None
    try:
        archive = tmp_dir / "payload.tar"
        digest, _size = _download(source, archive)
        if digest != sha256:
            raise CliError(
                f"emulator archive checksum mismatch: expected {sha256}, got {digest}",
                code="checksum_mismatch", exit_code=1)
        extract_dir = tmp_dir / "extract"
        extract_dir.mkdir()
        _safe_extract(archive, extract_dir)
        root = _payload_root(extract_dir)
        staging = cache / f".new-{os.getpid()}-{int(time.time() * 1000)}"
        os.replace(str(root), str(staging))
        runner = staging / "scripts" / "emulator-run.sh"
        try:
            mode = runner.stat().st_mode
            os.chmod(str(runner), mode | 0o755)
        except OSError:
            pass
        if dest.exists():
            shutil.rmtree(dest)
        os.replace(str(staging), str(dest))
        staging = None
        meta = {
            "schema": 1,
            "version": ver,
            "sha256": sha256,
            "source": source,
            "runner": str(dest / "scripts" / "emulator-run.sh"),
            "images_dir": str(dest / "output" / "emulator" / "images"),
        }
        meta_tmp = dest / f".meta.tmp.{os.getpid()}"
        meta_tmp.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        os.replace(str(meta_tmp), str(dest / "meta.json"))
        _write_current(cache, ver)
        return _result(dest, ver, sha256, False)
    finally:
        if staging and staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(tmp_dir, ignore_errors=True)


def resolve_emulator_root(sdk_root, env=None):
    """Resolve the emulator payload root (runner + output/emulator)."""
    env = os.environ if env is None else env
    explicit = env.get("PLAYOS_EMULATOR_IMAGE")
    if explicit:
        root = Path(explicit).expanduser().resolve()
        if not (root / "scripts" / "emulator-run.sh").is_file():
            raise CliError(
                f"PLAYOS_EMULATOR_IMAGE has no scripts/emulator-run.sh: {root}",
                code="emulator_runner_missing", exit_code=1,
                hint="point PLAYOS_EMULATOR_IMAGE at an extracted emulator payload",
            )
        return root
    ref = env.get("PLAYOS_REFDISTRO")
    if ref:
        root = Path(ref).expanduser().resolve()
        if (root / "scripts" / "emulator-run.sh").is_file():
            return root
    cache = cache_root(env)
    try:
        current = (cache / "current").read_text(encoding="utf-8").strip()
    except OSError:
        current = ""
    if current and "/" not in current and "\\" not in current and current not in (".", ".."):
        candidate = cache / current
        if (candidate / "scripts" / "emulator-run.sh").is_file():
            return candidate
    clean_env = dict(env)
    clean_env.pop("PLAYOS_REFDISTRO", None)
    return resolve_refdistro_dir(sdk_root, clean_env)
