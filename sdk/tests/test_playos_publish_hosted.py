"""Hosted marketplace publish tests (Sprint 117) against an in-process fake API."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SDK = Path(__file__).resolve().parents[1]
PLAYOS = SDK / "bin" / "playos"
sys.path.insert(0, str(SDK / "py"))

from playos_cli import package, store  # noqa: E402

TOKEN = "test-publisher-token-secret"


class FakeMarketplace:
    def __init__(self, *, status=201, error_status=None, error_code=None,
                 error_message="failed"):
        self.status = status
        self.error_status = error_status
        self.error_code = error_code
        self.error_message = error_message
        self.uploads = []
        self.publishes = []
        self.auth_headers = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                fake.auth_headers.append(self.headers.get("Authorization"))
                if self.path == "/api/v1/marketplace/packages":
                    if fake.error_status:
                        self._send(fake.error_status, {"ok": False, "error": {
                            "code": fake.error_code or "error",
                            "message": fake.error_message}})
                        return
                    ctype = self.headers.get("Content-Type", "")
                    boundary = ctype.split("boundary=")[-1].encode()
                    marker = b"\r\n\r\n"
                    start = body.index(marker) + len(marker)
                    end = body.rindex(b"\r\n--" + boundary)
                    payload = body[start:end]
                    # Header names/fields sanity.
                    head = body[:body.index(marker)]
                    if b'name="file"' not in head or b'filename=' not in head:
                        self._send(400, {"ok": False, "error": {
                            "code": "bad_request", "message": "missing file part"}})
                        return
                    sha = hashlib.sha256(payload).hexdigest()
                    fake.uploads.append({"payload": payload, "sha256": sha,
                                         "ctype": ctype, "size": len(payload)})
                    self._send(fake.status, {
                        "ok": True, "app_id": "com.example.golden",
                        "version": "1.2.0", "type": "game", "sha256": sha,
                        "size": len(payload), "status": "draft",
                        "duplicate": False, "filename": "com.example.golden-1.2.0.gpk",
                        "download_url": "https://store.example/packages/com.example.golden/1.2.0/com.example.golden-1.2.0.gpk"})
                    return
                parts = self.path.strip("/").split("/")
                if (len(parts) == 7 and parts[:4] == ["api", "v1", "marketplace", "packages"]
                        and parts[-1] == "publish"):
                    if fake.error_status:
                        self._send(fake.error_status, {"ok": False, "error": {
                            "code": fake.error_code or "error",
                            "message": fake.error_message}})
                        return
                    fake.publishes.append((parts[4], parts[5],
                                           self.headers.get("Authorization")))
                    self._send(200, {"ok": True, "app_id": parts[4],
                                     "version": parts[5], "status": "published",
                                     "catalog_url": "https://store.example/api/v1/marketplace/catalog.json",
                                     "generated_at": "2026-12-27T01:02:03Z"})
                    return
                self._send(404, {"ok": False, "error": {"code": "not_found",
                                                        "message": "not found"}})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def make_gpk(tmp):
    proj = Path(tmp) / "proj"
    (proj / "bin").mkdir(parents=True)
    (proj / "assets").mkdir()
    game = proj / "bin" / "game"
    game.write_text("#!/bin/sh\nexit 0\n")
    os.chmod(game, 0o755)
    (proj / "assets" / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\nxx")
    (proj / "manifest.json").write_text(json.dumps({
        "id": "com.example.golden", "name": "Golden", "version": "1.2.0",
        "executable": "bin/game", "api_version": 1, "architecture": "x86_64",
        "icon": "assets/icon.png"}))
    seed = Path(tmp) / "k.sec"
    seed.write_text("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60\n")
    out = Path(tmp) / "game.gpk"
    package.package_project(str(proj), str(out), key=str(seed), env={})
    return out


def run_cli(*args, env=None):
    e = {k: v for k, v in os.environ.items()
         if k not in ("PLAYOS_SDK", "PLAYOS_MARKETPLACE_TOKEN")}
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        e.update(env)
    return subprocess.run([sys.executable, str(PLAYOS), *args],
                          capture_output=True, text=True, env=e, timeout=60)


def parse_json(proc):
    return json.loads(proc.stdout.strip().splitlines()[-1])


class HostedPublishTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gpk = make_gpk(self.tmp.name)
        self.gpk_bytes = self.gpk.read_bytes()
        self.gpk_sha = hashlib.sha256(self.gpk_bytes).hexdigest()
        self.fake = FakeMarketplace()

    def tearDown(self):
        self.fake.stop()
        self.tmp.cleanup()

    def test_publish_success(self):
        p = run_cli("publish", "--store", self.fake.url, "--token", TOKEN,
                    str(self.gpk), "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        d = parse_json(p)
        self.assertTrue(d["ok"])
        self.assertEqual(d["app_id"], "com.example.golden")
        self.assertEqual(d["version"], "1.2.0")
        self.assertEqual(d["status"], "published")
        self.assertEqual(d["sha256"], self.gpk_sha)
        self.assertEqual(d["store"], self.fake.url)
        self.assertEqual(d["catalog_url"], self.fake.url + "/api/v1/marketplace/catalog.json")
        self.assertEqual(len(self.fake.uploads), 1)
        self.assertEqual(self.fake.uploads[0]["sha256"], self.gpk_sha)
        self.assertEqual(self.fake.uploads[0]["payload"], self.gpk_bytes)
        self.assertEqual(len(self.fake.publishes), 1)
        self.assertEqual(self.fake.publishes[0][0], "com.example.golden")
        self.assertEqual(self.fake.publishes[0][1], "1.2.0")
        self.assertEqual(self.fake.auth_headers[0], f"Bearer {TOKEN}")
        self.assertNotIn(TOKEN, p.stdout)
        self.assertNotIn(TOKEN, p.stderr)

    def test_no_publish_and_url_suffix(self):
        p = run_cli("publish", "--store", self.fake.url + "/api/v1/marketplace/",
                    "--token", TOKEN, "--no-publish", str(self.gpk), "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        d = parse_json(p)
        self.assertEqual(d["status"], "draft")
        self.assertEqual(len(self.fake.uploads), 1)
        self.assertEqual(len(self.fake.publishes), 0)
        self.assertEqual(d["catalog_url"], self.fake.url + "/api/v1/marketplace/catalog.json")

    def test_env_token(self):
        p = run_cli("publish", "--store", self.fake.url, str(self.gpk), "--json",
                    env={"PLAYOS_MARKETPLACE_TOKEN": TOKEN})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.fake.auth_headers[0], f"Bearer {TOKEN}")

    def test_missing_token_is_usage(self):
        p = run_cli("publish", "--store", self.fake.url, str(self.gpk), "--json")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(parse_json(p)["error"]["code"], "usage")
        self.assertEqual(len(self.fake.uploads), 0)

    def test_error_mapping(self):
        cases = [
            (401, "unauthorized", "unauthorized"),
            (403, "forbidden_publisher", "forbidden_publisher"),
            (404, "not_found", "not_found"),
            (409, "package_conflict", "package_conflict"),
            (413, "payload_too_large", "payload_too_large"),
            (422, "invalid_signature", "invalid_signature"),
            (422, "weird_code", "invalid_package"),
            (500, "internal", "store_error"),
        ]
        for status, code, want in cases:
            with self.subTest(status=status, code=code):
                self.fake.error_status = status
                self.fake.error_code = code
                self.fake.error_message = "boom"
                p = run_cli("publish", "--store", self.fake.url, "--token",
                            TOKEN, str(self.gpk), "--json")
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                d = parse_json(p)
                self.assertFalse(d["ok"])
                self.assertEqual(d["error"]["code"], want, d)
                self.assertNotIn(TOKEN, p.stdout + p.stderr)
                self.fake.error_status = None
                self.fake.error_code = None

    def test_unreachable_store(self):
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        p = run_cli("publish", "--store", f"http://127.0.0.1:{port}",
                    "--token", TOKEN, str(self.gpk), "--json")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(parse_json(p)["error"]["code"], "store_error")

    def test_direct_publish_hosted_helper(self):
        res = store.publish_hosted(self.fake.url, str(self.gpk), TOKEN,
                                   publish=False)
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "draft")
        from playos_cli.errors import CliError
        with self.assertRaises(CliError) as cm:
            store.hosted_store_base("ftp://x")
        self.assertEqual(cm.exception.code, "usage")


if __name__ == "__main__":
    unittest.main()
