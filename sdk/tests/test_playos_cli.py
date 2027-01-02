#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for the PlayOS SDK CLI (Sprint 91).

Stdlib only; run without an exported SDK:
    python3 -m unittest discover -s sdk/tests -v
"""

import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SDK = Path(__file__).resolve().parents[1]
PLAYOS = SDK / "bin" / "playos"
sys.path.insert(0, str(SDK / "py"))

from playos_cli import build, doctor, manifest, run, sdk_info, templates  # noqa: E402
from playos_cli.errors import CliError  # noqa: E402

TEMPLATES_DIR = SDK.parent / "templates"
TEMPLATE_IDS = ["gl-wsi", "raylib-game", "raylib-2d-starter", "cpp-game", "sdl3-game", "vulkan-wsi", "rust-game", "zig-game", "raylib-recipe"]


def run_cli(*args, env=None, cwd=None):
    e = os.environ.copy()
    for key in ("PLAYOS_SDK", "PLAYOS_TEMPLATES_DIR", "PLAYOS_REFDISTRO",
                "DISPLAY", "WAYLAND_DISPLAY"):
        e.pop(key, None)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        e.update(env)
    return subprocess.run([str(PLAYOS), *args], capture_output=True, text=True,
                          env=e, cwd=cwd)


def write_manifest(path, **overrides):
    m = {
        "id": "com.example.test",
        "name": "Test Game",
        "version": "1.0.0",
        "executable": "bin/game",
        "api_version": 1,
        "architecture": "x86_64",
        "graphics": "gles3",
        "controllers": True,
        "network": False,
        "description": "test",
        "icon": "assets/icon.png",
    }
    m.update(overrides)
    path.write_text(json.dumps(m, indent=2) + "\n", encoding="utf-8")
    return m


def make_project(tmp, name="proj", build_system="cmake", **manifest_overrides):
    proj = Path(tmp) / name
    proj.mkdir(parents=True)
    (proj / "assets").mkdir()
    (proj / "assets" / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    write_manifest(proj / "manifest.json", **manifest_overrides)
    if build_system == "cmake":
        (proj / "CMakeLists.txt").write_text("# fake cmake project\n", encoding="utf-8")
    else:
        (proj / "meson.build").write_text("# fake meson project\n", encoding="utf-8")
    return proj


def base_manifest(**overrides):
    m = {
        "id": "com.example.test",
        "name": "Test Game",
        "version": "1.0.0",
        "executable": "bin/game",
        "api_version": 1,
        "architecture": "x86_64",
    }
    m.update(overrides)
    return m


def run_cli_python(*args, env=None, cwd=None):
    e = os.environ.copy()
    for key in ("PLAYOS_SDK", "PLAYOS_TEMPLATES_DIR", "PLAYOS_REFDISTRO",
                "DISPLAY", "WAYLAND_DISPLAY"):
        e.pop(key, None)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        e.update(env)
    return subprocess.run([sys.executable, str(PLAYOS), *args], capture_output=True,
                          text=True, env=e, cwd=cwd)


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


def fake_elf(interp):
    ehdr = bytearray(64)
    ehdr[0:4] = b"\x7fELF"
    ehdr[4] = 2  # ELFCLASS64
    ehdr[5] = 1  # little-endian
    ehdr[6] = 1
    struct.pack_into("<H", ehdr, 16, 2)   # ET_EXEC
    struct.pack_into("<H", ehdr, 18, 62)  # x86_64
    struct.pack_into("<I", ehdr, 20, 1)
    struct.pack_into("<Q", ehdr, 32, 64)  # e_phoff
    struct.pack_into("<H", ehdr, 52, 64)
    struct.pack_into("<H", ehdr, 54, 56)  # e_phentsize
    struct.pack_into("<H", ehdr, 56, 1)   # e_phnum
    ph = bytearray(56)
    struct.pack_into("<I", ph, 0, 3)      # PT_INTERP
    struct.pack_into("<Q", ph, 8, 120)    # p_offset
    struct.pack_into("<Q", ph, 32, len(interp) + 1)  # p_filesz
    return bytes(ehdr) + bytes(ph) + interp.encode() + b"\0"


class TestSdkInfoAndTemplates(unittest.TestCase):
    def test_help_and_version(self):
        r = run_cli("--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("playos", r.stdout)
        r = run_cli("--version")
        self.assertEqual(r.returncode, 0)
        self.assertRegex(r.stdout.strip(), r"^playos \d+\.\d+\.\d+$")

    def test_no_command_prints_help(self):
        r = run_cli()
        self.assertEqual(r.returncode, 0)
        self.assertIn("usage: playos", r.stdout)

    def test_templates_list_json(self):
        r = run_cli("templates", "list", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertTrue(payload["ok"])
        ids = [t["id"] for t in payload["templates"]]
        self.assertEqual(ids, TEMPLATE_IDS)
        by_id = {t["id"]: t for t in payload["templates"]}
        self.assertEqual(by_id["gl-wsi"]["variants"], ["gles3", "gl46"])
        self.assertEqual(by_id["raylib-game"]["variants"], ["es3", "gl43"])
        self.assertEqual(by_id["raylib-2d-starter"]["variants"], ["es3", "gl43"])
        self.assertEqual(by_id["raylib-2d-starter"]["profiles"], ["device", "desktop", "emulator"])
        self.assertEqual(by_id["cpp-game"]["variants"], ["es3", "gl43"])
        self.assertEqual(by_id["sdl3-game"]["profiles"], ["device", "desktop", "emulator"])
        self.assertEqual(by_id["rust-game"]["build_system"], "cargo")
        self.assertEqual(by_id["zig-game"]["build_system"], "zig")
        self.assertEqual(by_id["sdl3-game"]["build_system"], "meson")
        for t in payload["templates"]:
            self.assertTrue((Path(t["template_dir"]) / "manifest.json").is_file())

    def test_templates_list_human(self):
        r = run_cli("templates", "list")
        self.assertEqual(r.returncode, 0)
        for tpl in TEMPLATE_IDS:
            self.assertIn(tpl, r.stdout)

    def test_sdk_info_json(self):
        r = run_cli("sdk", "info", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["cli"], "playos")
        self.assertEqual(Path(payload["sdk_root"]).resolve(), SDK.resolve())
        self.assertEqual(payload["sdk_root_source"], "launcher")
        self.assertEqual(payload["templates"], TEMPLATE_IDS)
        self.assertEqual(payload["profiles"], ["device", "desktop", "emulator"])

    def test_sdk_root_resolution(self):
        root, source = sdk_info.resolve_sdk_root({})
        self.assertEqual(root, sdk_info.DEFAULT_SDK_ROOT)
        self.assertEqual(source, "launcher")
        root, source = sdk_info.resolve_sdk_root({"PLAYOS_SDK": "/tmp/other-sdk"})
        self.assertEqual(root, Path("/tmp/other-sdk").resolve())
        self.assertEqual(source, "PLAYOS_SDK")

    def test_templates_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir, searched = sdk_info.resolve_templates_dir(SDK, {})
            self.assertEqual(tdir, TEMPLATES_DIR.resolve())
            custom = Path(tmp) / "tpl"
            custom.mkdir()
            tdir, _ = sdk_info.resolve_templates_dir(SDK, {"PLAYOS_TEMPLATES_DIR": str(custom)})
            self.assertEqual(tdir, custom.resolve())
            tdir, searched = sdk_info.resolve_templates_dir(
                Path(tmp) / "no-sdk", {"PLAYOS_TEMPLATES_DIR": str(Path(tmp) / "nope")})
            self.assertIsNone(tdir)
            self.assertTrue(searched)


class TestManifestValidation(unittest.TestCase):
    def test_bundled_schema_hash_and_equality(self):
        self.assertEqual(manifest.bundled_schema_sha256(), manifest.SCHEMA_SHA256)
        spec_schema = SDK.parent.parent / "playos-spec" / "schemas" / "game-manifest-v1.json"
        if spec_schema.is_file():
            self.assertEqual(manifest.bundled_schema_bytes(), spec_schema.read_bytes())
        schema = manifest.load_schema()
        self.assertIn("required", schema)

    def test_templates_validate(self):
        for tpl in TEMPLATE_IDS:
            tdir = TEMPLATES_DIR / tpl
            m = json.loads((tdir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest.validate_manifest(m, root=tdir), [], tpl)

    def test_missing_required_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = write_manifest(Path(tmp) / "manifest.json")
            del m["name"]
            errors = manifest.validate_manifest(m)
            self.assertIn(("missing_field", "name"),
                          [(e["code"], e["field"]) for e in errors])

    def test_license_field(self):
        base = {"id": "com.example.lic", "name": "L", "version": "1.0.0",
                "executable": "bin/game", "api_version": 1, "architecture": "x86_64"}
        self.assertEqual(manifest.validate_manifest({**base, "license": "MIT"}), [])
        self.assertEqual(manifest.validate_manifest({**base, "license": "GPL-3.0-or-later"}), [])
        errs = manifest.validate_manifest({**base, "license": "x" * 201})
        self.assertTrue(any(e["code"] == "invalid_license" for e in errs))
        errs = manifest.validate_manifest({**base, "license": 5})
        self.assertTrue(any(e["code"] == "invalid_license" for e in errs))
        errs = manifest.validate_manifest({**base, "license": " MIT "})
        self.assertTrue(any(e["code"] == "invalid_license" for e in errs))

    def test_invalid_ids(self):
        for bad in ("", "a/b", "..", "a b", "a..b", ".hidden", "a\\b"):
            errors = manifest.validate_manifest({"id": bad})
            self.assertIn("invalid_id", [e["code"] for e in errors], repr(bad))

    def test_invalid_paths(self):
        for bad in ("/bin/game", "../game", "bin/../game", "bin\\game", "C:game", ""):
            errors = manifest.validate_manifest({"executable": bad})
            self.assertIn("invalid_path", [e["code"] for e in errors], repr(bad))
        errors = manifest.validate_manifest({"icon": "/assets/icon.png"})
        self.assertIn("invalid_path", [e["code"] for e in errors])

    def test_api_version_checks(self):
        for bad in (0, "1", True, 2):
            errors = manifest.validate_manifest(base_manifest(api_version=bad),
                                                max_api_version=1)
            self.assertIn("unsupported_api_version", [e["code"] for e in errors], repr(bad))
        self.assertEqual(
            manifest.validate_manifest(base_manifest(api_version=2),
                                       max_api_version=2), [])

    def test_icon_missing_with_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = write_manifest(Path(tmp) / "manifest.json")
            errors = manifest.validate_manifest(m, root=tmp)
            self.assertIn("icon_missing", [e["code"] for e in errors])

    def test_cloud_arrays(self):
        board = {"id": "high", "name": "High", "score_type": "integer",
                 "order": "higher", "min": 0, "max": 10}
        ach = {"id": "first", "name": "First", "description": "Run",
               "points": 10, "target": 5}
        self.assertEqual(
            manifest.validate_manifest(base_manifest(leaderboards=[board],
                                                      achievements=[ach])), [])
        dup = base_manifest(leaderboards=[board, dict(board)])
        self.assertIn("invalid_cloud", [e["code"] for e in manifest.validate_manifest(dup)])
        bad_slug = base_manifest(leaderboards=[
            {"id": "Bad ID", "name": "x", "score_type": "integer", "order": "higher"}])
        self.assertIn("invalid_cloud",
                      [e["code"] for e in manifest.validate_manifest(bad_slug)])
        bad_points = base_manifest(achievements=[
            {"id": "a", "name": "A", "description": "d", "points": 1001}])
        self.assertIn("invalid_cloud",
                      [e["code"] for e in manifest.validate_manifest(bad_points)])
        bad_ach = base_manifest(achievements=[
            {"id": "a", "name": "A", "description": "d", "target": 0}])
        self.assertIn("invalid_cloud",
                      [e["code"] for e in manifest.validate_manifest(bad_ach)])
        # S136: the validator requires the fields the cloud services require.
        board_no_bounds = base_manifest(leaderboards=[
            {"id": "high", "name": "High", "score_type": "integer", "order": "higher"}])
        self.assertIn("invalid_cloud",
                      [e["code"] for e in manifest.validate_manifest(board_no_bounds)])
        ach_no_target = base_manifest(achievements=[
            {"id": "a", "name": "A", "description": "d", "points": 10}])
        self.assertIn("invalid_cloud",
                      [e["code"] for e in manifest.validate_manifest(ach_no_target)])
        ach_no_points = base_manifest(achievements=[
            {"id": "a", "name": "A", "description": "d", "target": 1}])
        self.assertIn("invalid_cloud",
                      [e["code"] for e in manifest.validate_manifest(ach_no_points)])

    def test_installed_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            gdir = Path(tmp) / "com.example.test"
            gdir.mkdir()
            (gdir / "assets").mkdir()
            (gdir / "assets" / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            (gdir / "bin").mkdir()
            exe = gdir / "bin" / "game"
            exe.write_text("#!/bin/sh\nexit 0\n")
            exe.chmod(0o755)
            m = write_manifest(gdir / "manifest.json")
            self.assertEqual(
                manifest.validate_manifest(m, root=gdir, installed_dir=gdir), [])
            wrong = Path(tmp) / "other-name"
            wrong.mkdir()
            (wrong / "bin").mkdir()
            (wrong / "bin" / "game").write_text("x")
            (wrong / "bin" / "game").chmod(0o755)
            errors = manifest.validate_manifest(m, root=wrong, installed_dir=wrong)
            self.assertIn("id_directory_mismatch", [e["code"] for e in errors])
            exe.unlink()
            errors = manifest.validate_manifest(m, root=gdir, installed_dir=gdir)
            self.assertIn("executable_missing", [e["code"] for e in errors])
            exe.write_text("x")
            exe.chmod(0o644)
            errors = manifest.validate_manifest(m, root=gdir, installed_dir=gdir)
            self.assertIn("executable_not_executable", [e["code"] for e in errors])

    def test_validate_cli_source_ignores_dir_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = make_project(tmp, name="my-game")  # id com.example.test != my-game
            r = run_cli("validate", str(proj), "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["mode"], "source")
            r = run_cli("validate", str(proj), "--installed", "--json")
            self.assertEqual(r.returncode, 1)
            payload = json.loads(r.stdout)
            self.assertIn("id_directory_mismatch",
                          [e["code"] for e in payload["errors"]])

    def test_validate_cli_invalid_json_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = make_project(tmp, name="bad")
            m = json.loads((proj / "manifest.json").read_text(encoding="utf-8"))
            del m["name"]
            (proj / "manifest.json").write_text(json.dumps(m))
            r = run_cli("validate", str(proj), "--json")
            self.assertEqual(r.returncode, 1)
            payload = json.loads(r.stdout)
            self.assertFalse(payload["ok"])
            self.assertIn("missing_field", [e["code"] for e in payload["errors"]])
            r = run_cli("validate", str(proj))
            self.assertEqual(r.returncode, 1)
            self.assertIn("manifest invalid", r.stderr)

    def test_validate_cli_all_templates(self):
        for tpl in TEMPLATE_IDS:
            r = run_cli("validate", str(TEMPLATES_DIR / tpl), "--json")
            self.assertEqual(r.returncode, 0, tpl + r.stderr)
            self.assertTrue(json.loads(r.stdout)["ok"])

    def test_validate_manifest_wrapper_parity(self):
        wrapper = SDK / "scripts" / "validate-manifest.py"
        r = subprocess.run([sys.executable, str(wrapper),
                            str(TEMPLATES_DIR / "gl-wsi" / "manifest.json"),
                            str(TEMPLATES_DIR / "gl-wsi")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("manifest ok:", r.stdout)
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "manifest.json"
            write_manifest(bad, api_version=2)
            r = subprocess.run([sys.executable, str(wrapper), str(bad)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("manifest invalid:", r.stderr)
            errors = manifest.validate_manifest(json.loads(bad.read_text()))
            self.assertTrue(errors)
            r = subprocess.run([sys.executable, str(wrapper)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 2)


class TestNewProject(unittest.TestCase):
    def test_new_all_templates(self):
        for tpl in TEMPLATE_IDS:
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "my-game"
                r = run_cli("new", tpl, str(dest), "--json")
                self.assertEqual(r.returncode, 0, tpl + r.stderr)
                payload = json.loads(r.stdout)
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["template"], tpl)
                self.assertEqual(payload["manifest_id"], "my-game")
                m = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(m["id"], "my-game")
                self.assertEqual(m["name"], "my-game")
                self.assertEqual(m["version"], "1.0.0")
                expected_src = {
                    "cpp-game": dest / "src" / "main.cpp",
                    "rust-game": dest / "src" / "main.rs",
                    "zig-game": dest / "src" / "main.zig",
                }.get(tpl, dest / "src" / "main.c")
                self.assertTrue(expected_src.is_file(), tpl)
                self.assertTrue((dest / "assets" / "icon.png").is_file())
                old_id = json.loads((TEMPLATES_DIR / tpl / "manifest.json")
                                    .read_text(encoding="utf-8"))["id"]
                readme = (dest / "README.md").read_text(encoding="utf-8")
                self.assertNotIn(old_id, readme)
                r = run_cli("validate", str(dest), "--json")
                self.assertEqual(r.returncode, 0, tpl + r.stderr)

    def test_new_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "game-dir"
            r = run_cli("new", "raylib-game", str(dest), "--id", "com.example.mygame",
                        "--name", "My Game", "--version", "2.0.0",
                        "--description", "Custom desc", "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            m = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(m["id"], "com.example.mygame")
            self.assertEqual(m["name"], "My Game")
            self.assertEqual(m["version"], "2.0.0")
            self.assertEqual(m["description"], "Custom desc")
            self.assertEqual(json.loads(r.stdout)["manifest_id"], "com.example.mygame")

    def test_new_refuses_non_empty_without_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "occupied"
            dest.mkdir()
            (dest / "keep.txt").write_text("keep")
            r = run_cli("new", "gl-wsi", str(dest), "--json")
            self.assertEqual(r.returncode, 1)
            payload = json.loads(r.stdout)
            self.assertEqual(payload["error"]["code"], "target_not_empty")
            r = run_cli("new", "gl-wsi", str(dest), "--force", "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((dest / "keep.txt").is_file())
            self.assertTrue((dest / "manifest.json").is_file())

    def test_new_unknown_template_and_invalid_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = run_cli("new", "nope", str(Path(tmp) / "x"), "--json")
            self.assertEqual(r.returncode, 2)
            payload = json.loads(r.stdout)
            self.assertEqual(payload["error"]["code"], "unknown_template")
            r = run_cli("new", "gl-wsi", str(Path(tmp) / "x"), "--id", "bad/id", "--json")
            self.assertEqual(r.returncode, 2)
            self.assertEqual(json.loads(r.stdout)["error"]["code"], "invalid_id")
            bad_dest = Path(tmp) / "bad dir"
            r = run_cli("new", "gl-wsi", str(bad_dest), "--json")
            self.assertEqual(r.returncode, 2)
            payload = json.loads(r.stdout)
            self.assertEqual(payload["error"]["code"], "invalid_id")
            self.assertIn("--id", payload["error"]["hint"])


class TestBuildPlanningAndRun(unittest.TestCase):
    def test_plan_variants_and_profiles(self):
        tpl = TEMPLATES_DIR
        plan = build.plan_build(tpl / "gl-wsi", "device", variant="gl46")
        self.assertIn("-DPLAYOS_GL_API=gl46", plan["cmd"])
        self.assertIn("build-device.sh", plan["script"])
        self.assertTrue(plan["build_dir"].endswith("gl-wsi/build-device"))
        plan = build.plan_build(tpl / "raylib-game", "device", variant="gl43",
                                build_dir="custom")
        self.assertIn("-DPLAYOS_RAYLIB_VARIANT=gl43", plan["cmd"])
        self.assertTrue(plan["build_dir"].endswith("raylib-game/custom"))
        plan = build.plan_build(tpl / "raylib-game", "emulator", variant="es3")
        self.assertIn("build-device.sh", plan["script"])
        self.assertNotIn("build-emulator.sh", plan["script"])
        self.assertTrue(plan["build_dir"].endswith("raylib-game/build-emulator"))
        plan = build.plan_build(tpl / "raylib-game", "desktop")
        self.assertIn("build-desktop.sh", plan["script"])
        plan = build.plan_build(tpl / "sdl3-game", "desktop")
        self.assertEqual(plan["build_system"], "meson")
        self.assertIn("build-desktop.sh", plan["script"])
        with self.assertRaises(CliError) as cm:
            build.plan_build(tpl / "rust-game", "device")
        self.assertEqual(cm.exception.code, "unsupported_build_system")
        self.assertEqual(cm.exception.exit_code, 2)
        with self.assertRaises(CliError) as cm:
            build.plan_build(tpl / "vulkan-wsi", "device", variant="gles3")
        self.assertEqual(cm.exception.code, "unsupported_variant")
        with self.assertRaises(CliError) as cm:
            build.plan_build(tpl / "sdl3-game", "device", variant="es3")
        self.assertEqual(cm.exception.code, "unsupported_variant")
        with self.assertRaises(CliError) as cm:
            build.plan_build(tpl / "raylib-game", "bogus")
        self.assertEqual(cm.exception.code, "invalid_profile")

    def test_elf_abi(self):
        with tempfile.TemporaryDirectory() as tmp:
            musl = Path(tmp) / "musl"
            musl.write_bytes(fake_elf("/lib/ld-musl-x86_64.so.1"))
            glibc = Path(tmp) / "glibc"
            glibc.write_bytes(fake_elf("/lib64/ld-linux-x86-64.so.2"))
            plain = Path(tmp) / "plain"
            plain.write_text("#!/bin/sh\n")
            self.assertEqual(build.elf_abi(musl), "musl")
            self.assertEqual(build.elf_abi(glibc), "glibc")
            self.assertEqual(build.elf_abi(plain), "unknown")
            self.assertEqual(build.elf_abi(Path(tmp) / "missing"), "unknown")

    def test_build_cli_with_fake_sdk(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = make_fake_sdk(tmp, {"build-device.sh": ARTIFACT_SCRIPT,
                                      "build-desktop.sh": ARTIFACT_SCRIPT})
            proj = make_project(tmp)
            r = run_cli("build", str(proj), "--profile", "device", "--json",
                        env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["profile"], "device")
            self.assertTrue(payload["artifact"].endswith("proj/build-device/bin/game"))
            self.assertEqual(payload["abi"], "unknown")
            r = run_cli("build", str(proj), "--profile", "device",
                        "--build-dir", "out", "--json",
                        env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 0)
            self.assertTrue(json.loads(r.stdout)["build_dir"].endswith("proj/out"))

    def test_build_cli_failure_and_missing_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = make_fake_sdk(tmp, {
                "build-device.sh": "#!/bin/sh\necho boom >&2\nexit 3\n",
                "build-desktop.sh": ARTIFACT_SCRIPT,
            })
            proj = make_project(tmp)
            r = run_cli("build", str(proj), "--profile", "device", "--json",
                        env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 1)
            payload = json.loads(r.stdout)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error"]["code"], "build_failed")
            self.assertEqual(payload["error"]["exit_code"], 3)
            self.assertIn("boom", r.stderr)
        with tempfile.TemporaryDirectory() as tmp:
            sdk = make_fake_sdk(tmp, {
                "build-device.sh": "#!/bin/sh\nmkdir -p \"$2\"\nexit 0\n",
                "build-desktop.sh": ARTIFACT_SCRIPT,
            })
            proj = make_project(tmp)
            r = run_cli("build", str(proj), "--profile", "device", "--json",
                        env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 1)
            self.assertEqual(json.loads(r.stdout)["error"]["code"], "artifact_missing")

    def test_build_cli_emulator_is_build_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            # No build-emulator.sh in the fake SDK: proves build --profile emulator
            # uses build-device.sh and never boots QEMU.
            sdk = make_fake_sdk(tmp, {"build-device.sh": ARTIFACT_SCRIPT})
            proj = make_project(tmp)
            r = run_cli("build", str(proj), "--profile", "emulator", "--json",
                        env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertEqual(payload["profile"], "emulator")
            self.assertTrue(payload["build_dir"].endswith("proj/build-emulator"))

    def test_build_cli_meson_desktop_and_invalid_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = make_fake_sdk(tmp, {"build-device.sh": ARTIFACT_SCRIPT,
                                      "build-desktop.sh": ARTIFACT_SCRIPT})
            proj = make_project(tmp, build_system="meson")
            r = run_cli("build", str(proj), "--profile", "desktop", "--json",
                        env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["profile"], "desktop")
        with tempfile.TemporaryDirectory() as tmp:
            sdk = make_fake_sdk(tmp, {"build-device.sh": ARTIFACT_SCRIPT})
            proj = make_project(tmp)
            m = json.loads((proj / "manifest.json").read_text(encoding="utf-8"))
            del m["name"]
            (proj / "manifest.json").write_text(json.dumps(m))
            r = run_cli("build", str(proj), "--profile", "device", "--json",
                        env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 1)
            payload = json.loads(r.stdout)
            self.assertEqual(payload["error"]["code"], "invalid_manifest")
            self.assertTrue(payload.get("errors"))

    def test_run_device_requires_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = make_project(tmp)
            (proj / "build-device" / "bin").mkdir(parents=True)
            game = proj / "build-device" / "bin" / "game"
            game.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            game.chmod(0o755)
            r = run_cli("run", str(proj), "--profile", "device", "--no-build",
                        "--json")
            self.assertEqual(r.returncode, 1)
            payload = json.loads(r.stdout)
            self.assertEqual(payload["error"]["code"], "device_unreachable")

    def test_run_desktop_no_display(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = make_fake_sdk(tmp, {"build-desktop.sh": ARTIFACT_SCRIPT})
            proj = make_project(tmp)
            r = run_cli("run", str(proj), "--profile", "desktop", "--json",
                        env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 1)
            payload = json.loads(r.stdout)
            self.assertEqual(payload["error"]["code"], "no_display")

    def test_run_emulator_with_fake_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = make_fake_sdk(tmp, {"build-device.sh": ARTIFACT_SCRIPT})
            proj = make_project(tmp, build_system="cmake")
            m = json.loads((proj / "manifest.json").read_text(encoding="utf-8"))
            m["id"] = "com.example.run"
            (proj / "manifest.json").write_text(json.dumps(m))
            (proj / "resources").mkdir()
            (proj / "resources" / "r.txt").write_text("r")
            ref = Path(tmp) / "refdistro"
            (ref / "scripts").mkdir(parents=True)
            runner = ref / "scripts" / "emulator-run.sh"
            runner.write_text(
                "#!/usr/bin/env bash\n"
                "printf '%s\\n' \"$@\" > \"$(dirname \"$0\")/../runner-args.txt\"\n"
                "exit 0\n")
            runner.chmod(0o755)
            r = run_cli("run", str(proj), "--profile", "emulator",
                        "--timeout", "7", "--display", "sdl", "--keep", "--json",
                        env={"PLAYOS_SDK": str(sdk), "PLAYOS_REFDISTRO": str(ref)})
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["profile"], "emulator")
            self.assertTrue(payload["payload"].endswith("game-payload"))
            payload_dir = Path(payload["payload"])
            self.assertTrue((payload_dir / "bin" / "game").is_file())
            self.assertTrue((payload_dir / "manifest.json").is_file())
            self.assertTrue((payload_dir / "resources" / "r.txt").is_file())
            args = (ref / "runner-args.txt").read_text().splitlines()
            self.assertIn("--game-dir", args)
            self.assertIn("--game-id", args)
            self.assertIn("com.example.run", args)
            self.assertIn("--timeout=7", args)
            self.assertIn("--display=sdl", args)
            self.assertIn("--keep", args)

    def test_test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = make_fake_sdk(tmp, {"build-device.sh": ARTIFACT_SCRIPT,
                                      "build-desktop.sh": ARTIFACT_SCRIPT})
            proj = make_project(tmp)
            r = run_cli("test", str(proj), "--json", env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["profiles_tested"], ["device", "desktop"])
            self.assertTrue(all(x["ok"] for x in payload["results"]))
        with tempfile.TemporaryDirectory() as tmp:
            sdk = make_fake_sdk(tmp, {"build-device.sh": ARTIFACT_SCRIPT,
                                      "build-desktop.sh": ARTIFACT_SCRIPT})
            proj = make_project(tmp, build_system="meson")
            r = run_cli("test", str(proj), "--json", env={"PLAYOS_SDK": str(sdk)})
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertEqual(payload["profiles_tested"], ["device", "desktop"])


class TestDoctor(unittest.TestCase):
    def _make_sdk(self, tmp):
        sdk = Path(tmp) / "doctor-sdk"
        (sdk / "toolchain" / "bin").mkdir(parents=True)
        gcc = sdk / "toolchain" / "bin" / "x86_64-buildroot-linux-musl-gcc"
        gcc.write_text("#!/bin/sh\n")
        gcc.chmod(0o755)
        (sdk / "pkgconfig").mkdir()
        (sdk / "pkgconfig" / "playos.pc").write_text("Name: playos\n")
        (sdk / "include" / "playos").mkdir(parents=True)
        (sdk / "include" / "playos" / "playos.h").write_text(
            "#define PLAYOS_API_VERSION 1\n#define PLAYOS_API_VERSION_MINOR 7\n")
        (sdk / "desktop" / "install" / "lib").mkdir(parents=True)
        (sdk / "desktop" / "install" / "lib" / "libplayos.so").write_text("")
        return sdk

    def _stub_bin(self, tmp, names):
        bindir = Path(tmp) / "stub-bin"
        bindir.mkdir()
        for name in names:
            p = bindir / name
            p.write_text("#!/bin/sh\nexit 0\n")
            p.chmod(0o755)
        return bindir

    def test_doctor_missing_sdk(self):
        r = run_cli_python("doctor", "--json",
                           env={"PLAYOS_SDK": "/nonexistent/playos-sdk"})
        self.assertEqual(r.returncode, 1)
        payload = json.loads(r.stdout)
        self.assertFalse(payload["ok"])
        self.assertIn("sdk_root", [c["name"] for c in payload["checks"] if not c["ok"]])

    def test_doctor_ok_with_stubs(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = self._make_sdk(tmp)
            bindir = self._stub_bin(tmp, [
                "cmake", "pkg-config", "meson", "ninja", "wayland-scanner",
                "glslangValidator", "cc"])
            r = run_cli_python("doctor", "--json", env={
                "PLAYOS_SDK": str(sdk),
                "PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR),
                "PATH": str(bindir),
            })
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["ok"])
            checks = {c["name"]: c for c in payload["checks"]}
            self.assertTrue(checks["pkgconfig_isolation"]["ok"])
            self.assertTrue(checks["templates"]["ok"])

    def test_doctor_missing_required_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = self._make_sdk(tmp)
            bindir = self._stub_bin(tmp, ["pkg-config"])
            r = run_cli_python("doctor", "--json", env={
                "PLAYOS_SDK": str(sdk),
                "PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR),
                "PATH": str(bindir),
            })
            self.assertEqual(r.returncode, 1)
            payload = json.loads(r.stdout)
            checks = {c["name"]: c for c in payload["checks"]}
            self.assertFalse(checks["host_cmake"]["ok"])
            self.assertTrue(checks["host_cmake"]["required"])


if __name__ == "__main__":
    unittest.main()
