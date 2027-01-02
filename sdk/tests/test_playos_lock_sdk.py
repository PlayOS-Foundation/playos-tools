#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Sprint 128 host tests: lockfile, compatibility, SDK manager and host matrix."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

SDK_ROOT = Path(__file__).resolve().parents[1]
SDK_PY = SDK_ROOT / "py"
PLAYOS = SDK_ROOT / "bin" / "playos"
if str(SDK_PY) not in sys.path:
    sys.path.insert(0, str(SDK_PY))

from playos_cli import doctor, host, lock, sdk_info, sdk_manager, sdk_manifest  # noqa: E402
from playos_cli.errors import CliError  # noqa: E402

TEMPLATE_IDS = ["gl-wsi", "raylib-game", "raylib-2d-starter", "cpp-game", "sdl3-game", "vulkan-wsi", "rust-game", "zig-game", "raylib-recipe"]
COMMIT_KEYS = list(sdk_manifest.SOURCE_COMMIT_KEYS)
BUILD_SCRIPT = """#!/bin/sh
set -eu
mkdir -p "$2/bin"
printf '#!/bin/sh\\nexit 0\\n' > "$2/bin/game"
chmod +x "$2/bin/game"
"""


def run_cli(*args, env=None, cwd=None, timeout=60):
    e = os.environ.copy()
    for key in ("PLAYOS_SDK", "PLAYOS_TEMPLATES_DIR", "PLAYOS_REFDISTRO",
                "PLAYOS_EMULATOR_IMAGE", "PLAYOS_EMULATOR_CACHE",
                "PLAYOS_SDK_SHA256", "PLAYOS_SDK_BASE_URL", "DISPLAY",
                "WAYLAND_DISPLAY"):
        e.pop(key, None)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        e.update(env)
    return subprocess.run([sys.executable, str(PLAYOS), *args],
                          capture_output=True, text=True, env=e, cwd=cwd,
                          timeout=timeout)


def parse_json(proc):
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise AssertionError(
            f"not JSON: rc={proc.returncode} out={proc.stdout!r} err={proc.stderr!r}")


