#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for Sprint 139: generated-game acceptance tier."""

import hashlib
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path

SDK = Path(__file__).resolve().parents[1]
PLAYOS = SDK / "bin" / "playos"
FIXTURES = SDK / "tests" / "fixtures"
sys.path.insert(0, str(SDK / "py"))

from playos_cli import acceptance, assetgen, mcp  # noqa: E402

HAS_REAL_SESSION = bool(shutil.which("weston")) and (
    SDK / "session" / "bin" / "playos-session").is_file()


def run_cli(*args, env=None, cwd=None):
    e = os.environ.copy()
    for key in ("PLAYOS_SDK", "PLAYOS_TEMPLATES_DIR", "PLAYOS_REFDISTRO",
                "PLAYOS_DEV_KEY", "SOURCE_DATE_EPOCH", "DISPLAY", "WAYLAND_DISPLAY",
                "XDG_RUNTIME_DIR", "PLAYOS_SESSION_ROOT"):
        e.pop(key, None)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        e.update(env)
    return subprocess.run([str(PLAYOS), *args], capture_output=True, text=True,
                          env=e, cwd=cwd)


def make_png(path, w=32, h=32):
    data = bytearray()
    for y in range(h):
        for x in range(w):
            data.extend(bytes(((x * 7 + y * 13) % 256, (x * 3) % 256,
                               (y * 5) % 256, 255)))
    blob = assetgen.encode_png(w, h, bytes(data))
    Path(path).write_bytes(blob)
    return blob


FAKE_CLI = r'''#!/usr/bin/env python3
import json, os, shutil, struct, sys, hashlib
from pathlib import Path
args = [a for a in sys.argv[1:] if a != "--json"]
def opt(name, default=None):
    if name in args:
        i = args.index(name)
        return args[i + 1] if i + 1 < len(args) else default
    return default
mode = os.environ.get("FAKE_ACCEPT_MODE", "ok")
state = Path(os.environ.get("FAKE_ACCEPT_STATE", "/tmp"))
def out(obj, rc=0):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.exit(rc)
cmd = args[0]
if cmd == "build":
    if mode == "fail-build":
        out({"ok": False, "error": {"code": "build_failed", "message": "fake build failed"}}, 1)
    bdir = Path(opt("--build-dir", str(state / "build-session")))
    bdir.mkdir(parents=True, exist_ok=True)
    art = bdir / "bin" / "game"
    art.parent.mkdir(parents=True, exist_ok=True)
    art.write_text("#!/bin/sh\nexit 0\n")
    art.chmod(0o755)
    out({"ok": True, "profile": "session", "abi": "glibc", "artifact": str(art),
         "build_dir": str(bdir), "size": art.stat().st_size})
if cmd == "session":
    if mode == "crash-session":
        out({"ok": False, "error": {"code": "game_start_timeout",
                                     "message": "timed out waiting for GameStarted"}}, 1)
    shot = Path(opt("--screenshot"))
    root = Path(os.environ.get("PLAYOS_SESSION_ROOT", str(state / "session")))
    logdir = root / "data" / "log"
    logdir.mkdir(parents=True, exist_ok=True)
    (logdir / "shell.log").write_text("entering main loop\nasync: game started\nscreenshot requested (SIGUSR1)\nscreenshot -> " + str(shot) + " (ok=1)\n")
    (logdir / "session.log").write_text("GameSurfaceReady from compositor\nGameStarted\n")
    (logdir / "compositor.log").write_text("foreground SHELL_FOREGROUND -> GAME_FOREGROUND\n")
    if mode == "bad-png":
        shot.parent.mkdir(parents=True, exist_ok=True)
        shot.write_bytes(b"not a png")
        out({"ok": True, "launched": True, "display": "fake",
             "exit_codes": {"session": 0, "compositor": 0, "shell": 0},
             "screenshot": {"path": str(shot), "width": 32, "height": 32,
                            "bytes": 7, "sha256": "deadbeef", "captured_by": "shell"}})
    shot.parent.mkdir(parents=True, exist_ok=True)
    src = Path(os.environ["FAKE_PNG_SRC"])
    shutil.copy2(str(src), str(shot))
    data = shot.read_bytes()
    w, h = struct.unpack(">II", data[16:24])
    out({"ok": True, "launched": True, "display": "fake",
         "exit_codes": {"session": 0, "compositor": 0, "shell": 0},
         "screenshot": {"path": str(shot), "width": w, "height": h,
                        "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                        "captured_by": "shell"}})
if cmd == "pkg" and len(args) > 1 and args[1] == "package":
    if mode == "fail-package":
        out({"ok": False, "error": {"code": "manifest_executable_missing",
                                     "message": "fake package failure"}}, 1)
    outpath = Path(args[3])
    outpath.parent.mkdir(parents=True, exist_ok=True)
    outpath.write_bytes(b"fakegpk")
    out({"ok": True, "app_id": "com.example.fake", "version": "1.0.0", "files": 1,
         "size": 7, "sha256": "a" * 64, "merkle_root": "b" * 64,
         "public_key_b64": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="})
if cmd == "pkg" and len(args) > 1 and args[1] == "verify":
    out({"ok": True, "app_id": "com.example.fake", "files": 1, "checks": []})
out({"ok": False, "error": {"code": "usage", "message": "fake cli: " + " ".join(args)}}, 2)
'''


