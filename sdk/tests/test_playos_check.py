#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for Sprint 122: `playos check`, `playos ci init`, and test reports."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SDK = Path(__file__).resolve().parents[1]
PLAYOS = SDK / "bin" / "playos"
TEMPLATES_DIR = SDK.parent / "templates"


def run_cli(*args, env=None, cwd=None):
    e = os.environ.copy()
    for key in ("PLAYOS_SDK", "PLAYOS_TEMPLATES_DIR", "PLAYOS_REFDISTRO",
                "PLAYOS_DEV_KEY", "SOURCE_DATE_EPOCH", "DISPLAY", "WAYLAND_DISPLAY"):
        e.pop(key, None)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        e.update(env)
    return subprocess.run([str(PLAYOS), *args], capture_output=True, text=True,
                          env=e, cwd=cwd)


def make_project(tmp, name="proj", *, build_system="cmake", icon=True,
                 executable=False, icon_rel="assets/icon.png", extra_source=None):
    proj = Path(tmp) / name
    (proj / "assets").mkdir(parents=True)
    (proj / "src").mkdir()
    (proj / "assets" / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (proj / "src" / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
    manifest = {
        "id": "com.example.check",
        "name": "Check Fixture",
        "version": "1.0.0",
        "executable": "bin/game",
        "api_version": 1,
        "architecture": "x86_64",
        "graphics": "gles3",
        "controllers": True,
        "network": False,
        "description": "fixture",
    }
    if icon:
        manifest["icon"] = icon_rel
    (proj / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n",
                                       encoding="utf-8")
    if build_system == "cmake":
        (proj / "CMakeLists.txt").write_text("# fixture\n", encoding="utf-8")
    elif build_system == "meson":
        (proj / "meson.build").write_text("# fixture\n", encoding="utf-8")
    if executable:
        (proj / "bin").mkdir()
        exe = proj / "bin" / "game"
        exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        exe.chmod(0o755)
    if extra_source:
        rel, text = extra_source
        p = proj / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return proj


def tree_hash(root):
    h = hashlib.sha256()
    for p in sorted(Path(root).rglob("*")):
        if p.is_file() and not p.is_symlink():
            h.update(str(p.relative_to(root)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def make_fake_sdk(tmp, scripts):
    sdk = Path(tmp) / "fake-sdk"
    sdir = sdk / "scripts"
    sdir.mkdir(parents=True)
    for name, body in scripts.items():
        p = sdir / name
        p.write_text(body, encoding="utf-8")
        p.chmod(0o755)
    return sdk


ARTIFACT_SCRIPT = """#!/bin/sh
set -eu
BUILD="$2"
mkdir -p "$BUILD/bin"
printf '#!/bin/sh\\nexit 0\\n' > "$BUILD/bin/game"
chmod +x "$BUILD/bin/game"
"""

FAILING_SCRIPT = """#!/bin/sh
set -eu
BUILD="$2"
mkdir -p "$BUILD/bin"
printf '#!/bin/sh\\nexit 7\\n' > "$BUILD/bin/game"
chmod +x "$BUILD/bin/game"
"""


class TestCheck(unittest.TestCase):
    def test_templates_pass_with_schema(self):
        for tpl in ("raylib-2d-starter", "raylib-game", "gl-wsi", "vulkan-wsi", "sdl3-game", "cpp-game", "rust-game", "zig-game", "raylib-recipe"):
            r = run_cli("check", str(TEMPLATES_DIR / tpl), "--json")
            self.assertEqual(r.returncode, 0, tpl + r.stderr)
            payload = json.loads(r.stdout)
            self.assertEqual(payload["schema"], "playos-test-report-v1")
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["command"], "check")
            ids = [c["id"] for c in payload["checks"]]
            self.assertEqual(ids, [
                "manifest.valid", "manifest.assets", "manifest.executable",
                "paths.safe", "package.hygiene", "security.secrets",
                "source.forbidden_runtime", "sdk.api_compatibility",
                "recipe.valid"])
            for c in payload["checks"]:
                self.assertIn(c["severity"], ("error", "warning", "info"))
                self.assertIn(c["status"], ("pass", "fail", "warn", "parked", "skip"))
            self.assertIn("sdk", payload)
            self.assertIn("project", payload)

    def test_sdk_reference_passes_if_present(self):
        ref = SDK.parent.parent / "playos-samples" / "sdk-reference"
        if not ref.is_dir():
            self.skipTest("playos-samples sibling not present")
        r = run_cli("check", str(ref), "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["project"]["id"], "com.playos.sdk-reference")

    def test_read_only_and_report_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = make_project(tmp, executable=True)
            before = tree_hash(proj)
            report_file = Path(tmp) / "report.json"
            r = run_cli("check", str(proj), "--report", str(report_file), "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(json.loads(report_file.read_text(encoding="utf-8")), payload)
            self.assertEqual(tree_hash(proj), before)
            r2 = run_cli("check", str(proj), "--json")
            self.assertEqual(r2.returncode, 0)
            self.assertEqual(r2.stdout, r.stdout)

    def test_bad_icon_and_forbidden_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = make_project(tmp, name="bad", icon_rel="assets/missing.png")
            (proj / "src" / "evil.c").write_text(
                '#include <stdio.h>\nint f(void) { return open("/run/playos/control.sock", 0); }\n',
                encoding="utf-8")
            r = run_cli("check", str(proj), "--json")
            self.assertEqual(r.returncode, 1, r.stderr)
            payload = json.loads(r.stdout)
            self.assertFalse(payload["ok"])
            by_id = {c["id"]: c for c in payload["checks"]}
            self.assertEqual(by_id["manifest.assets"]["status"], "fail")
            self.assertIn("icon_missing", json.dumps(by_id["manifest.assets"]))
            self.assertEqual(by_id["source.forbidden_runtime"]["status"], "fail")
            self.assertIn("/run/playos", json.dumps(by_id["source.forbidden_runtime"]))

    def test_missing_executable_no_build_system_is_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = make_project(tmp, name="noexe", build_system=None)
            r = run_cli("check", str(proj), "--json")
            self.assertEqual(r.returncode, 1, r.stderr)
            payload = json.loads(r.stdout)
            by_id = {c["id"]: c for c in payload["checks"]}
            self.assertEqual(by_id["manifest.executable"]["status"], "fail")
            self.assertIn("executable_missing", json.dumps(by_id["manifest.executable"]))
            # A source project with a build system gets a warning instead.
            proj2 = make_project(tmp, name="buildable", build_system="cmake")
            r2 = run_cli("check", str(proj2), "--json")
            self.assertEqual(r2.returncode, 0, r2.stderr)
            by_id2 = {c["id"]: c for c in json.loads(r2.stdout)["checks"]}
            self.assertEqual(by_id2["manifest.executable"]["status"], "warn")

    def test_hygiene_and_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = make_project(tmp, name="hyg", executable=True)
            (proj / "build-device").mkdir()
            (proj / "stray.gpk").write_bytes(b"x")
            (proj / ".env").write_text("SECRET=1\n", encoding="utf-8")
            r = run_cli("check", str(proj), "--json")
            self.assertEqual(r.returncode, 1, r.stderr)
            payload = json.loads(r.stdout)
            by_id = {c["id"]: c for c in payload["checks"]}
            self.assertEqual(by_id["package.hygiene"]["status"], "warn")
            self.assertIn("build-device", json.dumps(by_id["package.hygiene"]))
            self.assertEqual(by_id["security.secrets"]["status"], "fail")
            self.assertIn(".env", json.dumps(by_id["security.secrets"]))
            self.assertFalse(payload["ok"])

    def test_paths_safe_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = make_project(tmp, name="sym", executable=True)
            target = Path(tmp) / "outside.txt"
            target.write_text("x", encoding="utf-8")
            (proj / "link.txt").symlink_to(target)
            r = run_cli("check", str(proj), "--json")
            self.assertEqual(r.returncode, 1, r.stderr)
            by_id = {c["id"]: c for c in json.loads(r.stdout)["checks"]}
            self.assertEqual(by_id["paths.safe"]["status"], "fail")


class TestCiInit(unittest.TestCase):
    def test_init_idempotent_refuse_and_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = make_project(tmp)
            r = run_cli("ci", "init", str(proj), "--sdk-version", "1.2.3", "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertEqual(payload["status"], "created")
            wf = proj / ".github" / "workflows" / "playos-ci.yml"
            self.assertTrue(wf.is_file())
            text = wf.read_text(encoding="utf-8")
            for tok in ("playos validate", "playos check", "playos test",
                        "pkg package", "pkg verify", "1.2.3",
                        "Generated by playos ci init"):
                self.assertIn(tok, text)
            r = run_cli("ci", "init", str(proj), "--sdk-version", "1.2.3", "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)["status"], "unchanged")
            wf.write_text("name: custom\n", encoding="utf-8")
            r = run_cli("ci", "init", str(proj), "--sdk-version", "1.2.3", "--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(json.loads(r.stdout)["error"]["code"], "workflow_exists")
            r = run_cli("ci", "init", str(proj), "--sdk-version", "1.2.3",
                        "--force", "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)["status"], "updated")
            self.assertIn("Generated by playos ci init", wf.read_text(encoding="utf-8"))

    def test_init_default_version_and_bad_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = make_project(tmp)
            r = run_cli("ci", "init", str(proj), "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            text = (proj / ".github" / "workflows" / "playos-ci.yml").read_text()
            self.assertRegex(text, r'SDK_VERSION:.*0\.3\.51')
            r = run_cli("ci", "init", str(proj), "--provider", "gitlab", "--json")
            self.assertEqual(r.returncode, 2)
            self.assertEqual(json.loads(r.stdout)["error"]["code"], "usage")


class TestTestReport(unittest.TestCase):
    def _sdk(self, tmp, desktop_script=ARTIFACT_SCRIPT):
        return make_fake_sdk(tmp, {"build-device.sh": ARTIFACT_SCRIPT,
                                   "build-desktop.sh": desktop_script})

    def test_report_tiers_and_legacy_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = self._sdk(tmp)
            proj = make_project(tmp)
            report = Path(tmp) / "report.json"
            r = run_cli("test", str(proj), "--report", str(report), "--json",
                        env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["profiles_tested"], ["device", "desktop"])
            self.assertTrue(all(x["ok"] for x in payload["results"]))
            self.assertEqual(payload["tiers"]["static"], "pass")
            self.assertEqual(payload["tiers"]["build"], "pass")
            self.assertEqual(payload["tiers"]["host"], "parked")
            self.assertEqual(payload["tiers"]["device"], "parked")
            self.assertTrue(any(p["id"] == "host.runtime" and p["status"] == "parked"
                                for p in payload["checks"]))
            self.assertTrue(any(p["id"] == "device.lifecycle" and p["status"] == "parked"
                                for p in payload["checks"]))
            self.assertEqual(json.loads(report.read_text(encoding="utf-8")), payload)
            r = run_cli("test", str(proj), "--profile", "device", "--json",
                        env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)["profiles_tested"], ["device"])

    def test_runtime_pass_and_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = self._sdk(tmp, desktop_script=ARTIFACT_SCRIPT)
            proj = make_project(tmp)
            r = run_cli("test", str(proj), "--runtime", "--runtime-timeout", "1",
                        "--json", env={"PLAYOS_SDK": str(sdk), "DISPLAY": ":0"})
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            host = next(c for c in payload["checks"] if c["id"] == "host.runtime")
            self.assertEqual(host["status"], "pass")
            self.assertEqual(payload["tiers"]["host"], "pass")
        with tempfile.TemporaryDirectory() as tmp:
            sdk = self._sdk(tmp, desktop_script=FAILING_SCRIPT)
            proj = make_project(tmp)
            r = run_cli("test", str(proj), "--runtime", "--runtime-timeout", "1",
                        "--json", env={"PLAYOS_SDK": str(sdk), "DISPLAY": ":0"})
            self.assertEqual(r.returncode, 1, r.stderr)
            payload = json.loads(r.stdout)
            host = next(c for c in payload["checks"] if c["id"] == "host.runtime")
            self.assertEqual(host["status"], "fail")
            self.assertFalse(payload["ok"])

    def test_meson_desktop_profile_supported(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = self._sdk(tmp)
            proj = make_project(tmp, build_system="meson")
            r = run_cli("test", str(proj), "--profile", "desktop", "--json",
                        env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["profiles_tested"], ["desktop"])
            self.assertEqual(payload["tiers"]["build"], "pass")

    def test_static_failure_skips_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = self._sdk(tmp)
            proj = make_project(tmp, icon_rel="assets/missing.png")
            r = run_cli("test", str(proj), "--json", env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 1, r.stderr)
            payload = json.loads(r.stdout)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["results"], [])
            self.assertEqual(payload["tiers"]["static"], "fail")


if __name__ == "__main__":
    unittest.main()
