#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for the Sprint 135 desktop-hosted session CLI.

Stdlib only; uses fake session runtime binaries under PLAYOS_SESSION_BIN:
    python3 -m unittest discover -s sdk/tests -v
"""

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SDK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SDK / "py"))

from playos_cli import build, session  # noqa: E402

FAKE_SESSION = """#!/usr/bin/env python3
import os, signal, sys, time
from pathlib import Path
args = sys.argv[1:]
runtime = Path(args[args.index("--runtime-dir") + 1])
data = Path(args[args.index("--data-dir") + 1])
runtime.mkdir(parents=True, exist_ok=True)
(runtime / "control.sock").write_text("x")
(runtime / "compositor.sock").write_text("x")
Path(os.environ["FAKE_OUT"] + "/session.args").write_text(" ".join(args))
Path(os.environ["FAKE_OUT"] + "/session.env").write_text(
    "PLAYOS_SESSION=" + os.environ.get("PLAYOS_SESSION", "") + "\\n")
stop = [False]
signal.signal(signal.SIGTERM, lambda *a: stop.__setitem__(0, True))
while not stop[0]:
    time.sleep(0.05)
sys.exit(0)
"""

FAKE_COMPOSITOR = """#!/usr/bin/env python3
import os, signal, sys, time
from pathlib import Path
out = Path(os.environ["FAKE_OUT"])
runtime = Path(os.environ["XDG_RUNTIME_DIR"])
(runtime / "compositor-ready").write_text("ready")
out.joinpath("compositor.env").write_text(
    "WLR_WL_OUTPUTS=" + os.environ.get("WLR_WL_OUTPUTS", "") + "\\n" +
    "PLAYOS_BACKEND=" + os.environ.get("PLAYOS_BACKEND", "") + "\\n" +
    "WAYLAND_DISPLAY=" + os.environ.get("WAYLAND_DISPLAY", "") + "\\n")
stop = [False]
signal.signal(signal.SIGTERM, lambda *a: stop.__setitem__(0, True))
while not stop[0]:
    time.sleep(0.05)
sys.exit(0)
"""

FAKE_SHELL = """#!/usr/bin/env python3
import os, signal, sys, time
from pathlib import Path
out = Path(os.environ["FAKE_OUT"])
out.joinpath("shell.env").write_text(
    "WAYLAND_DISPLAY=" + os.environ.get("WAYLAND_DISPLAY", "") + "\\n" +
    "PLAYOS_SESSION=" + os.environ.get("PLAYOS_SESSION", "") + "\\n")
print("entering main loop", flush=True)
stop = [False]
signal.signal(signal.SIGTERM, lambda *a: stop.__setitem__(0, True))
while not stop[0]:
    time.sleep(0.05)
sys.exit(0)
"""

FAKE_OVERLAY = """#!/usr/bin/env python3
import signal, sys, time
stop = [False]
signal.signal(signal.SIGTERM, lambda *a: stop.__setitem__(0, True))
while not stop[0]:
    time.sleep(0.05)