def make_fake_cli(tmp):
    cli = Path(tmp) / "fake-playos"
    cli.write_text(FAKE_CLI, encoding="utf-8")
    cli.chmod(0o755)
    return cli


def make_fake_weston(tmp):
    bindir = Path(tmp) / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    weston = bindir / "weston"
    weston.write_text('''#!/bin/sh
for arg in "$@"; do
    case "$arg" in
        --socket=*) sock="${arg#--socket=}" ;;
    esac
done
: > "$XDG_RUNTIME_DIR/${sock:-wayland-0}"
while true; do sleep 1; done
''', encoding="utf-8")
    weston.chmod(0o755)
    return bindir


class ScreenshotValidationTests(unittest.TestCase):
    def test_valid_and_invalid_screenshots(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "shot.png"
            make_png(p, 32, 32)
            ok, msg, info = acceptance.validate_screenshot(p, 32, 32)
            self.assertTrue(ok, msg)
            self.assertEqual((info["width"], info["height"]), (32, 32))
            ok, msg, _ = acceptance.validate_screenshot(p, 33, 32)
            self.assertFalse(ok)
            self.assertIn("width", msg)
            small = Path(tmp) / "small.png"
            small.write_bytes(assetgen.encode_png(2, 2, b"\x00" * 16))
            ok, msg, _ = acceptance.validate_screenshot(small, 2, 2)
            self.assertFalse(ok)
            self.assertIn("too small", msg)
            bad = Path(tmp) / "bad.png"
            bad.write_bytes(b"not-a-png")
            ok, _, _ = acceptance.validate_screenshot(bad)
            self.assertFalse(ok)
            ok, _, _ = acceptance.validate_screenshot(Path(tmp) / "missing.png")
            self.assertFalse(ok)


class HeadlessDisplayTests(unittest.TestCase):
    def test_fake_headless_weston_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            bindir = make_fake_weston(tmp)
            env = {"PATH": f"{bindir}:/usr/bin:/bin"}
            disp = acceptance.HeadlessDisplay(env, timeout=5).start()
            try:
                self.assertEqual(disp.mode, "headless")
                self.assertEqual(disp.child_env["WAYLAND_DISPLAY"], "wayland-0")
                runtime = Path(disp.child_env["XDG_RUNTIME_DIR"])
                self.assertTrue((runtime / "wayland-0").exists())
                self.assertIsNotNone(disp.proc)
                pid = disp.proc.pid
                self.assertTrue(Path(f"/proc/{pid}").exists())
            finally:
                disp.stop()
            self.assertFalse(runtime.exists())
            self.assertFalse(Path(f"/proc/{pid}").exists())

    def test_parent_display_and_no_weston(self):
        env = {"WAYLAND_DISPLAY": "wayland-9", "XDG_RUNTIME_DIR": "/tmp/x"}
        disp = acceptance.HeadlessDisplay(env, timeout=1).start()
        self.assertEqual(disp.mode, "parent")
        self.assertIsNone(disp.proc)
        disp.stop()
        disp2 = acceptance.HeadlessDisplay({"PATH": "/nonexistent"}, timeout=1).start()
        self.assertEqual(disp2.mode, "parked")
        self.assertIn("weston", disp2.parked_reason)

    def test_weston_failure_is_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "bin"
            bindir.mkdir()
            w = bindir / "weston"
            w.write_text("#!/bin/sh\nexit 3\n")
            w.chmod(0o755)
            disp = acceptance.HeadlessDisplay({"PATH": str(bindir)}, timeout=2)
            with self.assertRaises(acceptance.StepError) as ctx:
                disp.start()
            self.assertEqual(ctx.exception.code, "weston_start_failed")
            self.assertIsNone(disp.runtime_dir)


class AcceptanceStepTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="s139-")
        self.root = Path(self.tmp.name)
        self.png = self.root / "set.png"
        make_png(self.png, 32, 32)
        self.cli = make_fake_cli(self.root)
        self.state = self.root / "state"
        self.env = {"FAKE_ACCEPT_STATE": str(self.state),
                    "FAKE_PNG_SRC": str(self.png),
                    "PATH": f"{make_fake_weston(self.root)}:/usr/bin:/bin"}

    def tearDown(self):
        self.tmp.cleanup()

    def run_acc(self, project=None, **kw):
        env = dict(self.env)
        env.update(kw.pop("env", {}))
        project = project or (FIXTURES / "good")
        return acceptance.run_acceptance(
            project, sdk_root=SDK, env=env, cli_bin=self.cli,
            timeout=kw.pop("timeout", 5.0), **kw)

    def test_good_acceptance_passes_with_fake_cli(self):
        shot = self.root / "shot.png"
        acc = self.run_acc(screenshot=str(shot), report_path=str(self.root / "r.json"))
        self.assertEqual(acc["schema"], "playos-acceptance-v1")
        self.assertTrue(acc["ok"])
        self.assertTrue(acc["completed"])
        self.assertEqual([s["id"] for s in acc["steps"]],
                         list(acceptance.STEP_IDS))
        by_id = {s["id"]: s for s in acc["steps"]}
        for sid in ("validate", "check", "asset_check", "build:session",
                    "session_smoke", "screenshot", "package_verify"):
            self.assertEqual(by_id[sid]["status"], "pass", sid)
        self.assertEqual(by_id["host_profile"]["status"], "parked")
        self.assertFalse(by_id["host_profile"]["required"])
        self.assertEqual(acc["artifacts"]["screenshot"], str(shot))
        self.assertEqual(acc["artifacts"]["report"], str(self.root / "r.json"))
        self.assertEqual(acceptance.acceptance_tier(acc), "pass")
        # project source tree untouched (no build dirs left in the project)
        self.assertFalse((FIXTURES / "good" / "build-session").exists())

    def test_parked_display_and_require_session(self):
        env = {"PATH": "/nonexistent"}
        acc = self.run_acc(screenshot=str(self.root / "s.png"), env=env)
        by_id = {s["id"]: s for s in acc["steps"]}
        self.assertEqual(by_id["session_smoke"]["status"], "parked")
        self.assertEqual(by_id["screenshot"]["status"], "parked")
        self.assertTrue(by_id["session_smoke"]["required"])
        self.assertTrue(acc["ok"])
        self.assertFalse(acc["completed"])
        self.assertEqual(acceptance.acceptance_tier(acc), "parked")
        self.assertTrue(any(p.startswith("session_smoke:") for p in acc["parked"]))
        acc2 = self.run_acc(screenshot=str(self.root / "s2.png"), env=env,
                            require_session=True)
        by_id2 = {s["id"]: s for s in acc2["steps"]}
        self.assertEqual(by_id2["session_smoke"]["status"], "fail")
        self.assertEqual(by_id2["screenshot"]["status"], "fail")
        self.assertIn("--require-session", by_id2["session_smoke"]["message"])
        self.assertFalse(acc2["ok"])
        self.assertEqual(acceptance.acceptance_tier(acc2), "fail")

    def test_broken_fixtures_static_and_step_failures(self):
        acc = self.run_acc(project=FIXTURES / "broken-bad-manifest",
                           screenshot=str(self.root / "x.png"))
        by_id = {s["id"]: s for s in acc["steps"]}
        self.assertEqual(by_id["validate"]["status"], "fail")
        self.assertEqual(by_id["check"]["status"], "fail")
        self.assertEqual(by_id["build:session"]["status"], "skip")
        self.assertFalse(acc["ok"])
        acc2 = self.run_acc(project=FIXTURES / "broken-forbidden",
                            screenshot=str(self.root / "y.png"))
        by_id2 = {s["id"]: s for s in acc2["steps"]}
        self.assertEqual(by_id2["validate"]["status"], "pass")
        self.assertEqual(by_id2["check"]["status"], "fail")
        self.assertEqual(by_id2["asset_check"]["status"], "pass")
        self.assertFalse(acc2["ok"])
        # fake session failure and bad package path
        acc3 = self.run_acc(screenshot=str(self.root / "z.png"),
                            env={"FAKE_ACCEPT_MODE": "crash-session"})
        by_id3 = {s["id"]: s for s in acc3["steps"]}
        self.assertEqual(by_id3["build:session"]["status"], "pass")
        self.assertEqual(by_id3["session_smoke"]["status"], "fail")
        self.assertEqual(by_id3["screenshot"]["status"], "skip")
        self.assertEqual(by_id3["package_verify"]["status"], "pass")
        self.assertFalse(acc3["ok"])
        acc4 = self.run_acc(screenshot=str(self.root / "p.png"),
                            env={"FAKE_ACCEPT_MODE": "fail-package"})
        by_id4 = {s["id"]: s for s in acc4["steps"]}
        self.assertEqual(by_id4["package_verify"]["status"], "fail")
        self.assertFalse(acc4["ok"])
        # corrupt PNG from session must fail screenshot validation
        acc5 = self.run_acc(screenshot=str(self.root / "b.png"),
                            env={"FAKE_ACCEPT_MODE": "bad-png"})
        by_id5 = {s["id"]: s for s in acc5["steps"]}
        self.assertEqual(by_id5["session_smoke"]["status"], "pass")
        self.assertEqual(by_id5["screenshot"]["status"], "fail")
        self.assertFalse(acc5["ok"])

    def test_failure_hint_without_report_command(self):
        acc = self.run_acc(project=FIXTURES / "broken-bad-manifest",
                           screenshot=str(self.root / "h.png"))
        self.assertTrue(acc["warnings"])
        self.assertIn("playos explain", acc["warnings"][-1])

    def test_mcp_sdk_test_acceptance_schema(self):
        tool = next(t for t in mcp.TOOLS if t["name"] == "sdk_test")
        props = tool["inputSchema"]["properties"]
        for key in ("acceptance", "acceptance_timeout", "screenshot",
                    "screenshot_dir", "require_session", "keep"):
            self.assertIn(key, props)
        self.assertEqual(len(mcp.TOOLS), 18)

    def test_mcp_sdk_test_acceptance_result_parity(self):
        env = {"PATH": f"{make_fake_weston(self.root)}:/usr/bin:/bin"}
        payload = mcp.call_tool(
            "sdk_test",
            {"dir": str(FIXTURES / "broken-bad-manifest"), "acceptance": True},
            env=env)
        self.assertEqual(payload["schema"], "playos-test-report-v1")
        self.assertEqual(payload["acceptance"]["schema"], "playos-acceptance-v1")
        self.assertEqual(payload["tiers"]["acceptance"], "fail")
        self.assertEqual(payload["acceptance"]["steps"][0]["id"], "validate")


