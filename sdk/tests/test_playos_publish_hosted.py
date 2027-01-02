# SPDX-License-Identifier: MIT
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
        self.channel_publishes = []
        self.auth_headers = []
        self.metadata = {}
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

            def do_GET(self):
                app_id = "com.example.golden"
                path = f"/api/v1/marketplace/apps/{app_id}"
                if self.path == path:
                    self._send(200, {"ok": True, "app_id": app_id,
                                     "metadata": fake.metadata.get(app_id, {})})
                    return
                self._send(404, {"ok": False, "error": {"code": "not_found",
                                                        "message": "not found"}})

            def do_PUT(self):
                app_id = "com.example.golden"
                path = f"/api/v1/marketplace/apps/{app_id}/meta"
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                if self.path == path:
                    fake.auth_headers.append(self.headers.get("Authorization"))
                    try:
                        doc = json.loads(body.decode("utf-8") or "{}")
                    except (ValueError, UnicodeDecodeError):
                        self._send(400, {"ok": False, "error": {"code": "bad_request",
                                                                "message": "invalid"}})
                        return
                    fake.metadata.setdefault(app_id, {}).update(doc)
                    self._send(200, {"ok": True, "app_id": app_id,
                                     "metadata": fake.metadata.get(app_id, {})})
                    return
                self._send(404, {"ok": False, "error": {"code": "not_found",
                                                        "message": "not found"}})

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
                    file_part = None
                    fields = {}
                    for part in body.split(b"--" + boundary):
                        if b"\r\n\r\n" not in part:
                            continue
                        head, data = part.split(b"\r\n\r\n", 1)
                        if data.endswith(b"\r\n"):
                            data = data[:-2]
                        if b'name="file"' in head:
                            file_part = data
                        else:
                            nm = head.split(b'name="', 1)[-1].split(b'"', 1)[0].decode()
                            fields[nm] = data.decode("utf-8", errors="replace")
                    if file_part is None:
                        self._send(400, {"ok": False, "error": {
                            "code": "bad_request", "message": "missing file part"}})
                        return
                    payload = file_part
                    sha = hashlib.sha256(payload).hexdigest()
                    fake.uploads.append({"payload": payload, "sha256": sha,
                                         "ctype": ctype, "size": len(payload),
                                         "fields": fields})
                    self._send(fake.status, {
                        "ok": True, "app_id": "com.example.golden",
                        "version": "1.2.0", "type": "game", "sha256": sha,
                        "size": len(payload), "status": "draft",
                        "duplicate": False, "filename": "com.example.golden-1.2.0.gpk",
                        "download_url": "https://store.example/packages/com.example.golden/1.2.0/com.example.golden-1.2.0.gpk"})
                    return
                parts = self.path.strip("/").split("/")
                if (len(parts) == 9 and parts[:4] == ["api", "v1", "marketplace", "packages"]
                        and parts[6] == "channels" and parts[8] == "publish"):
                    if fake.error_status:
                        self._send(fake.error_status, {"ok": False, "error": {
                            "code": fake.error_code or "error",
                            "message": fake.error_message}})
                        return
                    fake.channel_publishes.append((parts[4], parts[5], parts[7],
                                                   self.headers.get("Authorization")))
                    channel = parts[7]
                    cat = "https://store.example/api/v1/marketplace/catalog.json"
                    if channel != "prod":
                        cat += "?channel=" + channel
                    self._send(200, {"ok": True, "app_id": parts[4],
                                     "version": parts[5], "status": "published",
                                     "channel": channel, "channels": [channel],
                                     "catalog_url": cat,
                                     "generated_at": "2026-12-27T01:02:03Z"})
                    return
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
                                     "channel": "prod", "channels": ["prod"],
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