def make_project(base, name="proj", gid="com.example.locktest"):
    proj = Path(base) / name
    (proj / "assets").mkdir(parents=True, exist_ok=True)
    (proj / "assets" / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (proj / "CMakeLists.txt").write_text("# fake\n", encoding="utf-8")
    manifest = {
        "id": gid, "name": "Lock Test", "version": "1.0.0",
        "executable": "bin/game", "api_version": 1,
        "architecture": "x86_64", "graphics": "gles3",
        "description": "lock test", "icon": "assets/icon.png",
    }
    (proj / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n",
                                        encoding="utf-8")
    return proj


def make_bundle_fixture(base, version="0.3.52", api=(1, 9), lib="0.9.0",
                        variant="", archive=True):
    base = Path(base)
    top = f"playos-sdk-{version}-linux-x86_64"
    root = base / top
    if root.exists():
        shutil.rmtree(root)
    (root / "sdk" / "bin").mkdir(parents=True)
    (root / "sdk" / "include" / "playos").mkdir(parents=True)
    (root / "sdk" / "pkgconfig").mkdir(parents=True)
    (root / "sdk" / "frameworks" / "raylib").mkdir(parents=True)
    (root / "sdk" / "frameworks" / "sdl3").mkdir(parents=True)
    (root / "sdk" / "scripts").mkdir(parents=True)
    (root / "templates").mkdir(parents=True)
    for tpl in TEMPLATE_IDS:
        (root / "templates" / tpl).mkdir()
        (root / "templates" / tpl / "README.md").write_text(tpl + "\n")
    playos = root / "sdk" / "bin" / "playos"
    playos.write_text("#!/usr/bin/env python3\n")
    playos.chmod(0o755)
    (root / "sdk" / "include" / "playos" / "playos.h").write_text(
        f"#define PLAYOS_API_VERSION {api[0]}\n"
        f"#define PLAYOS_API_VERSION_MINOR {api[1]}\n")
    (root / "sdk" / "pkgconfig" / "playos.pc").write_text(
        f"Name: playos\nDescription: test\nVersion: {lib}\n"
        "Libs: -lplayos\nCflags: -I${includedir}\n")
    script = root / "sdk" / "scripts" / "build-device.sh"
    script.write_text(BUILD_SCRIPT)
    script.chmod(0o755)
    if variant:
        (root / "sdk" / "VARIANT.txt").write_text(variant + "\n")
    manifest = {
        "schema_version": 1,
        "sdk_version": version,
        "image_version": version,
        "image_channel": "dev",
        "playos_api_version": api[0],
        "playos_api_version_minor": api[1],
        "libplayos_version": lib,
        "platform": "linux-x86_64",
        "architecture": "x86_64",
        "kernel_version": "7.4",
        "mesa_version": "26.3.2",
        "raylib_version": "6.0.0",
        "sdl3_version": "3.4.20",
        "cglm_version": "0.9.7",
        "frameworks": ["raylib", "sdl3"],
        "templates": TEMPLATE_IDS,
        "source_commits": {key: "a" * 40 for key in COMMIT_KEYS},
        "inventory": {"file_count": 1, "total_bytes": 1,
                      "checksums_file": "checksums.sha256"},
    }
    mpath = root / "sdk-manifest.json"
    for _ in range(10):
        mpath.write_text(json.dumps(manifest, sort_keys=True,
                                    separators=(",", ":")))
        files = sdk_manifest.iter_regular_files(root)
        count = len(files)
        total = sum(p.stat().st_size for _, p in files)
        if (manifest["inventory"]["file_count"] == count
                and manifest["inventory"]["total_bytes"] == total):
            break
        manifest["inventory"]["file_count"] = count
        manifest["inventory"]["total_bytes"] = total
    else:
        raise AssertionError("fixture inventory did not converge")
    mpath.write_text(json.dumps(manifest, sort_keys=True,
                                separators=(",", ":")))
    files = sdk_manifest.iter_regular_files(root)
    (root / "checksums.sha256").write_text(
        "".join(f"{sdk_manifest.sha256_file(p)}  {rel}\n"
                for rel, p in files), encoding="utf-8")
    result = {"root": root, "manifest": manifest}
    if archive:
        archive_path = base / f"{top}.tar.xz"
        with tarfile.open(archive_path, "w:xz") as tf:
            tf.add(root, arcname=top)
        sidecar = Path(str(archive_path) + ".sha256")
        digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
        sidecar.write_text(f"{digest}  {archive_path.name}\n")
        result.update({"archive": archive_path, "sha256": digest,
                       "sidecar": sidecar})
    return result


class LockSchemaAndCompatTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_schema_pin_and_validation(self):
        self.assertEqual(lock.bundled_schema_sha256(), lock.SCHEMA_SHA256)
        spec_schema = (Path(__file__).resolve().parents[3] / "playos-spec"
                       / "schemas" / "playos-lock-v1.json")
        if spec_schema.is_file():
            self.assertEqual(lock.bundled_schema_bytes(),
                             spec_schema.read_bytes())
        good = {
            "schema_version": 1, "game_id": "com.example.game",
            "manifest_sha256": "a" * 64, "sdk_version": "0.3.52",
            "image_version": "0.3.52", "playos_api_version": 1,
            "playos_api_version_minor": 9, "libplayos_version": "0.9.0",
            "platform": "linux-x86_64", "architecture": "x86_64",
            "future_field": {"ignored": True},
        }
        self.assertEqual(lock.validate_lock(good), [])
        bad = dict(good, schema_version=2, playos_api_version=0,
                   platform="windows-x86_64", sdk_sha256="zz")
        codes = [e["code"] for e in lock.validate_lock(bad)]
        self.assertIn("lock_invalid", codes)
        self.assertIn("lock_platform_mismatch", codes)

    def _sdk(self, **overrides):
        s = {
            "sdk_version": "0.3.52", "image_version": "0.3.52",
            "playos_api_version": 1, "playos_api_version_minor": 9,
            "libplayos_version": "0.9.0", "platform": "linux-x86_64",
            "architecture": "x86_64", "manifest_present": True,
            "source": "bundle",
        }
        s.update(overrides)
        return s

    def _lock(self, manifest):
        return {
            "schema_version": 1, "game_id": manifest["id"],
            "manifest_sha256": lock.manifest_digest(manifest),
            "sdk_version": "0.3.52", "image_version": "0.3.52",
            "playos_api_version": 1, "playos_api_version_minor": 9,
            "libplayos_version": "0.9.0", "platform": "linux-x86_64",
            "architecture": "x86_64", "sdk_source": "bundle",
        }

    def test_pure_compatibility_matrix(self):
        manifest = json.loads((make_project(self.base) / "manifest.json").read_text())
        good_lock = self._lock(manifest)
        res = lock.check_compatibility(good_lock, self._sdk(), manifest)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["status"], "ok")
        res = lock.check_compatibility(None, self._sdk(), manifest)
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "missing")
        self.assertTrue(res["warnings"][0].startswith("lock_missing"))
        res = lock.check_compatibility(good_lock, self._sdk(playos_api_version_minor=8),
                                       manifest)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"][0]["code"], "lock_api_mismatch")
        res = lock.check_compatibility(good_lock, self._sdk(playos_api_version_minor=10),
                                       manifest)
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "warning")
        self.assertIn("lock_sdk_newer_minor", res["warnings"][0])
        res = lock.check_compatibility(good_lock, self._sdk(sdk_version="0.3.53",
                                                            image_version="0.3.53"),
                                       manifest)
        self.assertEqual({e["code"] for e in res["errors"]}, {"lock_sdk_mismatch"})
        res = lock.check_compatibility(good_lock, self._sdk(libplayos_version="0.10.0"),
                                       manifest)
        self.assertEqual(res["errors"][0]["code"], "lock_sdk_mismatch")
        res = lock.check_compatibility(good_lock, self._sdk(architecture="aarch64"),
                                       manifest)
        self.assertEqual(res["errors"][0]["code"], "lock_platform_mismatch")
        changed = dict(manifest, description="changed")
        res = lock.check_compatibility(good_lock, self._sdk(), changed)
        self.assertEqual(res["errors"][0]["code"], "lock_manifest_mismatch")
        other = dict(manifest, id="com.example.other")
        res = lock.check_compatibility(good_lock, self._sdk(), other)
        self.assertIn("lock_game_mismatch", [e["code"] for e in res["errors"]])
        workspace = dict(good_lock, sdk_version="workspace",
                         image_version="workspace")
        res = lock.check_compatibility(
            workspace, self._sdk(sdk_version=None, image_version=None,
                                 manifest_present=False, source="workspace"),
            manifest)
        self.assertTrue(res["ok"])

    def test_new_writes_lock_validate_and_update(self):
        env = {"XDG_CACHE_HOME": str(self.base / "cache")}
        dest = self.base / "new-game"
        r = run_cli("new", "raylib-2d-starter", str(dest), "--id",
                    "com.example.newgame", "--json", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = parse_json(r)
        self.assertTrue(payload["lock_path"].endswith("playos.lock.json"))
        lock_path = dest / "playos.lock.json"
        self.assertTrue(lock_path.is_file())
        obj = json.loads(lock_path.read_text())
        self.assertEqual(obj["game_id"], "com.example.newgame")
        self.assertEqual(obj["sdk_version"], "workspace")
        self.assertEqual(obj["playos_api_version"], 1)
        self.assertNotIn(str(dest), lock_path.read_text())
        self.assertEqual(lock.validate_lock(obj), [])
        r = run_cli("validate", str(dest), "--json", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(parse_json(r)["ok"])
        # manifest change requires explicit lock update
        mpath = dest / "manifest.json"
        m = json.loads(mpath.read_text())
        m["description"] = "updated"
        mpath.write_text(json.dumps(m, indent=2) + "\n")
        r = run_cli("validate", str(dest), "--json", env=env)
        self.assertEqual(r.returncode, 1)
        d = parse_json(r)
        self.assertEqual(d["errors"][0]["code"], "lock_manifest_mismatch")
        # unknown keys survive lock update
        obj = json.loads(lock_path.read_text())
        obj["future_metadata"] = {"keep": True}
        lock_path.write_text(json.dumps(obj, indent=2) + "\n")
        r = run_cli("lock", "update", str(dest), "--json", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = parse_json(r)
        self.assertTrue(d["changed"])
        self.assertEqual(json.loads(lock_path.read_text())["future_metadata"],
                         {"keep": True})
        r = run_cli("validate", str(dest), "--json", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run_cli("lock", "update", str(dest), "--json", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(parse_json(r)["changed"])

    def test_legacy_project_warns_and_build_locks(self):
        fixture = make_bundle_fixture(self.base)
        proj = make_project(self.base)
        env = {"XDG_CACHE_HOME": str(self.base / "cache")}
        r = run_cli("validate", str(proj), "--json", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = parse_json(r)
        self.assertTrue(d["ok"])
        self.assertTrue(any("lock_missing" in w for w in d["warnings"]))
        r = run_cli("lock", "update", str(proj), "--json",
                    env=dict(env, PLAYOS_SDK=str(fixture["root"] / "sdk")))
        self.assertEqual(r.returncode, 0, r.stderr)
        d = parse_json(r)
        lk = d["lock"]
        self.assertEqual(lk["sdk_version"], "0.3.52")
        self.assertEqual(lk["playos_api_version"], 1)
        self.assertEqual(lk["playos_api_version_minor"], 9)
        self.assertEqual(lk["sdk_source"], "bundle")
        self.assertEqual(lk["target_channel"], "dev")
        # build records sdk/lock metadata
        r = run_cli("build", str(proj), "--profile", "device", "--json",
                    env=dict(env, PLAYOS_SDK=str(fixture["root"] / "sdk")))
        self.assertEqual(r.returncode, 0, r.stderr)
        d = parse_json(r)
        self.assertEqual(d["sdk"]["sdk_version"], "0.3.52")
        self.assertTrue(d["sdk"]["manifest_present"])
        self.assertTrue(d["sdk"]["manifest_sha256"])
        self.assertTrue(d["lock"]["present"])
        self.assertEqual(d["lock"]["status"], "ok")
        # incompatible lock fails validate/build/test/doctor with stable codes
        lock_path = proj / "playos.lock.json"
        bad = json.loads(lock_path.read_text())
        bad["playos_api_version_minor"] = 99
        lock_path.write_text(json.dumps(bad, indent=2) + "\n")
        bad_env = dict(env, PLAYOS_SDK=str(fixture["root"] / "sdk"))
        r = run_cli("validate", str(proj), "--json", env=bad_env)
        self.assertEqual(r.returncode, 1)
        d = parse_json(r)
        self.assertIn("lock_api_mismatch",
                      [e["code"] for e in d["errors"]])
        r = run_cli("build", str(proj), "--profile", "device", "--json",
                    env=bad_env)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(parse_json(r)["error"]["code"], "lock_api_mismatch")
        r = run_cli("test", str(proj), "--json", env=bad_env)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(parse_json(r)["error"]["code"], "lock_api_mismatch")
        res = lock.check_project(proj, sdk_root=fixture["root"] / "sdk", env=env)
        self.assertEqual(res["errors"][0]["code"], "lock_api_mismatch")
        # doctor --project reports the failed lock
        r = run_cli("doctor", "--project", str(proj), "--json",
                    env=dict(env, PLAYOS_SDK=str(fixture["root"] / "sdk")))
        self.assertEqual(r.returncode, 1)
        d = parse_json(r)
        checks = {c["name"]: c for c in d["checks"]}
        self.assertFalse(checks["project_lock"]["ok"])

    def test_doctor_project_lock_missing_is_optional(self):
        proj = make_project(self.base)
        res = doctor.run(sdk_root=SDK_ROOT, project=str(proj), env={},
                         which=lambda name: None)
        checks = {c["name"]: c for c in res["checks"]}
        self.assertTrue(checks["project_lock"]["ok"])
        self.assertFalse(checks["project_lock"]["required"])
        self.assertIn("lock", checks["project_lock"]["detail"])


class SdkManagerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.cache = self.base / "xdg-cache"
        self.env = {"XDG_CACHE_HOME": str(self.cache)}
        self.fixture = make_bundle_fixture(self.base)

    def tearDown(self):
        self.tmp.cleanup()

    def test_install_use_list_resolve_and_unset(self):
        r = run_cli("sdk", "install", str(self.fixture["archive"]),
                    "--sha256", self.fixture["sha256"], "--json", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = parse_json(r)
        self.assertTrue(d["ok"])
        self.assertEqual(d["command"], "sdk install")
        self.assertEqual(d["version"], "0.3.52")
        self.assertEqual(d["status"], "installed")
        self.assertFalse(d["cached"])
        self.assertTrue((Path(d["cache_dir"]) / "sdk-manifest.json").is_file())
        self.assertTrue((Path(d["sdk_root"]) / "bin" / "playos").is_file())
        r = run_cli("sdk", "list", "--json", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        lst = parse_json(r)
        self.assertEqual(lst["current"], None)
        self.assertEqual(len(lst["sdks"]), 1)
        self.assertFalse(lst["sdks"][0]["active"])
        self.assertTrue(lst["sdks"][0]["valid"])
        # reinstall same archive is unchanged
        r = run_cli("sdk", "install", str(self.fixture["archive"]),
                    "--sha256", self.fixture["sha256"], "--json", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = parse_json(r)
        self.assertTrue(d["cached"])
        self.assertEqual(d["status"], "unchanged")
        # activate and verify root resolution
        r = run_cli("sdk", "use", "0.3.52", "--json", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(parse_json(r)["active"], "0.3.52")
        root, source = sdk_info.resolve_sdk_root(self.env)
        self.assertEqual(source, "sdk_manager")
        self.assertEqual(root, (self.cache / "playos" / "sdk" / "0.3.52" / "sdk").resolve())
        r = run_cli("sdk", "info", "--json", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        info = parse_json(r)
        self.assertEqual(info["sdk_root_source"], "sdk_manager")
        self.assertEqual(info["manifest"]["sdk_version"], "0.3.52")
        # PLAYOS_SDK overrides active cache
        fixture_sdk = self.fixture["root"] / "sdk"
        root2, source2 = sdk_info.resolve_sdk_root(
            dict(self.env, PLAYOS_SDK=str(fixture_sdk)))
        self.assertEqual(source2, "PLAYOS_SDK")
        self.assertEqual(root2, fixture_sdk.resolve())
        r = run_cli("sdk", "use", "--unset", "--json", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(sdk_info.resolve_sdk_root(self.env)[0].name
                          if sdk_info.resolve_sdk_root(self.env)[1] == "sdk_manager"
                          else None)
        _, source3 = sdk_info.resolve_sdk_root(self.env)
        self.assertEqual(source3, "launcher")

    def test_version_conflict_and_force(self):
        self.assertEqual(run_cli("sdk", "install", str(self.fixture["archive"]),
                                 "--sha256", self.fixture["sha256"],
                                 "--json", env=self.env).returncode, 0)
        other = make_bundle_fixture(self.base / "v2", variant="second-build")
        r = run_cli("sdk", "install", str(other["archive"]),
                    "--sha256", other["sha256"], "--json", env=self.env)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(parse_json(r)["error"]["code"], "version_conflict")
        r = run_cli("sdk", "install", str(other["archive"]),
                    "--sha256", other["sha256"], "--force", "--json",
                    env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = parse_json(r)
        self.assertEqual(d["sha256"], other["sha256"])
        self.assertTrue((Path(d["sdk_root"]) / "VARIANT.txt").is_file())

    def test_install_rejects_bad_sha_url_paths_and_hosts(self):
        r = run_cli("sdk", "install", str(self.fixture["archive"]),
                    "--sha256", "0" * 64, "--json", env=self.env)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(parse_json(r)["error"]["code"], "checksum_mismatch")
        # missing sidecar and no --sha256
        archive = self.base / "nosidecar.tar.xz"
        shutil.copyfile(self.fixture["archive"], archive)
        r = run_cli("sdk", "install", str(archive), "--json", env=self.env)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(parse_json(r)["error"]["code"], "checksum_required")
        r = run_cli("sdk", "install", "ftp://example.com/sdk.tar.xz",
                    "--sha256", "0" * 64, "--json", env=self.env)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(parse_json(r)["error"]["code"], "invalid_url")
        unsafe = self.base / "unsafe.tar.xz"
        with tarfile.open(unsafe, "w:xz") as tf:
            info = tarfile.TarInfo("../evil.txt")
            data = b"x"
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        sha = hashlib.sha256(unsafe.read_bytes()).hexdigest()
        r = run_cli("sdk", "install", str(unsafe), "--sha256", sha, "--json",
                    env=self.env)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(parse_json(r)["error"]["code"], "unsafe_path")
        with self.assertRaises(CliError) as cm:
            sdk_manager.install(self.fixture["archive"],
                                sha256=self.fixture["sha256"], env=self.env,
                                platform_name="win32", machine="AMD64")
        self.assertEqual(cm.exception.code, "unsupported_host")
        with self.assertRaises(CliError) as cm:
            sdk_manager.install(self.fixture["archive"],
                                sha256=self.fixture["sha256"], env=self.env,
                                platform_name="darwin", machine="arm64")
        self.assertEqual(cm.exception.code, "unsupported_host")

    def test_install_version_mismatch_and_missing_bundle(self):
        other = make_bundle_fixture(self.base / "v53", version="0.3.53")
        r = run_cli("sdk", "install", "0.3.52", "--url",
                    other["archive"].as_uri(), "--sha256", other["sha256"],
                    "--json", env=self.env)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(parse_json(r)["error"]["code"], "version_mismatch")
        empty = self.base / "empty.tar.xz"
        with tarfile.open(empty, "w:xz") as tf:
            tf.add(self.base / "v53" / "playos-sdk-0.3.53-linux-x86_64" / "sdk",
                   arcname="some/sdk")
        sha = hashlib.sha256(empty.read_bytes()).hexdigest()
        r = run_cli("sdk", "install", str(empty), "--sha256", sha, "--json",
                    env=self.env)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(parse_json(r)["error"]["code"], "invalid_sdk_bundle")

    def test_update_from_lock_and_active_preserved(self):
        self.assertEqual(run_cli("sdk", "install", str(self.fixture["archive"]),
                                 "--sha256", self.fixture["sha256"],
                                 "--json", env=self.env).returncode, 0)
        self.assertEqual(run_cli("sdk", "use", "0.3.52", "--json",
                                 env=self.env).returncode, 0)
        proj = make_project(self.base)
        lk = {
            "schema_version": 1, "game_id": "com.example.locktest",
            "manifest_sha256": "a" * 64, "sdk_version": "0.3.52",
            "image_version": "0.3.52", "playos_api_version": 1,
            "playos_api_version_minor": 9, "libplayos_version": "0.9.0",
            "platform": "linux-x86_64", "architecture": "x86_64",
            "target_channel": "dev",
        }
        (proj / "playos.lock.json").write_text(json.dumps(lk, indent=2) + "\n")
        r = run_cli("sdk", "update", "--url", self.fixture["archive"].as_uri(),
                    "--sha256", self.fixture["sha256"], "--json",
                    env=self.env, cwd=proj)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = parse_json(r)
        self.assertEqual(d["command"], "sdk update")
        self.assertEqual(d["version"], "0.3.52")
        self.assertEqual(d["active"], "0.3.52")

    def test_doctor_checksum_pass_for_installed_bundle(self):
        self.assertEqual(run_cli("sdk", "install", str(self.fixture["archive"]),
                                 "--sha256", self.fixture["sha256"],
                                 "--json", env=self.env).returncode, 0)
        root = self.cache / "playos" / "sdk" / "0.3.52" / "sdk"
        r = run_cli("doctor", "--verify-checksums", "--json",
                    env=dict(self.env, PLAYOS_SDK=str(root)))
        d = parse_json(r)
        checks = {c["name"]: c for c in d["checks"]}
        # fixture lacks the real toolchain/lib dirs, but manifest+checksums pass
        self.assertTrue(checks["sdk_manifest"]["ok"])
        self.assertTrue(checks["sdk_manifest_checksums"]["ok"])


class HostMatrixTest(unittest.TestCase):
    def test_host_detection_matrix(self):
        linux = host.detect("linux", "x86_64", env={})
        self.assertTrue(linux["ok"])
        self.assertFalse(linux["wsl"])
        wsl = host.detect("linux", "x86_64", env={"WSL_DISTRO_NAME": "Ubuntu"})
        self.assertTrue(wsl["ok"])
        self.assertTrue(wsl["wsl"])
        for plat, arch in (("win32", "AMD64"), ("darwin", "arm64"),
                           ("darwin", "x86_64"), ("linux", "aarch64")):
            info = host.detect(plat, arch, env={})
            self.assertFalse(info["ok"], (plat, arch))
            self.assertTrue(info["guidance"])
            with self.assertRaises(CliError) as cm:
                host.require_supported(plat, arch, env={})
            self.assertEqual(cm.exception.code, "unsupported_host")
        res = doctor.run(sdk_root=SDK_ROOT, env={},
                         which=lambda name: None,
                         host_platform=("win32", "AMD64"))
        checks = {c["name"]: c for c in res["checks"]}
        self.assertFalse(checks["host_platform"]["ok"])
        self.assertTrue(checks["host_platform"]["required"])
        self.assertIn("WSL2", checks["host_platform"]["detail"])


if __name__ == "__main__":
    unittest.main()
