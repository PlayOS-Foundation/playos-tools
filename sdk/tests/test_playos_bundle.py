#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for the standalone SDK bundle manifest / CLI support (Sprint 92).

Stdlib only; no exported SDK or workspace required:
    python3 -m unittest discover -s sdk/tests -v
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SDK = Path(__file__).resolve().parents[1]
PLAYOS = SDK / "bin" / "playos"
TEMPLATES_DIR = SDK.parent / "templates"
sys.path.insert(0, str(SDK / "py"))

from playos_cli import doctor, sdk_info, sdk_manifest  # noqa: E402

SOURCE_COMMITS = {
    key: f"{i + 1:040x}" for i, key in enumerate(sdk_manifest.SOURCE_COMMIT_KEYS)
}


def base_manifest(**overrides):
    m = {
        "schema_version": 1,
        "sdk_version": "0.3.50",
        "image_version": "0.3.50",
        "image_channel": "prod",
        "playos_api_version": 1,
        "playos_api_version_minor": 7,
        "libplayos_version": "0.7.0",
        "platform": "linux-x86_64",
        "architecture": "x86_64",
        "kernel_version": "7.4",
        "mesa_version": "26.3.2",
        "raylib_version": "6.0.0",
        "sdl3_version": "3.4.20",
        "cglm_version": "0.9.7",
        "frameworks": ["raylib", "sdl3"],
        "templates": ["gl-wsi", "raylib-game", "raylib-2d-starter", "raylib-recipe", "cpp-game", "sdl3-game", "vulkan-wsi", "rust-game", "zig-game"],
        "source_commits": dict(SOURCE_COMMITS),
        "inventory": {"file_count": 1, "total_bytes": 1,
                      "checksums_file": "checksums.sha256"},
    }
    m.update(overrides)
    return m


def make_fake_sdk(root):
    sdk = Path(root) / "bundle" / "sdk"
    (sdk / "toolchain" / "bin").mkdir(parents=True)
    gcc = sdk / "toolchain" / "bin" / "x86_64-buildroot-linux-musl-gcc"
    gcc.write_text("#!/bin/sh\n")
    gcc.chmod(0o755)
    (sdk / "pkgconfig").mkdir(parents=True)
    (sdk / "pkgconfig" / "playos.pc").write_text(
        "Name: playos\nVersion: 0.7.0\n", encoding="utf-8")
    (sdk / "include" / "playos").mkdir(parents=True)
    (sdk / "include" / "playos" / "playos.h").write_text(
        "#define PLAYOS_API_VERSION 1\n#define PLAYOS_API_VERSION_MINOR 7\n",
        encoding="utf-8")
    (sdk / "desktop" / "install" / "lib").mkdir(parents=True)
    (sdk / "desktop" / "install" / "lib" / "libplayos.so").write_text("")
    (sdk / "frameworks" / "raylib").mkdir(parents=True)
    (sdk / "frameworks" / "sdl3").mkdir(parents=True)
    shutil.copytree(str(TEMPLATES_DIR), str(Path(root) / "bundle" / "templates"))
    return sdk


def write_checksums(bundle):
    bundle = Path(bundle)
    lines = []
    for rel, path in sdk_manifest.iter_regular_files(bundle):
        digest = sdk_manifest.sha256_file(path)
        lines.append(f"{digest}  {rel}")
    (bundle / "checksums.sha256").write_text("\n".join(lines) + "\n",
                                              encoding="utf-8")


def finalize_manifest(bundle, manifest):
    bundle = Path(bundle)
    path = bundle / "sdk-manifest.json"
    manifest = json.loads(json.dumps(manifest))
    manifest["inventory"] = {"file_count": 1, "total_bytes": 1,
                             "checksums_file": "checksums.sha256"}
    for _ in range(6):
        path.write_bytes(sdk_manifest.canonical_json(manifest))
        count, total = sdk_manifest.bundle_inventory(bundle)
        if (manifest["inventory"]["file_count"] == count
                and manifest["inventory"]["total_bytes"] == total):
            break
        manifest["inventory"]["file_count"] = count
        manifest["inventory"]["total_bytes"] = total
    path.write_bytes(sdk_manifest.canonical_json(manifest))
    write_checksums(bundle)
    return manifest


def make_bundle(tmp, manifest_overrides=None, *, write_manifest=True,
                write_checksums_file=True):
    sdk = make_fake_sdk(tmp)
    bundle = sdk.parent
    manifest = base_manifest(**(manifest_overrides or {}))
    finalize_manifest(bundle, manifest)
    if not write_manifest:
        (bundle / "sdk-manifest.json").unlink()
    if not write_checksums_file:
        (bundle / "checksums.sha256").unlink()
    return bundle, sdk, manifest