class RealCliAcceptanceTests(unittest.TestCase):
    def test_static_failure_cli_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.json"
            r = run_cli("test", str(FIXTURES / "broken-bad-manifest"),
                        "--acceptance", "--report", str(report), "--json",
                        env={"PATH": f"{make_fake_weston(tmp)}:/usr/bin:/bin"})
            self.assertEqual(r.returncode, 1, r.stderr)
            payload = json.loads(r.stdout)
            self.assertEqual(payload["acceptance"]["schema"], "playos-acceptance-v1")
            self.assertEqual(payload["tiers"]["acceptance"], "fail")
            self.assertFalse(payload["ok"])
            self.assertEqual(json.loads(report.read_text(encoding="utf-8")), payload)
            by_id = {s["id"]: s for s in payload["acceptance"]["steps"]}
            self.assertEqual(by_id["validate"]["status"], "fail")

    def test_parked_cli_without_weston(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bindir = root / "bin"
            bindir.mkdir()
            os.symlink(sys.executable, str(bindir / "python3"))
            fake_sdk = root / "fake-sdk"
            (fake_sdk / "bin").mkdir(parents=True)
            cli = fake_sdk / "bin" / "playos"
            cli.write_text(FAKE_CLI, encoding="utf-8")
            cli.chmod(0o755)
            png = root / "set.png"
            make_png(png, 32, 32)
            env = {"PATH": str(bindir), "PLAYOS_SDK": str(fake_sdk),
                   "FAKE_ACCEPT_STATE": str(root / "state"),
                   "FAKE_PNG_SRC": str(png)}
            r = run_cli("test", str(FIXTURES / "good"), "--acceptance",
                        "--acceptance-timeout", "2", "--json", env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            payload = json.loads(r.stdout)
            steps = {s["id"]: s for s in payload["acceptance"]["steps"]}
            self.assertEqual(steps["session_smoke"]["status"], "parked")
            self.assertEqual(steps["screenshot"]["status"], "parked")
            self.assertFalse(payload["acceptance"]["completed"])
            self.assertEqual(payload["tiers"]["acceptance"], "parked")
            r2 = run_cli("test", str(FIXTURES / "good"), "--acceptance",
                         "--acceptance-timeout", "2", "--require-session", "--json",
                         env=env)
            self.assertEqual(r2.returncode, 1, r2.stdout + r2.stderr)
            payload2 = json.loads(r2.stdout)
            self.assertEqual(payload2["tiers"]["acceptance"], "fail")

    @unittest.skipUnless(HAS_REAL_SESSION, "weston/session payload unavailable")
    def test_real_acceptance_good_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            shot = Path(tmp) / "shot.png"
            report = Path(tmp) / "report.json"
            before = hashlib.sha256(
                b"".join(p.read_bytes() for p in sorted(
                    (FIXTURES / "good" / "src").glob("*")))).hexdigest()
            r = run_cli("test", str(FIXTURES / "good"), "--acceptance",
                        "--acceptance-timeout", "20", "--screenshot", str(shot),
                        "--report", str(report), "--json")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            payload = json.loads(r.stdout)
            self.assertEqual(payload["tiers"]["acceptance"], "pass")
            self.assertTrue(payload["acceptance"]["ok"])
            self.assertTrue(payload["acceptance"]["completed"])
            self.assertTrue(shot.is_file())
            info = next(s for s in payload["acceptance"]["steps"]
                        if s["id"] == "screenshot")["evidence"]
            self.assertEqual(info["width"], 1280)
            self.assertEqual(info["height"], 720)
            self.assertGreaterEqual(info["bytes"], 1024)
            after = hashlib.sha256(
                b"".join(p.read_bytes() for p in sorted(
                    (FIXTURES / "good" / "src").glob("*")))).hexdigest()
            self.assertEqual(before, after)
            self.assertFalse((FIXTURES / "good" / "build-session").exists())

    @unittest.skipUnless(HAS_REAL_SESSION, "weston/session payload unavailable")
    def test_real_broken_session_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = run_cli("test", str(FIXTURES / "broken-crash"), "--acceptance",
                        "--acceptance-timeout", "2", "--json",
                        env={"TMPDIR": tmp})
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            payload = json.loads(r.stdout)
            steps = {s["id"]: s for s in payload["acceptance"]["steps"]}
            self.assertEqual(steps["validate"]["status"], "pass")
            self.assertEqual(steps["build:session"]["status"], "pass")
            self.assertEqual(steps["session_smoke"]["status"], "fail")
            self.assertFalse(payload["ok"])


if __name__ == "__main__":
    unittest.main()