sys.exit(0)
"""


def write_exe(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class SessionCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="s135-cli-"))
        self.bins = self.tmp / "bins"
        write_exe(self.bins / "playos-session", FAKE_SESSION)
        write_exe(self.bins / "playos-compositor", FAKE_COMPOSITOR)
        write_exe(self.bins / "playos-shell", FAKE_SHELL)
        write_exe(self.bins / "playos-overlay", FAKE_OVERLAY)
        self.parent_rt = self.tmp / "parent-rt"
        self.parent_rt.mkdir()
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.env = dict(os.environ)
        self.env.update({
            "PLAYOS_SESSION_BIN": str(self.bins),
            "PLAYOS_SESSION_ROOT": str(self.tmp / "session"),
            "XDG_RUNTIME_DIR": str(self.parent_rt),
            "WAYLAND_DISPLAY": "wayland-0",
            "FAKE_OUT": str(self.out),
            "PLAYOS_SDK": str(SDK),
        })
        for key in ("PLAYOS_RUNTIME_DIR", "PLAYOS_DATA_DIR"):
            self.env.pop(key, None)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_parent_display(self):
        env = dict(self.env)
        env.pop("WAYLAND_DISPLAY", None)
        with self.assertRaises(Exception) as ctx:
            session.resolve_parent_display(env)
        self.assertEqual(getattr(ctx.exception, "code", None),
                         "no_wayland_display")

    def test_parent_display_absolute(self):
        self.assertEqual(session.resolve_parent_display(self.env),
                         str(self.parent_rt / "wayland-0"))
        env = dict(self.env)
        env["WAYLAND_DISPLAY"] = "/abs/wayland-9"
        self.assertEqual(session.resolve_parent_display(env), "/abs/wayland-9")

    def test_parse_size(self):
        self.assertEqual(session._parse_size(None), (1280, 720))
        self.assertEqual(session._parse_size("1920x1080"), (1920, 1080))
        with self.assertRaises(Exception) as ctx:
            session._parse_size("wide")
        self.assertEqual(getattr(ctx.exception, "code", None), "usage")
        with self.assertRaises(Exception):
            session._parse_size("10x10")

    def test_session_paths_override(self):
        root, runtime, data = session.session_paths(self.env)
        self.assertEqual(root, self.tmp / "session")
        self.assertEqual(runtime, self.tmp / "session" / "run")
        self.assertEqual(data, self.tmp / "session" / "data")
        env = dict(self.env)
        env["PLAYOS_RUNTIME_DIR"] = "/tmp/r"
        env["PLAYOS_DATA_DIR"] = "/tmp/d"
        _, runtime, data = session.session_paths(env)
        self.assertEqual(runtime, Path("/tmp/r"))
        self.assertEqual(data, Path("/tmp/d"))

    def test_run_session_fake_runtime(self):
        payload = session.run_session(timeout=1, sdk_root=SDK,
                                      env=self.env, json_mode=True)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["profile"], "session")
        self.assertEqual(payload["size"], "1280x720")
        self.assertEqual(payload["display"], str(self.parent_rt / "wayland-0"))
        for name in ("session", "compositor", "shell"):
            self.assertIn(name, payload["pids"])
            self.assertEqual(payload["exit_codes"][name], 0)
        comp_env = (self.out / "compositor.env").read_text()
        self.assertIn("WLR_WL_OUTPUTS=PlayOS:1280x720", comp_env)
        self.assertIn("PLAYOS_BACKEND=wayland", comp_env)
        self.assertIn(f"WAYLAND_DISPLAY={self.parent_rt / 'wayland-0'}",
                      comp_env)
        shell_env = (self.out / "shell.env").read_text()
        self.assertIn("WAYLAND_DISPLAY=playos-0", shell_env)
        self.assertIn("PLAYOS_SESSION=1", shell_env)
        # session.pid removed on exit
        self.assertFalse((self.tmp / "session" / "run" / "session.pid").exists())

    def test_run_session_size_and_no_overlay(self):
        payload = session.run_session(timeout=1, sdk_root=SDK, env=self.env,
                                      size="960x540", no_overlay=True,
                                      json_mode=True)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["size"], "960x540")
        self.assertTrue(payload["no_overlay"])
        self.assertIn("--no-overlay",
                      (self.out / "session.args").read_text())
        self.assertIn("WLR_WL_OUTPUTS=PlayOS:960x540",
                      (self.out / "compositor.env").read_text())

    def test_stages_project_payload(self):
        proj = self.tmp / "proj"
        write_exe(proj / "build-session" / "bin" / "game",
                  "#!/bin/sh\nexit 0\n")
        (proj / "manifest.json").write_text(json.dumps({
            "id": "com.test.staged", "name": "Staged", "version": "1.0.0",
            "executable": "bin/game", "api_version": 1, "graphics": "none",
            "architecture": "x86_64",
        }))
        (proj / "assets").mkdir()
        (proj / "assets" / "icon.png").write_bytes(b"png")
        payload = session.run_session(project=proj, timeout=1, sdk_root=SDK,
                                      env=self.env, json_mode=True)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["game_id"], "com.test.staged")
        dest = self.tmp / "session" / "data" / "games" / "com.test.staged"
        self.assertTrue((dest / "bin" / "game").is_file())
        self.assertTrue((dest / "manifest.json").is_file())
        self.assertTrue((dest / "assets" / "icon.png").is_file())
        self.assertFalse(payload["launched"])

    def test_plan_build_session_profile(self):
        proj = self.tmp / "proj"
        proj.mkdir()
        (proj / "CMakeLists.txt").write_text("project(x C)\n")
        plan = build.plan_build(proj, "session", sdk_root=SDK,
                                env=self.env)
        self.assertEqual(plan["script"], str(SDK / "scripts"
                                             / "build-session.sh"))
        self.assertIn("build-session", plan["build_dir"])

    def test_rust_zig_session_unsupported(self):
        for marker in ("Cargo.toml", "build.zig"):
            proj = self.tmp / f"proj-{marker}"
            proj.mkdir()
            (proj / marker).write_text("")
            with self.assertRaises(Exception) as ctx:
                build.plan_build(proj, "session", sdk_root=SDK, env=self.env)
            self.assertEqual(getattr(ctx.exception, "code", None),
                             "unsupported_profile")


if __name__ == "__main__":
    unittest.main()


FAKE_SHELL_SHOT = """#!/usr/bin/env python3
import os, signal, struct, sys, time, zlib
from pathlib import Path
print("entering main loop", flush=True)
data = Path(os.environ["PLAYOS_DATA_DIR"])
logdir = data / "log"
logdir.mkdir(parents=True, exist_ok=True)
sdir = data / "profiles" / "default" / "screenshots"
sdir.mkdir(parents=True, exist_ok=True)
log = logdir / "shell.log"

