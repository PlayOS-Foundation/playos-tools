#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Sprint 129 host tests: Raylib/SDL3 starters and SDL3 desktop prerequisites."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SDK_ROOT = Path(__file__).resolve().parents[1]
SDK_PY = SDK_ROOT / "py"
PLAYOS = SDK_ROOT / "bin" / "playos"
TEMPLATES_DIR = SDK_ROOT.parent / "templates"
if str(SDK_PY) not in sys.path:
    sys.path.insert(0, str(SDK_PY))

from playos_cli import build, doctor  # noqa: E402
from playos_cli.errors import CliError  # noqa: E402


def run_cli(*args, env=None, timeout=60):
    e = os.environ.copy()
    for key in ("PLAYOS_SDK", "PLAYOS_TEMPLATES_DIR", "PLAYOS_REFDISTRO",
                "DISPLAY", "WAYLAND_DISPLAY"):
        e.pop(key, None)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        e.update(env)
    return subprocess.run([sys.executable, str(PLAYOS), *args],
                          capture_output=True, text=True, env=e, timeout=timeout)


def parse_json(proc):
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise AssertionError(
            f"not JSON: rc={proc.returncode} out={proc.stdout!r} err={proc.stderr!r}")


class StarterTemplatesTest(unittest.TestCase):
    def test_templates_registry_and_files(self):
        r = run_cli("templates", "list", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        by_id = {t["id"]: t for t in parse_json(r)["templates"]}
        for tid in ("cpp-game", "rust-game", "zig-game"):
            self.assertIn(tid, by_id)
            tdir = Path(by_id[tid]["template_dir"])
            self.assertTrue((tdir / "manifest.json").is_file())
            self.assertTrue((tdir / "assets" / "icon.png").is_file())
        self.assertIn("desktop", by_id["sdl3-game"]["profiles"])
        self.assertEqual(by_id["cpp-game"]["variants"], ["es3", "gl43"])
        self.assertEqual(by_id["rust-game"]["build_system"], "cargo")
        self.assertEqual(by_id["zig-game"]["build_system"], "zig")

    def test_new_cpp_rust_zig_validate(self):
        with tempfile.TemporaryDirectory() as tmp:
            for tid, expected in (
                ("cpp-game", "src/main.cpp"),
                ("rust-game", "src/main.rs"),
                ("zig-game", "src/main.zig"),
            ):
                dest = Path(tmp) / tid
                r = run_cli("new", tid, str(dest), "--json",
                            env={"XDG_CACHE_HOME": str(Path(tmp) / "cache")})
                self.assertEqual(r.returncode, 0, tid + r.stderr)
                self.assertTrue((dest / expected).is_file(), tid)
                self.assertTrue((dest / "playos.lock.json").is_file(), tid)
                r = run_cli("validate", str(dest), "--json",
                            env={"XDG_CACHE_HOME": str(Path(tmp) / "cache")})
                self.assertEqual(r.returncode, 0, tid + r.stderr)
                self.assertTrue(parse_json(r)["ok"])
        with self.assertRaises(CliError) as cm:
            build.plan_build(TEMPLATES_DIR / "rust-game", "device")
        self.assertEqual(cm.exception.code, "unsupported_build_system")
        with self.assertRaises(CliError) as cm:
            build.plan_build(TEMPLATES_DIR / "zig-game", "device")
        self.assertEqual(cm.exception.code, "unsupported_build_system")

    def test_cpp_game_build_with_fake_sdk(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cache = tmp / "cache"
            proj = tmp / "game"
            self.assertEqual(run_cli("new", "cpp-game", str(proj), "--json",
                                     env={"XDG_CACHE_HOME": str(cache)}).returncode, 0)
            sdk = tmp / "fake-sdk"
            (sdk / "scripts").mkdir(parents=True)
            script = sdk / "scripts" / "build-device.sh"
            script.write_text("#!/bin/sh\nset -eu\nmkdir -p \"$2/bin\"\n"
                              "printf '#!/bin/sh\\nexit 0\\n' > \"$2/bin/game\"\n"
                              "chmod +x \"$2/bin/game\"\n")
            script.chmod(0o755)
            r = run_cli("build", str(proj), "--profile", "device", "--json",
                        env={"PLAYOS_SDK": str(sdk), "XDG_CACHE_HOME": str(cache)})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(parse_json(r)["profile"], "device")

    def test_sdl3_desktop_plan_and_meson_native(self):
        plan = build.plan_build(TEMPLATES_DIR / "sdl3-game", "desktop")
        self.assertEqual(plan["build_system"], "meson")
        self.assertIn("build-desktop.sh", plan["script"])
        # cpp-game is a CMake C++ project and desktop/device planning works
        plan = build.plan_build(TEMPLATES_DIR / "cpp-game", "desktop")
        self.assertIn("build-desktop.sh", plan["script"])


class FfiAndDoctorTest(unittest.TestCase):
    def test_ffi_check_parks_without_sdk(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty_sdk = Path(tmp) / "empty-sdk"
            empty_sdk.mkdir()
            r = subprocess.run(
                ["/bin/sh", str(SDK_ROOT / "scripts" / "check-ffi-starters.sh")],
                env=dict(os.environ, PLAYOS_SDK=str(empty_sdk),
                         PLAYOS_TEMPLATES_DIR=str(TEMPLATES_DIR)),
                capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("PARKED rust-game", r.stdout)
            self.assertIn("PARKED zig-game", r.stdout)
            self.assertIn("checked=0 parked=2", r.stdout)

    def test_ffi_check_parks_without_toolchains(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            sdk = tmp / "sdk"
            (sdk / "include" / "playos").mkdir(parents=True)
            (sdk / "include" / "playos" / "playos.h").write_text("#define PLAYOS_API_VERSION 1\n")
            bindir = tmp / "bin"
            bindir.mkdir()
            dirname = subprocess.run(["sh", "-c", "command -v dirname"],
                                     capture_output=True, text=True).stdout.strip()
            if dirname:
                os.symlink(dirname, bindir / "dirname")
            r = subprocess.run(
                ["/bin/sh", str(SDK_ROOT / "scripts" / "check-ffi-starters.sh")],
                env={"PATH": str(bindir), "PLAYOS_SDK": str(sdk),
                     "PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR)},
                capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("PARKED rust-game: cargo not found", r.stdout)
            self.assertIn("PARKED zig-game: zig", r.stdout)

    def test_ffi_check_parks_broken_toolchain_shim(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            sdk = tmp / "sdk"
            (sdk / "include" / "playos").mkdir(parents=True)
            (sdk / "include" / "playos" / "playos.h").write_text("#define PLAYOS_API_VERSION 1\n")
            bindir = tmp / "bin"
            bindir.mkdir()
            dirname = subprocess.run(["sh", "-c", "command -v dirname"],
                                     capture_output=True, text=True).stdout.strip()
            if dirname:
                os.symlink(dirname, bindir / "dirname")
            for tool in ("cargo", "zig"):
                p = bindir / tool
                p.write_text("#!/bin/sh\nexit 1\n")
                p.chmod(0o755)
            r = subprocess.run(
                ["/bin/sh", str(SDK_ROOT / "scripts" / "check-ffi-starters.sh")],
                env={"PATH": str(bindir), "PLAYOS_SDK": str(sdk),
                     "PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR)},
                capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("PARKED rust-game: cargo installed but not usable", r.stdout)
            self.assertIn("PARKED zig-game: zig installed but not usable", r.stdout)
            self.assertIn("checked=0 parked=2", r.stdout)

    def test_doctor_sdl3_desktop_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = Path(tmp) / "sdk"
            (sdk / "frameworks" / "sdl3" / "desktop" / "pkgconfig").mkdir(parents=True)
            (sdk / "frameworks" / "sdl3" / "desktop" / "lib").mkdir(parents=True)
            (sdk / "desktop" / "install" / "pkgconfig").mkdir(parents=True)
            (sdk / "frameworks" / "sdl3" / "desktop" / "pkgconfig" / "sdl3.pc").write_text("")
            (sdk / "frameworks" / "sdl3" / "desktop" / "lib" / "libplayos_sdl.a").write_text("")
            (sdk / "desktop" / "install" / "pkgconfig" / "playos.pc").write_text("")
            res = doctor.run(sdk_root=sdk, env={}, which=lambda name: None)
            checks = {c["name"]: c for c in res["checks"]}
            self.assertTrue(checks["sdl3_desktop"]["ok"])
            self.assertFalse(checks["sdl3_desktop"]["required"])
            empty = Path(tmp) / "empty"
            empty.mkdir()
            res = doctor.run(sdk_root=empty, env={}, which=lambda name: None)
            checks = {c["name"]: c for c in res["checks"]}
            self.assertFalse(checks["sdl3_desktop"]["ok"])
            self.assertIn("sdl3", checks["sdl3_desktop"]["detail"])


if __name__ == "__main__":
    unittest.main()