def stub_bin(tmp):
    bindir = Path(tmp) / "stub-bin"
    bindir.mkdir(exist_ok=True)
    for name in ("cmake", "pkg-config", "meson", "ninja", "wayland-scanner",
                 "glslangValidator", "cc"):
        p = bindir / name
        p.write_text("#!/bin/sh\nexit 0\n")
        p.chmod(0o755)
    return bindir


def run_cli_python(*args, env=None):
    e = os.environ.copy()
    for key in ("PLAYOS_SDK", "PLAYOS_TEMPLATES_DIR", "PLAYOS_SAMPLES_DIR",
                "PLAYOS_REFDISTRO", "PLAYOS_DEV_KEY"):
        e.pop(key, None)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        e.update(env)
    return subprocess.run([sys.executable, str(PLAYOS), *args],
                          capture_output=True, text=True, env=e)


class TestManifestSchema(unittest.TestCase):
    def test_schema_pin_and_equality(self):
        self.assertEqual(sdk_manifest.bundled_schema_sha256(),
                         sdk_manifest.SCHEMA_SHA256)
        spec_schema = (SDK.parent.parent / "playos-spec" / "schemas" /
                       "sdk-manifest-v1.json")
        if spec_schema.is_file():
            self.assertEqual(sdk_manifest.bundled_schema_bytes(),
                             spec_schema.read_bytes())
        schema = sdk_manifest.load_schema()
        self.assertEqual(schema["properties"]["platform"]["const"],
                         "linux-x86_64")

    def test_valid_manifest(self):
        self.assertEqual(sdk_manifest.validate_manifest(base_manifest()), [])

    def test_invalid_fields(self):
        cases = []
        m = base_manifest()
        del m["mesa_version"]
        cases.append((m, "mesa_version"))
        cases.append((base_manifest(extra="x"), "unexpected"))
        cases.append((base_manifest(sdk_version="dev", image_version="dev"),
                      "sdk_version"))
        cases.append((base_manifest(sdk_version="0.3.51"), "image_version"))
        cases.append((base_manifest(image_channel="beta"), "image_channel"))
        cases.append((base_manifest(playos_api_version=0), "playos_api_version"))
        cases.append((base_manifest(playos_api_version_minor=-1),
                      "playos_api_version_minor"))
        cases.append((base_manifest(platform="linux-arm64"), "platform"))
        cases.append((base_manifest(architecture="aarch64"), "architecture"))
        cases.append((base_manifest(libplayos_version=""), "libplayos_version"))
        cases.append((base_manifest(frameworks=["raylib", "raylib"]),
                      "frameworks"))
        cases.append((base_manifest(frameworks=["godot"]), "frameworks"))
        cases.append((base_manifest(templates=[]), "templates"))
        cases.append((base_manifest(templates=["gl-wsi", "gl-wsi"]),
                      "templates"))
        sc = dict(SOURCE_COMMITS)
        del sc["buildroot"]
        cases.append((base_manifest(source_commits=sc), "source_commits"))
        sc = dict(SOURCE_COMMITS)
        sc["spec"] = "ABCDEF"
        cases.append((base_manifest(source_commits=sc), "source_commits.spec"))
        cases.append((base_manifest(inventory={
            "file_count": 0, "total_bytes": 1,
            "checksums_file": "checksums.sha256"}), "inventory.file_count"))
        cases.append((base_manifest(inventory={
            "file_count": 1, "total_bytes": 1,
            "checksums_file": "other.sha256"}), "inventory.checksums_file"))
        for manifest, fragment in cases:
            errors = sdk_manifest.validate_manifest(manifest)
            self.assertTrue(errors, fragment)
            joined = " ".join(e["message"] + " " + str(e["field"])
                              for e in errors)
            self.assertIn(fragment, joined, manifest)

    def test_find_and_load_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, manifest = make_bundle(tmp)
            path, searched = sdk_manifest.find_manifest(sdk)
            self.assertEqual(path, bundle / "sdk-manifest.json")
            self.assertTrue(searched)
            info = sdk_manifest.load_bundle_manifest(sdk)
            self.assertTrue(info["manifest_valid"])
            self.assertEqual(info["manifest"]["sdk_version"], "0.3.50")
            # also works when PLAYOS_SDK points at the bundle root
            path, _ = sdk_manifest.find_manifest(bundle)
            self.assertEqual(path, bundle / "sdk-manifest.json")
        with tempfile.TemporaryDirectory() as tmp:
            sdk = Path(tmp) / "sdk"
            sdk.mkdir()
            info = sdk_manifest.load_bundle_manifest(sdk)
            self.assertIsNone(info["manifest"])
            self.assertIsNone(info["manifest_path"])
            self.assertIsNone(info["manifest_valid"])
            self.assertEqual(info["manifest_errors"], [])
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, _ = make_bundle(tmp)
            (bundle / "sdk-manifest.json").write_text("{bad", encoding="utf-8")
            info = sdk_manifest.load_bundle_manifest(sdk)
            self.assertFalse(info["manifest_valid"])
            self.assertTrue(info["manifest_errors"])


