# SPDX-License-Identifier: MIT
"""Device deploy/run/log tests for the `playos` CLI (Sprint 94).

Uses an in-process fake devd server over loopback TCP (--direct) so the whole
client/protocol/CLI path runs without a device.
"""

import base64
import hashlib
import io
import json
import os
import socket
import socketserver
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path

SDK_ROOT = Path(__file__).resolve().parents[1]
SDK_PY = SDK_ROOT / "py"
PLAYOS = SDK_ROOT / "bin" / "playos"
if str(SDK_PY) not in sys.path:
    sys.path.insert(0, str(SDK_PY))

from playos_cli import deploy, device, ed25519, package  # noqa: E402
from playos_cli.errors import CliError  # noqa: E402

DEFAULT_CAPS = ["doctor", "status", "push", "logs", "games", "games_launch",
                "games_terminate", "games_deploy", "profile", "bench", "crashes"]
TOKEN = "a" * 64


class FakeDevd:
    def __init__(self, *, capabilities=None, deploy_error=None, device_info=None,
                 log_lines=None):
        self.token = TOKEN
        self.capabilities = list(DEFAULT_CAPS if capabilities is None else capabilities)
        self.deploy_error = deploy_error
        self.device_info = device_info or {
            "model": "Fake Ally", "architecture": "x86_64", "api_version": 1}
        self.log_lines = list(log_lines or [])
        self.uploads = {}
        self.profile_requests = []
        self.bench_requests = []
        self.crash_requests = []
        self.downloads = []
        self.download_files = {}
        self.download_payloads = {}
        self.tars = []
        self.deploys = []
        self.requests = []
        self.push_begins = 0
        self.log_follows = 0
        self._uid = 0
        fake = self

        class Handler(socketserver.BaseRequestHandler):
            def send(self, obj):
                self.request.sendall(
                    json.dumps(obj, separators=(",", ":")).encode() + b"\n")

            def error(self, rid, code, message):
                self.send({"v": 1, "id": rid, "ok": False,
                           "error": {"code": code, "message": message}})

            def handle(self):
                buf = b""
                authed = False
                while True:
                    while b"\n" not in buf:
                        try:
                            chunk = self.request.recv(65536)
                        except OSError:
                            return
                        if not chunk:
                            return
                        buf += chunk
                    line, buf = buf.split(b"\n", 1)
                    if not line.strip():
                        continue
                    try:
                        msg = json.loads(line.decode("utf-8"))
                    except ValueError:
                        return
                    op = msg.get("op")
                    rid = msg.get("id", 0)
                    args = msg.get("args") or {}
                    fake.requests.append(op)
                    if op == "hello":
                        if args.get("token") != fake.token:
                            self.error(rid, "unauthorized", "invalid token")
                            continue
                        if args.get("protocol") != 1:
                            self.error(rid, "unsupported", "protocol must be 1")
                            continue
                        authed = True
                        self.send({"v": 1, "id": rid, "ok": True, "result": {
                            "server": "playos-devd/0.1", "protocol": 1,
                            "capabilities": fake.capabilities}})
                        continue
                    if not authed:
                        self.error(rid, "unauthorized", "hello required")
                        continue
                    if op == "status":
                        self.send({"v": 1, "id": rid, "ok": True, "result": {
                            "device": dict(fake.device_info), "id": "fake"}})
                    elif op == "push_begin":
                        if args.get("kind") != "game_tar" or not str(
                                args.get("name", "")).endswith(".tar"):
                            self.error(rid, "bad_request", "invalid upload arguments")
                            continue
                        fake.push_begins += 1
                        fake._uid += 1
                        uid = f"u-{fake._uid}"
                        fake.uploads[uid] = {
                            "kind": args.get("kind"), "name": args.get("name"),
                            "sha256": args.get("sha256"), "size": args.get("size"),
                            "data": b""}
                        self.send({"v": 1, "id": rid, "ok": True, "result": {
                            "upload_id": uid, "max_chunk": 65536}})
                    elif op == "push_chunk":
                        up = fake.uploads.get(args.get("upload_id"))
                        if not up:
                            self.error(rid, "bad_request", "unknown upload")
                            continue
                        if args.get("offset") != len(up["data"]):
                            self.error(rid, "conflict", "offset mismatch")
                            continue
                        up["data"] += base64.b64decode(args.get("data", ""))
                        self.send({"v": 1, "id": rid, "ok": True, "result": {
                            "received": len(up["data"])}})
                    elif op == "push_end":
                        up = fake.uploads.get(args.get("upload_id"))
                        if not up:
                            self.error(rid, "bad_request", "unknown upload")
                            continue
                        data = up["data"]
                        sha = hashlib.sha256(data).hexdigest()
                        if len(data) != up["size"] or sha != up["sha256"]:
                            self.error(rid, "verify_failed", "sha256/size mismatch")
                            continue
                        path = f"staging/{args['upload_id']}/game"
                        up["path"] = path
                        fake.tars.append(data)
                        self.send({"v": 1, "id": rid, "ok": True, "result": {
                            "path": path, "kind": "game", "sha256": sha}})
                    elif op == "games_deploy":
                        fake.deploys.append(dict(args))
                        if fake.deploy_error:
                            self.error(rid, fake.deploy_error.get("code", "deploy_failed"),
                                       fake.deploy_error.get("message", "deploy failed"))
                            continue
                        self.send({"v": 1, "id": rid, "ok": True, "result": {
                            "id": args.get("id"), "name": "Smoke",
                            "version": "1.0.0",
                            "path": f"/data/games/{args.get('id')}",
                            "replaced": False, "previous_version": None,
                            "files": 3, "bytes": 123}})
                    elif op == "games_launch":
                        self.send({"v": 1, "id": rid, "ok": True, "result": {
                            "launched": True, "game_id": args.get("id"),
                            "pid": 4242}})
                    elif op == "games_terminate":
                        self.send({"v": 1, "id": rid, "ok": True,
                                   "result": {"terminated": True}})
                    elif op == "logs":
                        if args.get("mode") == "follow":
                            fake.log_follows += 1
                            self.send({"v": 1, "id": rid, "ok": True, "result": {
                                "stream_id": "l-1"}})
                            for line in fake.log_lines:
                                self.send({"v": 1, "event": "log",
                                           "data": {"line": line}})
                        else:
                            self.send({"v": 1, "id": rid, "ok": True, "result": {
                                "lines": list(fake.log_lines)}})
                    elif op == "logs_stop":
                        self.send({"v": 1, "id": rid, "ok": True,
                                   "result": {"stopped": True}})
                    elif op == "profile":
                        fake.profile_requests.append(dict(args))
                        rid_p = "p-fake-1"
                        fake.download_payloads["reports/p-fake-1.json"] = b'{"report":1}\n'
                        fake.download_payloads["reports/p-fake-1.csv"] = b"t_ms,role\n0,shell\n"
                        self.send({"v": 1, "id": rid, "ok": True, "result": {
                            "report_id": rid_p,
                            "path": "reports/p-fake-1.json",
                            "csv_path": "reports/p-fake-1.csv",
                            "duration_ms": args.get("duration_ms", 10000),
                            "summary": {"shell": {"fps_avg": 7.4}}}})
                    elif op == "bench":
                        fake.bench_requests.append(dict(args))
                        self.send({"v": 1, "id": rid, "ok": True, "result": {
                            "duration_ms": args.get("duration_ms", 2000),
                            "target": args.get("target", "shell"),
                            "source": "metrics", "fps_avg": 7.4,
                            "frame_ms_p95": 135.1}})
                    elif op == "crashes":
                        fake.crash_requests.append(dict(args))
                        self.send({"v": 1, "id": rid, "ok": True, "result": {
                            "dmesg": ["klog line"],
                            "dmesg_available": True,
                            "coredumps": [],
                            "context": {"shell": [], "compositor": [],
                                        "init": []}}})
                    elif op == "download":
                        fake.downloads.append(dict(args))
                        data = fake.download_payloads.get(args.get("path"), b"")
                        off = int(args.get("offset", 0))
                        length = int(args.get("length", 65536))
                        chunk = data[off:off + length]
                        self.send({"v": 1, "id": rid, "ok": True, "result": {
                            "data": base64.b64encode(chunk).decode("ascii"),
                            "eof": off + len(chunk) >= len(data)}})
                    else:
                        self.error(rid, "unsupported", f"unknown op {op}")

        class TS(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = TS(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def run_cli(*args, env=None, timeout=60):
    e = {k: v for k, v in os.environ.items()
         if k not in ("PLAYOS_SDK", "PLAYOS_DEV_TOKEN", "PLAYOS_DEV_KEY")}
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        e.update(env)
    return subprocess.run([sys.executable, str(PLAYOS), *args],
                          capture_output=True, text=True, env=e,
                          timeout=timeout)


def parse_json(proc):
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise AssertionError(
            f"not JSON: rc={proc.returncode} out={proc.stdout!r} err={proc.stderr!r}")


def make_project(base, gid="com.example.smoke", *, arch="x86_64"):
    proj = Path(base) / gid
    (proj / "bin").mkdir(parents=True)
    (proj / "assets").mkdir()
    (proj / "assets" / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    game = b"#!/bin/sh\nexit 0\n"
    (proj / "bin" / "game").write_bytes(game)
    os.chmod(proj / "bin" / "game", 0o755)
    (proj / "build-device" / "bin").mkdir(parents=True)
    (proj / "build-device" / "bin" / "game").write_bytes(game)
    os.chmod(proj / "build-device" / "bin" / "game", 0o755)
    manifest = {
        "id": gid, "name": "Smoke", "version": "1.0.0",
        "executable": "bin/game", "api_version": 1, "architecture": arch,
        "icon": "assets/icon.png", "description": "deploy test",
    }
    (proj / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return proj


def make_signed_key(base):
    seed = os.urandom(32)
    seed_path = Path(base) / "test.sec"
    seed_path.write_text(seed.hex() + "\n", encoding="ascii")
    pub_path = Path(base) / "test.pub"
    pub_path.write_bytes(ed25519.public_key(seed))
    return seed_path, pub_path


class TarAndExtractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_make_ustar_modes_and_symlink_rejection(self):
        src = self.base / "payload"
        (src / "bin").mkdir(parents=True)
        (src / "assets").mkdir()
        exe = src / "bin" / "game"
        exe.write_bytes(b"#!/bin/sh\n")
        os.chmod(exe, 0o755)
        (src / "assets" / "a.txt").write_text("hi")
        out = self.base / "p.tar"
        deploy.make_ustar(src, out)
        with tarfile.open(out, "r:") as tf:
            modes = {m.name: (m.mode, m.type) for m in tf.getmembers()}
        self.assertEqual(modes["bin/game"][0], 0o755)
        self.assertEqual(modes["assets/a.txt"][0], 0o644)
        self.assertNotIn("./manifest.json", modes)
        os.symlink("/etc/passwd", src / "assets" / "link")
        with self.assertRaises(CliError) as cm:
            deploy.make_ustar(src, out)
        self.assertEqual(cm.exception.code, "unsafe_path")

    def test_extract_package_roundtrip_and_tamper(self):
        proj = make_project(self.base)
        seed, pub = make_signed_key(self.base)
        pkg = self.base / "game.gpk"
        package.package_project(str(proj), str(pkg), key=str(seed), env={})
        dest = self.base / "extracted"
        info = package.extract_package(str(pkg), str(dest), key=str(pub), env={})
        self.assertEqual(info["app_id"], "com.example.smoke")
        self.assertTrue((dest / "bin" / "game").is_file())
        self.assertEqual(os.stat(dest / "bin" / "game").st_mode & 0o777, 0o755)
        self.assertEqual(os.stat(dest / "assets" / "icon.png").st_mode & 0o777, 0o644)
        raw = bytearray(pkg.read_bytes())
        raw[-1] ^= 0xFF
        bad = self.base / "bad.gpk"
        bad.write_bytes(bytes(raw))
        with self.assertRaises(CliError) as cm:
            package.extract_package(str(bad), str(self.base / "bad"), key=str(pub), env={})
        self.assertIn(cm.exception.code, ("invalid_signature", "hash_mismatch"))

    def test_manifest_from_payload_and_gpk_helpers(self):
        proj = make_project(self.base)
        seed, pub = make_signed_key(self.base)
        pkg = self.base / "game.gpk"
        package.package_project(str(proj), str(pkg), key=str(seed), env={})
        prep = deploy.prepare_gpk(str(pkg), key=str(pub), env={})
        self.assertEqual(prep["kind"], "gpk")
        self.assertEqual(prep["game_id"], "com.example.smoke")
        self.assertTrue(prep["tar"].is_file())
        import shutil
        shutil.rmtree(prep["workdir"], ignore_errors=True)


class DeviceCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.project = make_project(self.base)

    def tearDown(self):
        self.tmp.cleanup()

    def _direct(self, fake, *extra):
        return ["--host", "127.0.0.1", "--direct", "--port", str(fake.port),
                "--token", fake.token, *extra]

    def test_deploy_project_cli(self):
        fake = FakeDevd()
        try:
            p = run_cli("deploy", str(self.project), "--no-build", "--json",
                        *self._direct(fake))
            self.assertEqual(p.returncode, 0, p.stderr)
            d = parse_json(p)
            self.assertTrue(d["ok"])
            self.assertEqual(d["kind"], "project")
            self.assertEqual(d["id"], "com.example.smoke")
            self.assertEqual(d["path"], "/data/games/com.example.smoke")
            self.assertEqual(d["files"], 3)
            self.assertEqual(d["archive_sha256"], hashlib.sha256(fake.tars[-1]).hexdigest())
            self.assertEqual(len(fake.deploys), 1)
            self.assertEqual(fake.deploys[0]["id"], "com.example.smoke")
            self.assertTrue(fake.deploys[0]["path"].startswith("staging/"))
            self.assertFalse(fake.deploys[0]["replace_running"])
            self.assertEqual(d["device"]["architecture"], "x86_64")
            with tarfile.open(fileobj=io.BytesIO(fake.tars[-1]), mode="r:") as tf:
                members = {m.name: m.mode for m in tf.getmembers()}
            self.assertIn("manifest.json", members)
            self.assertIn("bin/game", members)
            self.assertIn("assets/icon.png", members)
            self.assertTrue(members["bin/game"] & 0o111)
            self.assertFalse(members["assets/icon.png"] & 0o111)
        finally:
            fake.stop()

    def test_deploy_gpk_cli(self):
        seed, pub = make_signed_key(self.base)
        pkg = self.base / "smoke.gpk"
        pr = run_cli("pkg", "package", str(self.project), str(pkg),
                     "--key", str(seed), "--json")
        self.assertEqual(pr.returncode, 0, pr.stderr)
        fake = FakeDevd()
        try:
            p = run_cli("deploy", str(pkg), "--key", str(pub), "--json",
                        *self._direct(fake))
            self.assertEqual(p.returncode, 0, p.stderr)
            d = parse_json(p)
            self.assertTrue(d["ok"])
            self.assertEqual(d["kind"], "gpk")
            self.assertEqual(d["id"], "com.example.smoke")
            self.assertEqual(d["gpk_sha256"], hashlib.sha256(pkg.read_bytes()).hexdigest())
            self.assertEqual(fake.push_begins, 1)
        finally:
            fake.stop()

    def test_deploy_tampered_gpk_rejected_before_push(self):
        seed, pub = make_signed_key(self.base)
        pkg = self.base / "smoke.gpk"
        self.assertEqual(run_cli("pkg", "package", str(self.project), str(pkg),
                                 "--key", str(seed), "--json").returncode, 0)
        raw = bytearray(pkg.read_bytes())
        raw[-1] ^= 0x01
        bad = self.base / "tampered.gpk"
        bad.write_bytes(bytes(raw))
        fake = FakeDevd()
        try:
            p = run_cli("deploy", str(bad), "--key", str(pub), "--json",
                        *self._direct(fake))
            self.assertNotEqual(p.returncode, 0)
            d = parse_json(p)
            self.assertFalse(d["ok"])
            self.assertIn(d["error"]["code"],
                          ("invalid_signature", "hash_mismatch", "bad_merkle"))
            self.assertEqual(fake.push_begins, 0)
            self.assertEqual(fake.deploys, [])
        finally:
            fake.stop()

    def test_deploy_running_game_and_replace_flag(self):
        fake = FakeDevd(deploy_error={"code": "game_running",
                                      "message": "game is running"})
        try:
            p = run_cli("deploy", str(self.project), "--no-build", "--json",
                        *self._direct(fake))
            self.assertEqual(p.returncode, 1)
            d = parse_json(p)
            self.assertEqual(d["error"]["code"], "game_running")
            self.assertFalse(fake.deploys[-1]["replace_running"])
            p2 = run_cli("deploy", str(self.project), "--no-build",
                         "--replace-running", "--json", *self._direct(fake))
            self.assertEqual(p2.returncode, 1)
            self.assertEqual(parse_json(p2)["error"]["code"], "game_running")
            self.assertTrue(fake.deploys[-1]["replace_running"])
        finally:
            fake.stop()

    def test_deploy_capability_missing(self):
        fake = FakeDevd(capabilities=["status", "push", "logs"])
        try:
            p = run_cli("deploy", str(self.project), "--no-build", "--json",
                        *self._direct(fake))
            self.assertEqual(p.returncode, 1)
            self.assertEqual(parse_json(p)["error"]["code"], "not_a_dev_device")
            self.assertEqual(fake.push_begins, 0)
        finally:
            fake.stop()

    def test_deploy_arch_mismatch_precheck(self):
        fake = FakeDevd(device_info={"model": "Other", "architecture": "aarch64",
                                     "api_version": 1})
        try:
            p = run_cli("deploy", str(self.project), "--no-build", "--json",
                        *self._direct(fake))
            self.assertEqual(p.returncode, 1)
            self.assertEqual(parse_json(p)["error"]["code"], "arch_mismatch")
            self.assertEqual(fake.push_begins, 0)
        finally:
            fake.stop()

    def test_deploy_unreachable(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        p = run_cli("deploy", str(self.project), "--no-build", "--json",
                    "--host", "127.0.0.1", "--direct", "--port", str(port),
                    "--token", TOKEN)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(parse_json(p)["error"]["code"], "device_unreachable")

    def test_deploy_bad_input_usage(self):
        bad = self.base / "notes.txt"
        bad.write_text("x")
        p = run_cli("deploy", str(bad), "--json")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(parse_json(p)["error"]["code"], "usage")

    def test_run_device_timeout_zero(self):
        fake = FakeDevd(log_lines=["should not be tailed"])
        try:
            p = run_cli("run", str(self.project), "--profile", "device",
                        "--no-build", "--timeout", "0", "--json",
                        *self._direct(fake))
            self.assertEqual(p.returncode, 0, p.stderr)
            d = parse_json(p)
            self.assertTrue(d["ok"])
            self.assertEqual(d["profile"], "device")
            self.assertEqual(d["id"], "com.example.smoke")
            self.assertTrue(d["launch"]["launched"])
            self.assertEqual(d["log_tail"], [])
            self.assertFalse(d["timed_out"])
            self.assertEqual(fake.log_follows, 0)
            self.assertIn("games_launch", fake.requests)
        finally:
            fake.stop()

    def test_run_device_follow_json(self):
        fake = FakeDevd(log_lines=["boot ok", "first frame"])
        try:
            p = run_cli("run", str(self.project), "--profile", "device",
                        "--no-build", "--timeout", "0.4", "--json",
                        *self._direct(fake))
            self.assertEqual(p.returncode, 0, p.stderr)
            d = parse_json(p)
            self.assertTrue(d["timed_out"])
            self.assertEqual(d["log_tail"], ["boot ok", "first frame"])
            self.assertEqual(fake.log_follows, 1)
            self.assertIn("games_launch", fake.requests)
        finally:
            fake.stop()

    def test_logs_tail_json_and_text(self):
        fake = FakeDevd(log_lines=["line one", "line two"])
        try:
            p = run_cli("logs", "com.example.smoke", "--profile", "device",
                        "--lines", "5", "--json", *self._direct(fake))
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(parse_json(p)["lines"], ["line one", "line two"])
            p2 = run_cli("logs", "com.example.smoke", "--profile", "device",
                         "--lines", "5", *self._direct(fake))
            self.assertEqual(p2.returncode, 0, p2.stderr)
            self.assertIn("line one", p2.stdout)
            self.assertIn("line two", p2.stdout)
            self.assertEqual(fake.log_follows, 0)
        finally:
            fake.stop()

    def test_logs_unknown_profile_usage(self):
        p = run_cli("logs", "x", "--profile", "desktop", "--json")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(parse_json(p)["error"]["code"], "invalid_profile")

    def test_client_logs_follow_direct(self):
        fake = FakeDevd(log_lines=["a1", "a2"])
        tr = cli = None
        try:
            tr, cli = device.connect(host="127.0.0.1", direct=True,
                                     port=fake.port, token=fake.token)
            lines = cli.logs_follow("com.example.smoke", duration=0.3)
            self.assertEqual(lines, ["a1", "a2"])
        finally:
            device.close(tr, cli)
            fake.stop()


if __name__ == "__main__":
    unittest.main()
