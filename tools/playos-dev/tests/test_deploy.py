# SPDX-License-Identifier: MIT
"""Sprint 94 tests: playos-dev games deploy + MCP dev_games deploy."""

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
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEV_DIR = HERE.parent
if str(DEV_DIR) not in sys.path:
    sys.path.insert(0, str(DEV_DIR))

import playos_dev  # noqa: E402
import playos_dev_mcp  # noqa: E402

TOKEN = "b" * 64
CAPS = ["status", "push", "games", "games_launch", "games_deploy"]


class FakeDevd:
    def __init__(self):
        self.token = TOKEN
        self.deploys = []
        self.tars = []
        self.uploads = {}
        self._uid = 0
        fake = self

        class Handler(socketserver.BaseRequestHandler):
            def send(self, obj):
                self.request.sendall(json.dumps(obj).encode() + b"\n")

            def handle(self):
                buf = b""
                authed = False
                while True:
                    while b"\n" not in buf:
                        chunk = self.request.recv(65536)
                        if not chunk:
                            return
                        buf += chunk
                    line, buf = buf.split(b"\n", 1)
                    if not line.strip():
                        continue
                    msg = json.loads(line.decode())
                    op = msg.get("op")
                    rid = msg.get("id", 0)
                    args = msg.get("args") or {}
                    if op == "hello":
                        if args.get("token") != fake.token:
                            self.send({"v": 1, "id": rid, "ok": False,
                                       "error": {"code": "unauthorized",
                                                 "message": "invalid token"}})
                            continue
                        authed = True
                        self.send({"v": 1, "id": rid, "ok": True, "result": {
                            "server": "playos-devd/0.1", "protocol": 1,
                            "capabilities": CAPS}})
                        continue
                    if not authed:
                        self.send({"v": 1, "id": rid, "ok": False,
                                   "error": {"code": "unauthorized",
                                             "message": "hello required"}})
                        continue
                    if op == "push_begin":
                        fake._uid += 1
                        uid = f"u-{fake._uid}"
                        fake.uploads[uid] = {"size": args.get("size"),
                                             "sha": args.get("sha256"),
                                             "data": b""}
                        self.send({"v": 1, "id": rid, "ok": True, "result": {
                            "upload_id": uid, "max_chunk": 65536}})
                    elif op == "push_chunk":
                        up = fake.uploads[args["upload_id"]]
                        up["data"] += base64.b64decode(args["data"])
                        self.send({"v": 1, "id": rid, "ok": True,
                                   "result": {"received": len(up["data"])}})
                    elif op == "push_end":
                        up = fake.uploads[args["upload_id"]]
                        data = up["data"]
                        sha = hashlib.sha256(data).hexdigest()
                        if len(data) != up["size"] or sha != up["sha"]:
                            self.send({"v": 1, "id": rid, "ok": False,
                                       "error": {"code": "verify_failed",
                                                 "message": "mismatch"}})
                            continue
                        fake.tars.append(data)
                        self.send({"v": 1, "id": rid, "ok": True, "result": {
                            "path": f"staging/{args['upload_id']}/game",
                            "kind": "game", "sha256": sha}})
                    elif op == "games_deploy":
                        fake.deploys.append(dict(args))
                        self.send({"v": 1, "id": rid, "ok": True, "result": {
                            "id": args["id"], "name": "Smoke",
                            "version": "1.0.0",
                            "path": f"/data/games/{args['id']}",
                            "replaced": True, "previous_version": "0.9.0",
                            "files": 2, "bytes": 42}})
                    else:
                        self.send({"v": 1, "id": rid, "ok": False,
                                   "error": {"code": "unsupported",
                                             "message": f"unknown op {op}"}})

        class TS(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = TS(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def make_payload(base, gid="com.example.smoke"):
    payload = Path(base) / "payload"
    (payload / "bin").mkdir(parents=True)
    (payload / "assets").mkdir()
    exe = payload / "bin" / "game"
    exe.write_bytes(b"#!/bin/sh\necho hi\n")
    os.chmod(exe, 0o755)
    (payload / "assets" / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\nx")
    (payload / "manifest.json").write_text(json.dumps({
        "id": gid, "name": "Smoke", "version": "1.0.0",
        "executable": "bin/game", "api_version": 1,
        "architecture": "x86_64", "icon": "assets/icon.png"}))
    return payload


def run_dev(*args, timeout=30):
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, str(DEV_DIR / "playos_dev.py"), *args],
        capture_output=True, text=True, env=env, timeout=timeout)


class GamesDeployCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.payload = make_payload(self.base)
        self.fake = FakeDevd()

    def tearDown(self):
        self.fake.stop()
        self.tmp.cleanup()

    def _direct(self):
        return ["--direct", "--host", "127.0.0.1", "--port", str(self.fake.port),
                "--token", self.fake.token, "--json"]

    def _deploy(self, *args):
        return run_dev(*self._direct(), "games", "deploy", *args)

    def test_games_deploy_directory(self):
        p = self._deploy(str(self.payload))
        self.assertEqual(p.returncode, 0, p.stderr)
        d = json.loads(p.stdout)
        self.assertEqual(d["id"], "com.example.smoke")
        self.assertEqual(d["path"], "/data/games/com.example.smoke")
        self.assertTrue(d["replaced"])
        self.assertEqual(d["previous_version"], "0.9.0")
        self.assertEqual(d["uploaded"]["kind"], "game")
        self.assertEqual(len(self.fake.deploys), 1)
        self.assertFalse(self.fake.deploys[0]["replace_running"])
        with tarfile.open(fileobj=io.BytesIO(self.fake.tars[-1]), mode="r:") as tf:
            modes = {m.name: m.mode for m in tf.getmembers()}
        self.assertIn("manifest.json", modes)
        self.assertIn("bin/game", modes)
        self.assertTrue(modes["bin/game"] & 0o111)

    def test_games_deploy_tar_and_replace_running(self):
        tar = self.base / "payload.tar"
        playos_dev._make_ustar(str(self.payload), str(tar))
        p = self._deploy(str(tar), "--replace-running")
        self.assertEqual(p.returncode, 0, p.stderr)
        d = json.loads(p.stdout)
        self.assertEqual(d["id"], "com.example.smoke")
        self.assertTrue(self.fake.deploys[-1]["replace_running"])

    def test_games_deploy_id_override(self):
        tar = self.base / "payload.tar"
        playos_dev._make_ustar(str(self.payload), str(tar))
        p = self._deploy(str(tar), "--game-id", "com.example.override")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.fake.deploys[-1]["id"], "com.example.override")

    def test_games_deploy_missing_payload(self):
        p = self._deploy(str(self.base / "nope"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("playos-dev:", p.stderr)

    def test_games_deploy_missing_manifest(self):
        bad = self.base / "bad"
        (bad / "bin").mkdir(parents=True)
        (bad / "bin" / "game").write_text("x")
        p = self._deploy(str(bad))
        self.assertEqual(p.returncode, 1)
        self.assertIn("manifest", p.stderr)

    def test_manifest_from_tar(self):
        tar = self.base / "payload.tar"
        playos_dev._make_ustar(str(self.payload), str(tar))
        m = playos_dev._manifest_from_payload(str(tar))
        self.assertEqual(m["id"], "com.example.smoke")
        empty = self.base / "empty.tar"
        with tarfile.open(empty, "w", format=tarfile.USTAR_FORMAT):
            pass
        with self.assertRaises(playos_dev.DevError):
            playos_dev._manifest_from_payload(str(empty))


class McpDeployTest(unittest.TestCase):
    def test_tool_list_has_games_deploy(self):
        tools = {t["name"]: t for t in playos_dev_mcp._tool_list()}
        self.assertIn("dev_games", tools)
        desc = tools["dev_games"]["description"]
        self.assertIn("deploy", desc)
        props = tools["dev_games"]["inputSchema"]["properties"]
        self.assertIn("replace_running", props)
        self.assertIn("path", props)

    def test_call_dev_games_deploy(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        payload = make_payload(tmp.name)
        calls = []

        class FakeFile:
            def close(self):
                pass

        class FakeClient:
            file = FakeFile()

            def push(self, path, kind, name=None, mode=0o644):
                calls.append(("push", kind, name, os.path.exists(path)))
                return {"path": "staging/u-1/game", "kind": "game",
                        "sha256": "0" * 64}

            def request(self, op, args=None):
                calls.append(("request", op, args))
                return {"id": args["id"], "name": "Smoke",
                        "version": "1.0.0", "path": f"/data/games/{args['id']}",
                        "replaced": False, "previous_version": None,
                        "files": 2, "bytes": 5}

        class FakeTr:
            def close(self):
                pass

        orig = playos_dev_mcp._connect
        playos_dev_mcp._connect = lambda args: (FakeTr(), FakeClient())
        try:
            res = playos_dev_mcp._call(types.SimpleNamespace(),
                                       "dev_games",
                                       {"action": "deploy", "path": str(payload),
                                        "replace_running": True})
        finally:
            playos_dev_mcp._connect = orig
        self.assertEqual(res["id"], "com.example.smoke")
        self.assertEqual(calls[0][1], "game_tar")
        self.assertEqual(calls[1][1], "games_deploy")
        self.assertTrue(calls[1][2]["replace_running"])


if __name__ == "__main__":
    unittest.main()
