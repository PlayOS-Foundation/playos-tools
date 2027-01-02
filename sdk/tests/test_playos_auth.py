# SPDX-License-Identifier: MIT
"""PlayOS publisher CLI auth tests (Sprint 126): device flow, 0600 cache,
refresh, logout and no token leakage, against an in-process fake OIDC server."""

import base64
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SDK = Path(__file__).resolve().parents[1]
PLAYOS = SDK / "bin" / "playos"
sys.path.insert(0, str(SDK / "py"))

from playos_cli import auth  # noqa: E402
from playos_cli.errors import CliError  # noqa: E402


def make_id_token(username="alice", sub="sub-alice"):
    def b64(obj):
        raw = json.dumps(obj).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return b64({"alg": "none"}) + "." + b64({
        "preferred_username": username, "sub": sub, "email": username + "@example.com",
    }) + ".sig"


class FakeOIDC:
    def __init__(self):
        self.pending = 0
        self.device_requests = []
        self.token_requests = []
        self.revokes = []
        self.variant = None
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode()
                form = {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}
                if self.path == "/realms/playos/protocol/openid-connect/auth/device":
                    fake.device_requests.append(form)
                    if fake.variant == "device_error":
                        self._json(400, {"error": "invalid_client"})
                        return
                    base = f"http://127.0.0.1:{fake.port}"
                    self._json(200, {
                        "device_code": "dev-code-1", "user_code": "ABCD-EFGH",
                        "verification_uri": base + "/device",
                        "verification_uri_complete": base + "/device?code=ABCD-EFGH",
                        "expires_in": 30, "interval": 1,
                    })
                    return
                if self.path == "/realms/playos/protocol/openid-connect/token":
                    fake.token_requests.append(form)
                    if form.get("grant_type") == "refresh_token":
                        if fake.variant == "refresh_fail":
                            self._json(400, {"error": "invalid_grant"})
                            return
                        self._json(200, {
                            "access_token": "access-refreshed", "refresh_token": "refresh-2",
                            "id_token": make_id_token(), "expires_in": 300,
                        })
                        return
                    if fake.pending > 0:
                        fake.pending -= 1
                        self._json(400, {"error": "authorization_pending"})
                        return
                    if fake.variant == "expired":
                        self._json(400, {"error": "expired_token"})
                        return
                    if fake.variant == "denied":
                        self._json(400, {"error": "access_denied"})
                        return
                    self._json(200, {
                        "access_token": "access-1", "refresh_token": "refresh-1",
                        "id_token": make_id_token(), "expires_in": 300,
                    })
                    return
                if self.path == "/realms/playos/protocol/openid-connect/revoke":
                    fake.revokes.append(form)
                    self.send_response(200)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self._json(404, {"error": "not_found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def issuer(self):
        return f"http://127.0.0.1:{self.port}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class AuthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = {"XDG_CONFIG_HOME": self.tmp.name, "HOME": self.tmp.name}
        self.fake = FakeOIDC()

    def tearDown(self):
        self.fake.stop()
        self.tmp.cleanup()

    def test_login_cache_permissions_status_refresh_logout(self):
        self.fake.pending = 1
        out = io.StringIO()
        result = auth.login(self.env, issuer=self.fake.issuer + "/realms/playos",
                            store="https://store.playos.dev", no_browser=True,
                            out=out, sleep=lambda s: None)
        self.assertTrue(result["signed_in"])
        self.assertEqual(result["username"], "alice")
        self.assertEqual(result["subject"], "sub-alice")
        self.assertTrue(result["cache_mode_ok"])
        self.assertNotIn("access-1", json.dumps(result))
        self.assertNotIn("refresh-1", json.dumps(result))
        self.assertIn("ABCD-EFGH", out.getvalue())
        path = Path(auth.cache_path(self.env))
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(path.parent).st_mode), 0o700)
        cache = json.loads(path.read_text())
        self.assertEqual(cache["access_token"], "access-1")
        self.assertEqual(cache["refresh_token"], "refresh-1")
        self.assertEqual(cache["client_id"], "playos-cli")
        self.assertEqual(cache["issuer"], self.fake.issuer)
        self.assertEqual(len(self.fake.token_requests), 2)  # pending then success
        self.assertEqual(self.fake.token_requests[0]["grant_type"],
                         "urn:ietf:params:oauth:grant-type:device_code")
        self.assertEqual(self.fake.token_requests[0]["client_id"], "playos-cli")

        st = auth.status(self.env)
        self.assertTrue(st["signed_in"])
        self.assertTrue(st["cache_mode_ok"])
        self.assertEqual(st["username"], "alice")
        self.assertNotIn("access-1", json.dumps(st))
        self.assertNotIn("refresh-1", json.dumps(st))

        self.assertEqual(auth.access_token(self.env), "access-1")

        # Force expiry -> refresh grant updates the cache atomically.
        cache["expires_at"] = 1
        path.write_text(json.dumps(cache))
        self.assertEqual(auth.access_token(self.env), "access-refreshed")
        refreshed = json.loads(path.read_text())
        self.assertEqual(refreshed["access_token"], "access-refreshed")
        self.assertEqual(refreshed["refresh_token"], "refresh-2")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(self.fake.token_requests[-1]["grant_type"], "refresh_token")

        res = auth.logout(self.env)
        self.assertTrue(res["signed_out"])
        self.assertTrue(res["revoked"])
        self.assertFalse(path.exists())
        self.assertEqual(len(self.fake.revokes), 1)
        self.assertEqual(self.fake.revokes[0]["token"], "refresh-2")
        self.assertEqual(self.fake.revokes[0]["client_id"], "playos-cli")
        with self.assertRaises(CliError) as cm:
            auth.status(self.env)
        self.assertEqual(cm.exception.code, "auth_required")

    def test_device_errors(self):
        self.fake.variant = "expired"
        with self.assertRaises(CliError) as cm:
            auth.login(self.env, issuer=self.fake.issuer, no_browser=True,
                       out=io.StringIO(), sleep=lambda s: None)
        self.assertEqual(cm.exception.code, "auth_expired")
        self.fake.variant = "denied"
        with self.assertRaises(CliError) as cm:
            auth.login(self.env, issuer=self.fake.issuer, no_browser=True,
                       out=io.StringIO(), sleep=lambda s: None)
        self.assertEqual(cm.exception.code, "auth_denied")
        self.fake.variant = "device_error"
        with self.assertRaises(CliError) as cm:
            auth.login(self.env, issuer=self.fake.issuer, no_browser=True,
                       out=io.StringIO(), sleep=lambda s: None)
        self.assertEqual(cm.exception.code, "auth_failed")

    def test_refresh_failure_is_auth_required(self):
        auth.login(self.env, issuer=self.fake.issuer, no_browser=True,
                   out=io.StringIO(), sleep=lambda s: None)
        path = Path(auth.cache_path(self.env))
        cache = json.loads(path.read_text())
        cache["expires_at"] = 1
        path.write_text(json.dumps(cache))
        self.fake.variant = "refresh_fail"
        with self.assertRaises(CliError) as cm:
            auth.access_token(self.env)
        self.assertEqual(cm.exception.code, "auth_required")

    def test_corrupt_cache_is_not_signed_in(self):
        path = Path(auth.cache_path(self.env))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not json")
        self.assertIsNone(auth.load_cache(self.env))
        with self.assertRaises(CliError):
            auth.access_token(self.env)

    def test_cli_status_and_logout(self):
        def run(*args, env=None):
            e = {k: v for k, v in os.environ.items()
                 if k not in ("PLAYOS_MARKETPLACE_TOKEN",)}
            e.update({"XDG_CONFIG_HOME": self.tmp.name, "HOME": self.tmp.name,
                      "PYTHONDONTWRITEBYTECODE": "1"})
            if env:
                e.update(env)
            return subprocess.run([sys.executable, str(PLAYOS), *args],
                                  capture_output=True, text=True, env=e, timeout=60)

        p = run("auth", "status", "--json")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)["error"]["code"], "auth_required")

        p = run("auth", "login", "--issuer", self.fake.issuer, "--no-browser", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        login_doc = json.loads(p.stdout.strip().splitlines()[-1])
        self.assertTrue(login_doc["signed_in"])
        self.assertEqual(login_doc["username"], "alice")
        self.assertIn("ABCD-EFGH", p.stderr)
        self.assertNotIn("access-1", p.stdout + p.stderr)
        self.assertNotIn("refresh-1", p.stdout + p.stderr)

        p = run("auth", "status", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        st = json.loads(p.stdout.strip().splitlines()[-1])
        self.assertTrue(st["signed_in"])
        self.assertEqual(st["username"], "alice")
        self.assertTrue(st["cache_mode_ok"])
        self.assertNotIn("access-1", p.stdout + p.stderr)

        p = run("auth", "logout", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(json.loads(p.stdout.strip().splitlines()[-1])["signed_out"])
        p = run("auth", "status", "--json")
        self.assertEqual(p.returncode, 1)


if __name__ == "__main__":
    unittest.main()
