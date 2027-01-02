#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for Sprint 123: dev watch loop, device queries, emulator fetch."""

import hashlib
import io
import json
import os
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

SDK_ROOT = Path(__file__).resolve().parents[1]
SDK_PY = SDK_ROOT / "py"
PLAYOS = SDK_ROOT / "bin" / "playos"
TESTS_DIR = Path(__file__).resolve().parent
for path in (str(SDK_PY), str(TESTS_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

from playos_cli import workbench  # noqa: E402
from test_playos_device import FakeDevd, TOKEN  # noqa: E402

ARTIFACT_SCRIPT = """#!/bin/sh
set -eu
proj="$1"
build="$2"
if [ -n "${BUILD_COUNT_FILE:-}" ]; then echo build >> "$BUILD_COUNT_FILE"; fi
if [ -n "${BUILD_FAIL_AFTER:-}" ] && [ -f "$BUILD_COUNT_FILE" ]; then
  n=$(wc -l < "$BUILD_COUNT_FILE")
  if [ "$n" -ge "$BUILD_FAIL_AFTER" ]; then echo "boom" >&2; exit 4; fi
fi
mkdir -p "$build/bin"
if [ -n "${GAME_SLEEP_SCRIPT:-}" ]; then
  cp "$GAME_SLEEP_SCRIPT" "$build/bin/game"
else
  printf '#!/bin/sh\\nexit 0\\n' > "$build/bin/game"
fi
chmod +x "$build/bin/game"
"""


def run_playos(*args, env=None, timeout=30):
    e = os.environ.copy()
    for key in ("PLAYOS_SDK", "PLAYOS_TEMPLATES_DIR", "PLAYOS_REFDISTRO",
                "PLAYOS_EMULATOR_IMAGE", "PLAYOS_EMULATOR_CACHE",
                "PLAYOS_DEV_TOKEN", "PLAYOS_DEV_KEY", "DISPLAY",
                "WAYLAND_DISPLAY"):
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


def make_fake_sdk(base, script=ARTIFACT_SCRIPT):
    sdk = Path(base) / "fake-sdk"
    scripts = sdk / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for name in ("build-desktop.sh", "build-device.sh"):
        p = scripts / name
        p.write_text(script, encoding="utf-8")
        p.chmod(0o755)
    return sdk


def make_project(base, name="proj", gid="com.example.devtest"):
    proj = Path(base) / name
    (proj / "assets").mkdir(parents=True)
    (proj / "src").mkdir()
    (proj / "assets" / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (proj / "src" / "main.c").write_text("int main(void){return 0;}\n",
                                         encoding="utf-8")
    (proj / "CMakeLists.txt").write_text("# fake project\n", encoding="utf-8")
    manifest = {
        "id": gid, "name": "Dev Test", "version": "1.0.0",
        "executable": "bin/game", "api_version": 1,
        "architecture": "x86_64", "graphics": "gles3",
        "description": "dev workbench test", "icon": "assets/icon.png",
    }
    (proj / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return proj


def direct(fake):
    return ["--host", "127.0.0.1", "--direct", "--port", str(fake.port),
            "--token", fake.token]


class ProfileBenchCrashTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.fake = FakeDevd()
        self.addCleanup(self.fake.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_profile_cli_json_downloads_and_no_token(self):
        out_json = self.base / "report.json"
        out_csv = self.base / "report.csv"
        p = run_playos("profile", "--seconds", "2", "--target", "shell",
                       "--target", "game:com.example.devtest",
                       "--label", "smoke", "--out", str(out_json),
                       "--csv", str(out_csv), "--json", *direct(self.fake))
        self.assertEqual(p.returncode, 0, p.stderr)
        d = parse_json(p)
        self.assertTrue(d["ok"])
        self.assertEqual(d["command"], "profile")
        self.assertEqual(d["report_id"], "p-fake-1")
        self.assertEqual(d["duration_ms"], 2000)
        self.assertEqual(d["summary"]["shell"]["fps_avg"], 7.4)
        self.assertEqual(d["downloaded_json"], str(out_json))
        self.assertEqual(d["downloaded_csv"], str(out_csv))
        self.assertIn(b'"report":1', out_json.read_bytes())
        self.assertIn(b"t_ms,role", out_csv.read_bytes())
        req = self.fake.profile_requests[-1]
        self.assertEqual(req["duration_ms"], 2000)
        self.assertEqual(req["targets"], ["shell", "game"])
        self.assertEqual(req["label"], "smoke")
        self.assertNotIn(TOKEN, p.stdout + p.stderr)

    def test_bench_and_crash_cli_json(self):
        p = run_playos("bench", "--duration-ms", "500", "--target", "shell",
                       "--json", *direct(self.fake))
        self.assertEqual(p.returncode, 0, p.stderr)
        d = parse_json(p)
        self.assertTrue(d["ok"])
        self.assertEqual(d["command"], "bench")
        self.assertEqual(d["fps_avg"], 7.4)
        self.assertEqual(self.fake.bench_requests[-1],
                         {"duration_ms": 500, "target": "shell"})
        p2 = run_playos("crash", "--lines", "50", "--json", *direct(self.fake))
        self.assertEqual(p2.returncode, 0, p2.stderr)
        c = parse_json(p2)
        self.assertTrue(c["ok"])
        self.assertEqual(c["command"], "crash")
        self.assertEqual(c["dmesg"], ["klog line"])
        self.assertEqual(self.fake.crash_requests[-1], {"lines": 50})
        self.assertNotIn(TOKEN, p.stdout + p.stderr + p2.stdout + p2.stderr)

    def test_capability_gating_and_usage(self):
        fake = FakeDevd(capabilities=["status", "push"])
        self.addCleanup(fake.stop)
        p = run_playos("profile", "--json", *direct(fake))
        self.assertEqual(p.returncode, 1)
        self.assertEqual(parse_json(p)["error"]["code"], "not_a_dev_device")
        self.assertEqual(fake.profile_requests, [])
        p2 = run_playos("profile", "--target", "bogus", "--json")
        self.assertEqual(p2.returncode, 2)
        self.assertEqual(parse_json(p2)["error"]["code"], "usage")
        p3 = run_playos("bench", "--duration-ms", "0", "--json")
        self.assertEqual(p3.returncode, 2)
        self.assertEqual(parse_json(p3)["error"]["code"], "usage")


class DevWatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.project = make_project(self.base)
        self.sdk = make_fake_sdk(self.base)
        self.count_file = self.base / "build-count.txt"

    def tearDown(self):
        self.tmp.cleanup()

    def _desktop_env(self, **extra):
        env = {
            "PLAYOS_SDK": str(self.sdk),
            "BUILD_COUNT_FILE": str(self.count_file),
            "DISPLAY": ":99",
        }
        env.update(extra)
        return env

    def _wait(self, predicate, timeout=8.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return True
            time.sleep(0.03)
        return False

    def _count(self):
        try:
            return len(self.count_file.read_text().splitlines())
        except OSError:
            return 0

    def test_dev_desktop_once_json(self):
        p = run_playos("dev", str(self.project), "--profile", "desktop",
                       "--once", "--json", env=self._desktop_env())
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = p.stdout.strip().splitlines()
        self.assertEqual(len(lines), 1, p.stdout)
        d = json.loads(lines[0])
        self.assertTrue(d["ok"])
        self.assertEqual(d["command"], "dev")
        self.assertEqual(d["profile"], "desktop")
        self.assertEqual(d["builds"], 1)
        self.assertEqual(d["stopped"], "once")
        self.assertTrue(d["iterations"][0]["ok"])
        self.assertIn("artifact", d["iterations"][0]["build"])
        self.assertEqual(self._count(), 1)

    def test_dev_desktop_watch_debounce_and_sigint(self):
        env = os.environ.copy()
        env.update(self._desktop_env())
        proc = subprocess.Popen(
            [sys.executable, str(PLAYOS), "dev", str(self.project),
             "--profile", "desktop", "--debounce-ms", "150", "--json"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        try:
            self.assertTrue(self._wait(lambda: self._count() >= 1),
                            "initial build did not run")
            src = self.project / "src" / "main.c"
            src.write_text("int main(void){return 1;}\n", encoding="utf-8")
            time.sleep(0.02)
            src.write_text("int main(void){return 2;}\n", encoding="utf-8")
            self.assertTrue(self._wait(lambda: self._count() >= 2),
                            "debounced rebuild did not run")
            time.sleep(0.25)
            self.assertEqual(self._count(), 2)
            proc.send_signal(signal.SIGINT)
            out, err = proc.communicate(timeout=10)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        self.assertEqual(proc.returncode, 0, err)
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), 1, out)
        d = json.loads(lines[0])
        self.assertTrue(d["ok"], d)
        self.assertEqual(d["builds"], 2)
        self.assertEqual(d["stopped"], "sigint")
        self.assertEqual([it["iteration"] for it in d["iterations"]], [1, 2])

    def test_dev_desktop_cleans_up_child(self):
        pid_file = self.base / "game.pid"
        sleeper = self.base / "sleeper.sh"
        sleeper.write_text(
            "#!/bin/sh\n"
            f"echo $$ > \"{pid_file}\"\n"
            "exec sleep 30\n", encoding="utf-8")
        sleeper.chmod(0o755)
        env = os.environ.copy()
        env.update(self._desktop_env(GAME_SLEEP_SCRIPT=str(sleeper),
                                     GAME_PID_FILE=str(pid_file)))
        proc = subprocess.Popen(
            [sys.executable, str(PLAYOS), "dev", str(self.project),
             "--profile", "desktop", "--debounce-ms", "100", "--json"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        try:
            self.assertTrue(self._wait(lambda: pid_file.is_file()))
            pid = int(pid_file.read_text().strip())
            proc.send_signal(signal.SIGINT)
            out, err = proc.communicate(timeout=10)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        self.assertEqual(proc.returncode, 0, err)
        d = json.loads(out.strip().splitlines()[-1])
        self.assertEqual(d["iterations"][0]["run"]["pid"], pid)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_dev_later_build_failure_reported_and_max_builds(self):
        env = os.environ.copy()
        env.update(self._desktop_env(BUILD_FAIL_AFTER="2"))
        proc = subprocess.Popen(
            [sys.executable, str(PLAYOS), "dev", str(self.project),
             "--profile", "desktop", "--debounce-ms", "100",
             "--max-builds", "2", "--json"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        try:
            self.assertTrue(self._wait(lambda: self._count() >= 1))
            (self.project / "src" / "main.c").write_text(
                "int main(void){return 3;}\n", encoding="utf-8")
            out, err = proc.communicate(timeout=10)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        self.assertEqual(proc.returncode, 1, err)
        d = json.loads(out.strip().splitlines()[-1])
        self.assertFalse(d["ok"])
        self.assertEqual(d["builds"], 2)
        self.assertEqual(d["stopped"], "max_builds")
        self.assertTrue(d["iterations"][0]["ok"])
        self.assertFalse(d["iterations"][1]["ok"])
        self.assertEqual(d["iterations"][1]["error"]["code"], "build_failed")

    def test_dev_device_once_and_replace_running(self):
        fake = FakeDevd()
        self.addCleanup(fake.stop)
        p = run_playos("dev", str(self.project), "--profile", "device",
                       "--once", "--json", env=self._desktop_env(),
                       *direct(fake))
        self.assertEqual(p.returncode, 0, p.stderr)
        d = parse_json(p)
        self.assertTrue(d["ok"])
        self.assertEqual(d["stopped"], "once")
        self.assertEqual(d["iterations"][0]["deploy"]["id"],
                         "com.example.devtest")
        self.assertFalse(fake.deploys[0]["replace_running"])
        self.assertIn("games_launch", fake.requests)
        p2 = run_playos("dev", str(self.project), "--profile", "device",
                        "--once", "--replace-running", "--json",
                        env=self._desktop_env(), *direct(fake))
        self.assertEqual(p2.returncode, 0, p2.stderr)
        self.assertTrue(fake.deploys[1]["replace_running"])

    def test_snapshot_ignores_build_and_git(self):
        (self.project / "build-desktop" / "bin").mkdir(parents=True)
        (self.project / "build-desktop" / "bin" / "game").write_text("x")
        (self.project / ".git").mkdir()
        (self.project / ".git" / "index").write_text("x")
        snap = workbench.snapshot_project(self.project)
        self.assertIn("src/main.c", snap)
        self.assertNotIn("build-desktop/bin/game", snap)
        self.assertNotIn(".git/index", snap)


class EmulatorFetchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.cache = self.base / "cache"

    def tearDown(self):
        self.tmp.cleanup()

    def _payload_dir(self, runner=None, parent=None):
        base = self.base if parent is None else Path(parent)
        root = base / "playos-emulator-0.3.52-linux-x86_64"
        (root / "scripts").mkdir(parents=True, exist_ok=True)
        (root / "output" / "emulator" / "images").mkdir(parents=True)
        runner_text = runner or "#!/bin/sh\nexit 0\n"
        r = root / "scripts" / "emulator-run.sh"
        r.write_text(runner_text, encoding="utf-8")
        r.chmod(0o755)
        (root / "output" / "emulator" / "images" / "bzImage").write_bytes(b"K")
        (root / "output" / "emulator" / "images" / "rootfs.cpio").write_bytes(b"I")
        return root

    def _tar_dir(self, root, out, top=None):
        with tarfile.open(out, "w:gz") as tf:
            tf.add(root, arcname=top or root.name)
        return out

    def _sha(self, path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def test_fetch_cache_reuse_and_force(self):
        tar = self._tar_dir(self._payload_dir(), self.base / "payload.tar.gz")
        sha = self._sha(tar)
        env = {"PLAYOS_EMULATOR_CACHE": str(self.cache)}
        p = run_playos("sdk", "fetch-emulator", str(tar), "--sha256", sha,
                       "--version", "0.3.52", "--json", env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        d = parse_json(p)
        self.assertTrue(d["ok"])
        self.assertEqual(d["command"], "sdk fetch-emulator")
        self.assertFalse(d["cached"])
        self.assertEqual(d["version"], "0.3.52")
        self.assertTrue(Path(d["runner"]).is_file())
        self.assertTrue((Path(d["images_dir"]) / "bzImage").is_file())
        self.assertEqual((self.cache / "current").read_text().strip(), "0.3.52")
        meta = json.loads((self.cache / "0.3.52" / "meta.json").read_text())
        self.assertEqual(meta["sha256"], sha)
        tar.unlink()
        p2 = run_playos("sdk", "fetch-emulator", str(tar), "--sha256", sha,
                        "--version", "0.3.52", "--json", env=env)
        self.assertEqual(p2.returncode, 0, p2.stderr)
        d2 = parse_json(p2)
        self.assertTrue(d2["cached"])
        p3 = run_playos("sdk", "fetch-emulator", str(tar), "--sha256", sha,
                        "--version", "0.3.52", "--force", "--json", env=env)
        self.assertEqual(p3.returncode, 1)
        self.assertEqual(parse_json(p3)["error"]["code"], "source_missing")

    def test_fetch_rejects_bad_sha_url_and_unsafe_archives(self):
        tar = self._tar_dir(self._payload_dir(), self.base / "payload.tar.gz")
        env = {"PLAYOS_EMULATOR_CACHE": str(self.cache)}
        p = run_playos("sdk", "fetch-emulator", str(tar),
                       "--sha256", "0" * 64, "--json", env=env)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(parse_json(p)["error"]["code"], "checksum_mismatch")
        self.assertFalse((self.cache / "current").exists())
        p2 = run_playos("sdk", "fetch-emulator", "ftp://example.com/x.tar.xz",
                        "--sha256", "0" * 64, "--json", env=env)
        self.assertEqual(p2.returncode, 2)
        self.assertEqual(parse_json(p2)["error"]["code"], "invalid_url")
        unsafe = self.base / "unsafe.tar.gz"
        with tarfile.open(unsafe, "w:gz") as tf:
            info = tarfile.TarInfo("../evil.txt")
            data = b"x"
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        p3 = run_playos("sdk", "fetch-emulator", str(unsafe),
                        "--sha256", self._sha(unsafe), "--json", env=env)
        self.assertEqual(p3.returncode, 1)
        self.assertEqual(parse_json(p3)["error"]["code"], "unsafe_path")
        missing = self.base / "missing.tar.gz"
        root = self.base / "partial" / "scripts"
        root.mkdir(parents=True)
        (root / "emulator-run.sh").write_text("#!/bin/sh\n")
        with tarfile.open(missing, "w:gz") as tf:
            tf.add(self.base / "partial", arcname="playos-emulator-x")
        p4 = run_playos("sdk", "fetch-emulator", str(missing),
                        "--sha256", self._sha(missing), "--json", env=env)
        self.assertEqual(p4.returncode, 1)
        self.assertEqual(parse_json(p4)["error"]["code"],
                         "invalid_emulator_bundle")

    def test_run_emulator_uses_cache_and_explicit_image(self):
        runner = (
            "#!/usr/bin/env bash\n"
            "printf '%s\\n' \"$@\" > \"$PLAYOS_REFDISTRO/runner-args.txt\"\n"
            "exit 0\n")
        tar = self._tar_dir(self._payload_dir(runner=runner),
                            self.base / "payload.tar.gz")
        sha = self._sha(tar)
        self.assertEqual(run_playos(
            "sdk", "fetch-emulator", str(tar), "--sha256", sha,
            "--version", "0.3.52", "--json",
            env={"PLAYOS_EMULATOR_CACHE": str(self.cache)}).returncode, 0)
        proj = make_project(self.base, name="emu-proj", gid="com.example.emu")
        (proj / "build-emulator" / "bin").mkdir(parents=True)
        game = proj / "build-emulator" / "bin" / "game"
        game.write_text("#!/bin/sh\nexit 0\n")
        game.chmod(0o755)
        sdk = self.base / "empty-sdk"
        sdk.mkdir()
        p = run_playos("run", str(proj), "--profile", "emulator", "--no-build",
                       "--timeout", "5", "--json",
                       env={"PLAYOS_SDK": str(sdk),
                            "PLAYOS_EMULATOR_CACHE": str(self.cache)})
        self.assertEqual(p.returncode, 0, p.stderr)
        d = parse_json(p)
        self.assertEqual(d["emulator_root"], str(self.cache / "0.3.52"))
        args = (self.cache / "0.3.52" / "runner-args.txt").read_text().splitlines()
        self.assertIn("--game-dir", args)
        self.assertIn("com.example.emu", args)

        explicit = self._payload_dir(runner=runner, parent=self.base / "explicit")
        p2 = run_playos("run", str(proj), "--profile", "emulator", "--no-build",
                        "--timeout", "5", "--json",
                        env={"PLAYOS_SDK": str(sdk),
                             "PLAYOS_EMULATOR_IMAGE": str(explicit),
                             "PLAYOS_EMULATOR_CACHE": str(self.cache)})
        self.assertEqual(p2.returncode, 0, p2.stderr)
        self.assertEqual(parse_json(p2)["emulator_root"], str(explicit.resolve()))
        self.assertTrue((explicit / "runner-args.txt").is_file())

    def test_export_emulator_bundle_script_integration(self):
        script = (Path(__file__).resolve().parents[3] / "playos-refdistro"
                  / "scripts" / "export-emulator-bundle.sh")
        if not script.is_file():
            self.skipTest("playos-refdistro sibling not present")
        output_root = self.base / "emulator-output"
        (output_root / "images").mkdir(parents=True)
        (output_root / "images" / "bzImage").write_bytes(b"K")
        (output_root / "images" / "rootfs.cpio").write_bytes(b"I")
        out = self.base / "dist" / "playos-emulator-0.3.52-linux-x86_64.tar.xz"
        r = subprocess.run(
            ["bash", str(script), "--output-root", str(output_root),
             "--version", "0.3.52", "--out", str(out)],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(out.is_file())
        sha = self._sha(out)
        p = run_playos("sdk", "fetch-emulator", str(out), "--sha256", sha,
                       "--version", "0.3.52", "--json",
                       env={"PLAYOS_EMULATOR_CACHE": str(self.cache)})
        self.assertEqual(p.returncode, 0, p.stderr)
        d = parse_json(p)
        self.assertFalse(d["cached"])
        self.assertTrue(Path(d["images_dir"]).is_dir())


if __name__ == "__main__":
    unittest.main()