def make_gpk(tmp, extra=None):
    proj = Path(tmp) / "proj"
    (proj / "bin").mkdir(parents=True)
    (proj / "assets").mkdir()
    game = proj / "bin" / "game"
    game.write_text("#!/bin/sh\nexit 0\n")
    os.chmod(game, 0o755)
    (proj / "assets" / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\nxx")
    manifest = {
        "id": "com.example.golden", "name": "Golden", "version": "1.2.0",
        "executable": "bin/game", "api_version": 1, "architecture": "x86_64",
        "icon": "assets/icon.png"}
    if extra:
        manifest.update(extra)
    (proj / "manifest.json").write_text(json.dumps(manifest))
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

    def test_missing_token_requires_auth(self):
        with tempfile.TemporaryDirectory() as cfg:
            p = run_cli("publish", "--store", self.fake.url, str(self.gpk), "--json",
                        env={"XDG_CONFIG_HOME": cfg})
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        d = parse_json(p)
        self.assertEqual(d["error"]["code"], "auth_required")
        self.assertIn("playos auth login", d["error"].get("hint", ""))
        self.assertEqual(len(self.fake.uploads), 0)

    def test_channels_and_metadata(self):
        notes = Path(self.tmp.name) / "notes.md"
        notes.write_text("  First beta release\nwith notes  ", encoding="utf-8")
        p = run_cli("publish", "--store", self.fake.url, "--token", TOKEN,
                    "--channel", "beta", "--channel", "dev",
                    "--release-notes-file", str(notes),
                    "--category", "puzzle", "--category", "arcade",
                    str(self.gpk), "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        d = parse_json(p)
        self.assertEqual(d["channels"], ["beta", "dev"])
        self.assertEqual(d["catalog_url"], self.fake.url + "/api/v1/marketplace/catalog.json")
        self.assertEqual(d["channel_catalog_urls"]["beta"],
                         self.fake.url + "/api/v1/marketplace/catalog.json?channel=beta")
        self.assertEqual(d["release_notes"], "First beta release\nwith notes")
        self.assertEqual(d["categories"], ["puzzle", "arcade"])
        self.assertEqual(self.fake.uploads[0]["fields"].get("release_notes"),
                         "First beta release\nwith notes")
        self.assertEqual(self.fake.uploads[0]["fields"].get("categories"), "puzzle,arcade")
        self.assertEqual(len(self.fake.publishes), 0)
        self.assertEqual([c[2] for c in self.fake.channel_publishes], ["beta", "dev"])
        self.assertEqual(self.fake.channel_publishes[0][3], f"Bearer {TOKEN}")
        # prod uses the legacy publish endpoint and reports the prod catalog URL.
        p = run_cli("publish", "--store", self.fake.url, "--token", TOKEN,
                    "--channel", "prod", str(self.gpk), "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        d = parse_json(p)
        self.assertEqual(d["channels"], ["prod"])
        self.assertEqual(len(self.fake.publishes), 1)
        self.assertEqual(d["channel_catalog_urls"]["prod"],
                         self.fake.url + "/api/v1/marketplace/catalog.json")

    def test_channel_and_metadata_validation(self):
        with tempfile.TemporaryDirectory() as cfg:
            p = run_cli("publish", "--store", self.fake.url, "--token", TOKEN,
                        "--no-publish", "--channel", "beta", str(self.gpk), "--json",
                        env={"XDG_CONFIG_HOME": cfg})
        self.assertEqual(p.returncode, 2)
        self.assertEqual(parse_json(p)["error"]["code"], "usage")
        p = run_cli("publish", "--store", self.fake.url, "--token", TOKEN,
                    "--category", "Bad Slug", str(self.gpk), "--json")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(parse_json(p)["error"]["code"], "invalid_metadata")
        big = Path(self.tmp.name) / "big.md"
        big.write_text("x" * 4001, encoding="utf-8")
        p = run_cli("publish", "--store", self.fake.url, "--token", TOKEN,
                    "--release-notes-file", str(big), str(self.gpk), "--json")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(parse_json(p)["error"]["code"], "invalid_metadata")
        self.assertEqual(len(self.fake.uploads), 0)

    def test_cached_auth_token_used(self):
        with tempfile.TemporaryDirectory() as cfg:
            cdir = Path(cfg) / "playos"
            cdir.mkdir()
            cache = cdir / "auth.json"
            cache.write_text(json.dumps({
                "v": 1, "issuer": "https://auth.playos.dev", "client_id": "playos-cli",
                "access_token": TOKEN, "refresh_token": "rt", "expires_at": 4102444800,
                "default_store": self.fake.url, "username": "alice", "subject": "sub-1"}))
            os.chmod(cache, 0o600)
            p = run_cli("publish", "--store", self.fake.url, str(self.gpk), "--json",
                        env={"XDG_CONFIG_HOME": cfg})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.fake.auth_headers[0], f"Bearer {TOKEN}")
        self.assertNotIn(TOKEN, p.stdout + p.stderr)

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


    def test_publish_propagates_manifest_license(self):
        with tempfile.TemporaryDirectory() as td:
            gpk = make_gpk(td, {"license": "MIT"})
            p = run_cli("publish", "--store", self.fake.url, "--token", TOKEN,
                        str(gpk), "--json")
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            d = parse_json(p)
            self.assertEqual(d.get("license"), "MIT")
            self.assertEqual(self.fake.metadata["com.example.golden"].get("license"), "MIT")

    def test_publish_keeps_existing_metadata_license(self):
        with tempfile.TemporaryDirectory() as td:
            self.fake.metadata["com.example.golden"] = {"license": "Apache-2.0"}
            gpk = make_gpk(td, {"license": "MIT"})
            p = run_cli("publish", "--store", self.fake.url, "--token", TOKEN,
                        str(gpk), "--json")
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            d = parse_json(p)
            self.assertEqual(d.get("license_metadata"), "Apache-2.0")
            self.assertEqual(self.fake.metadata["com.example.golden"].get("license"),
                             "Apache-2.0")

if __name__ == "__main__":
    unittest.main()