class TestSdkInfoAndDoctor(unittest.TestCase):
    def test_sdk_info_cli_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, _ = make_bundle(tmp)
            r = run_cli_python("sdk", "info", "--json",
                               env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(Path(payload["manifest_path"]).resolve(),
                             (bundle / "sdk-manifest.json").resolve())
            self.assertTrue(payload["manifest_valid"])
            self.assertEqual(payload["manifest"]["sdk_version"], "0.3.50")
            r = run_cli_python("sdk", "info",
                               env={"PLAYOS_SDK": str(sdk)})
            self.assertIn("manifest:", r.stdout)
            self.assertIn("sdk 0.3.50", r.stdout)
        with tempfile.TemporaryDirectory() as tmp:
            sdk = Path(tmp) / "sdk"
            sdk.mkdir()
            r = run_cli_python("sdk", "info", "--json",
                               env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 0)
            payload = json.loads(r.stdout)
            self.assertIsNone(payload["manifest"])
            self.assertIsNone(payload["manifest_valid"])

    def _doctor_env(self, tmp):
        return {"PATH": str(stub_bin(tmp)), "HOME": str(Path(tmp) / "home")}

    def test_doctor_valid_bundle_and_checksums(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, _ = make_bundle(tmp)
            res = doctor.run(sdk_root=sdk, env=self._doctor_env(tmp),
                             verify_checksums=True)
            self.assertTrue(res["ok"], res["checks"])
            checks = {c["name"]: c for c in res["checks"]}
            self.assertTrue(checks["sdk_manifest"]["ok"])
            self.assertTrue(checks["sdk_manifest_checksums"]["ok"])
            self.assertIn("sdk 0.3.50", checks["sdk_manifest"]["detail"])

    def test_doctor_missing_corrupt_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, _ = make_bundle(tmp, write_manifest=False)
            res = doctor.run(sdk_root=sdk, env=self._doctor_env(tmp))
            self.assertTrue(res["ok"], res["checks"])  # informational only
            checks = {c["name"]: c for c in res["checks"]}
            self.assertFalse(checks["sdk_manifest"]["ok"])
            self.assertFalse(checks["sdk_manifest"]["required"])
            res = doctor.run(sdk_root=sdk, env=self._doctor_env(tmp),
                             verify_checksums=True)
            self.assertFalse(res["ok"])
            checks = {c["name"]: c for c in res["checks"]}
            self.assertFalse(checks["sdk_manifest_checksums"]["ok"])
            self.assertTrue(checks["sdk_manifest_checksums"]["required"])
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, _ = make_bundle(tmp)
            (bundle / "sdk-manifest.json").write_text("{bad", encoding="utf-8")
            res = doctor.run(sdk_root=sdk, env=self._doctor_env(tmp))
            self.assertFalse(res["ok"])
            checks = {c["name"]: c for c in res["checks"]}
            self.assertFalse(checks["sdk_manifest"]["ok"])
            self.assertTrue(checks["sdk_manifest"]["required"])

    def test_doctor_manifest_mismatches(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, _ = make_bundle(tmp)
            bundle_obj = json.loads((bundle / "sdk-manifest.json").read_text())
            sdk_pc = sdk / "pkgconfig" / "playos.pc"
            sdk_pc.write_text("Name: playos\nVersion: 9.9.9\n", encoding="utf-8")
            # updating the file also changes inventory; rebuild checksums/manifest
            finalize_manifest(bundle, bundle_obj)
            res = doctor.run(sdk_root=sdk, env=self._doctor_env(tmp))
            self.assertFalse(res["ok"])
            checks = {c["name"]: c for c in res["checks"]}
            self.assertIn("libplayos_version", checks["sdk_manifest"]["detail"])
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, _ = make_bundle(tmp)
            obj = json.loads((bundle / "sdk-manifest.json").read_text())
            obj["playos_api_version"] = 2
            finalize_manifest(bundle, obj)
            res = doctor.run(sdk_root=sdk, env=self._doctor_env(tmp))
            self.assertFalse(res["ok"])
            checks = {c["name"]: c for c in res["checks"]}
            self.assertIn("playos_api_version", checks["sdk_manifest"]["detail"])
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, _ = make_bundle(tmp)
            obj = json.loads((bundle / "sdk-manifest.json").read_text())
            obj["templates"] = ["gl-wsi"]
            finalize_manifest(bundle, obj)
            res = doctor.run(sdk_root=sdk, env=self._doctor_env(tmp))
            checks = {c["name"]: c for c in res["checks"]}
            self.assertIn("templates", checks["sdk_manifest"]["detail"])
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, _ = make_bundle(tmp)
            obj = json.loads((bundle / "sdk-manifest.json").read_text())
            obj["frameworks"] = ["raylib"]
            finalize_manifest(bundle, obj)
            res = doctor.run(sdk_root=sdk, env=self._doctor_env(tmp))
            checks = {c["name"]: c for c in res["checks"]}
            self.assertIn("frameworks", checks["sdk_manifest"]["detail"])
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, _ = make_bundle(tmp)
            obj = json.loads((bundle / "sdk-manifest.json").read_text())
            obj["inventory"]["file_count"] += 5
            (bundle / "sdk-manifest.json").write_bytes(
                sdk_manifest.canonical_json(obj))
            write_checksums(bundle)
            res = doctor.run(sdk_root=sdk, env=self._doctor_env(tmp))
            checks = {c["name"]: c for c in res["checks"]}
            self.assertIn("file_count", checks["sdk_manifest"]["detail"])

    def test_checksum_failures_and_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, _ = make_bundle(tmp)
            env = self._doctor_env(tmp)
            # tamper a file -> hash mismatch
            (sdk / "pkgconfig" / "playos.pc").write_text("tampered")
            res = doctor.run(sdk_root=sdk, env=env, verify_checksums=True)
            checks = {c["name"]: c for c in res["checks"]}
            self.assertFalse(checks["sdk_manifest_checksums"]["ok"])
            self.assertIn("checksum_mismatch", checks["sdk_manifest_checksums"]["detail"])
            # CLI error envelope/exit
            r = run_cli_python("doctor", "--verify-checksums", "--json", env={
                "PLAYOS_SDK": str(sdk), "PATH": env["PATH"],
                "HOME": env["HOME"]})
            self.assertEqual(r.returncode, 1)
            payload = json.loads(r.stdout)
            self.assertFalse(payload["ok"])
            names = {c["name"]: c for c in payload["checks"]}
            self.assertFalse(names["sdk_manifest_checksums"]["ok"])
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, _ = make_bundle(tmp)
            env = self._doctor_env(tmp)
            # extra unlisted file
            (sdk / "extra.txt").write_text("x")
            res = doctor.run(sdk_root=sdk, env=env, verify_checksums=True)
            checks = {c["name"]: c for c in res["checks"]}
            self.assertIn("checksum_unlisted_file",
                          checks["sdk_manifest_checksums"]["detail"])
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, _ = make_bundle(tmp)
            env = self._doctor_env(tmp)
            # missing listed file (checksums no longer match)
            (sdk / "pkgconfig" / "playos.pc").unlink()
            res = doctor.run(sdk_root=sdk, env=env, verify_checksums=True)
            checks = {c["name"]: c for c in res["checks"]}
            self.assertFalse(checks["sdk_manifest_checksums"]["ok"])
            self.assertIn("checksum_missing_file",
                          checks["sdk_manifest_checksums"]["detail"])
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, manifest = make_bundle(tmp)
            # unsafe/malformed checksums lines rejected
            (bundle / "checksums.sha256").write_text(
                "0" * 64 + "  ../evil\nbad line\n", encoding="utf-8")
            errs = sdk_manifest.verify_checksums(manifest, bundle)
            codes = [e["code"] for e in errs]
            self.assertIn("checksums_invalid", codes)

    def test_cli_doctor_valid_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle, sdk, _ = make_bundle(tmp)
            env = self._doctor_env(tmp)
            r = run_cli_python("doctor", "--verify-checksums", "--json", env={
                "PLAYOS_SDK": str(sdk), "PATH": env["PATH"],
                "HOME": env["HOME"]})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["ok"])
            names = {c["name"]: c for c in payload["checks"]}
            self.assertTrue(names["sdk_manifest"]["ok"])
            self.assertTrue(names["sdk_manifest_checksums"]["ok"])


if __name__ == "__main__":
    unittest.main()