def make_png(w, h):
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    def chunk(t, d):
        return (struct.pack(">I", len(d)) + t + d
                + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff))
    return (b"\\x89PNG\\r\\n\\x1a\\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IEND", b""))

def on_usr1(sig, frame):
    mode = os.environ.get("FAKE_SHOT_MODE", "ok")
    if mode == "timeout":
        return
    if mode == "fail":
        with open(log, "a") as f:
            f.write("screenshot -> /nonexistent.png (ok=0)\\n")
        return
    w = int(os.environ.get("FAKE_SHOT_W", "128"))
    h = int(os.environ.get("FAKE_SHOT_H", "64"))
    target = sdir / "playos-123.png"
    target.write_bytes(make_png(w, h))
    with open(log, "a") as f:
        f.write("screenshot -> " + str(target) + " (ok=1)\\n")

signal.signal(signal.SIGUSR1, on_usr1)
stop = [False]
signal.signal(signal.SIGTERM, lambda *a: stop.__setitem__(0, True))
while not stop[0]:
    time.sleep(0.05)
sys.exit(0)
"""


class SessionScreenshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="s137-shot-"))
        self.bins = self.tmp / "bins"
        write_exe(self.bins / "playos-session", FAKE_SESSION)
        write_exe(self.bins / "playos-compositor", FAKE_COMPOSITOR)
        write_exe(self.bins / "playos-shell", FAKE_SHELL_SHOT)
        write_exe(self.bins / "playos-overlay", FAKE_OVERLAY)
        self.parent_rt = self.tmp / "parent-rt"
        self.parent_rt.mkdir()
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.root = self.tmp / "session"
        self.env = dict(os.environ)
        for key in ("PLAYOS_RUNTIME_DIR", "PLAYOS_DATA_DIR", "PLAYOS_SDK"):
            self.env.pop(key, None)
        self.env.update({
            "PLAYOS_SESSION_BIN": str(self.bins),
            "PLAYOS_SESSION_ROOT": str(self.root),
            "XDG_RUNTIME_DIR": str(self.parent_rt),
            "WAYLAND_DISPLAY": "wayland-0",
            "FAKE_OUT": str(self.out),
            "PLAYOS_SDK": str(SDK),
            "PYTHONDONTWRITEBYTECODE": "1",
        })

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, *args, extra_env=None):
        env = dict(self.env)
        if extra_env:
            env.update(extra_env)
        return subprocess.run([str(SDK / "bin" / "playos"), *args],
                              capture_output=True, text=True, env=env,
                              timeout=30)

    def test_screenshot_capture_success(self):
        shot = self.tmp / "out" / "shot.png"
        r = self._run("session", "--screenshot", str(shot),
                      "--screenshot-timeout", "5", "--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        payload = json.loads(r.stdout)
        self.assertTrue(payload["ok"])
        meta = payload["screenshot"]
        self.assertEqual(meta["path"], str(shot))
        self.assertEqual(meta["width"], 128)
        self.assertEqual(meta["height"], 64)
        self.assertEqual(meta["captured_by"], "shell")
        self.assertTrue(shot.is_file())
        raw = shot.read_bytes()
        self.assertEqual(meta["bytes"], len(raw))
        self.assertEqual(meta["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertIn("profiles/default/screenshots/playos-123.png",
                      meta["source_path"])
        for name in ("session", "compositor", "shell"):
            self.assertEqual(payload["exit_codes"][name], 0)

    def test_screenshot_timeout_and_failure(self):
        shot = self.tmp / "shot-timeout.png"
        r = self._run("session", "--screenshot", str(shot),
                      "--screenshot-timeout", "1", "--json",
                      extra_env={"FAKE_SHOT_MODE": "timeout"})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        err = json.loads(r.stdout)
        self.assertFalse(err["ok"])
        self.assertEqual(err["error"]["code"], "screenshot_timeout")
        self.assertFalse(shot.exists())
        shot2 = self.tmp / "shot-fail.png"
        r = self._run("session", "--screenshot", str(shot2),
                      "--screenshot-timeout", "5", "--json",
                      extra_env={"FAKE_SHOT_MODE": "fail"})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        err = json.loads(r.stdout)
        self.assertEqual(err["error"]["code"], "screenshot_failed")
        self.assertFalse(shot2.exists())

    def test_screenshot_metadata_matches_png_header(self):
        shot = self.tmp / "sized.png"
        r = self._run("session", "--screenshot", str(shot),
                      "--screenshot-timeout", "5", "--json",
                      extra_env={"FAKE_SHOT_W": "320", "FAKE_SHOT_H": "180"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        meta = json.loads(r.stdout)["screenshot"]
        self.assertEqual((meta["width"], meta["height"]), (320, 180))
