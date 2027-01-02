#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Sprint 132 host tests: .gpd deltas, deltas.json and publish flow."""

import hashlib
import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SDK_ROOT = Path(__file__).resolve().parents[1]
SDK_PY = SDK_ROOT / "py"
PLAYOS = SDK_ROOT / "bin" / "playos"
if str(SDK_PY) not in sys.path:
    sys.path.insert(0, str(SDK_PY))

from playos_cli import delta, ed25519, package, store  # noqa: E402
from playos_cli.errors import CliError  # noqa: E402


def run_cli(*args, env=None, timeout=60):
    e = os.environ.copy()
    for key in ("PLAYOS_SDK", "PLAYOS_DEV_KEY", "PLAYOS_MARKETPLACE_TOKEN",
                "XDG_CACHE_HOME"):
        e.pop(key, None)
    e["PLAYOS_SDK"] = str(SDK_ROOT)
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


def make_key(tmp, tag="key"):
    seed = bytes.fromhex((tag.encode().hex()[:2] * 32)[:64])
    sec = Path(tmp) / f"{tag}.sec"
    pub = Path(tmp) / f"{tag}.pub"
    sec.write_text(seed.hex() + "\n")
    pub.write_bytes(ed25519.public_key(seed))
    return sec, pub


def make_gpk(tmp, ver, payload, *, key, extra_assets=None):
    proj = Path(tmp) / f"proj-{ver}"
    (proj / "bin").mkdir(parents=True)
    (proj / "assets").mkdir()
    game = proj / "bin" / "game"
    game.write_bytes(b"#!/bin/sh\necho playos\n" + payload)
    os.chmod(game, 0o755)
    (proj / "assets" / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"i" * 64)
    if extra_assets:
        for rel, data in extra_assets.items():
            p = proj / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
    (proj / "manifest.json").write_text(json.dumps({
        "id": "com.example.delta", "name": "Delta Demo", "version": ver,
        "executable": "bin/game", "api_version": 1, "graphics": "gles3",
        "architecture": "x86_64", "controllers": True, "network": False,
        "description": "delta test", "icon": "assets/icon.png",
    }))
    out = Path(tmp) / f"{ver}.gpk"
    package.package_project(proj, out, key=str(key))
    return out


class DeltaUnitTest(unittest.TestCase):
    def test_generate_verify_apply_deterministic_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            key, pub = make_key(tmp)
            pattern = random.Random(132).randbytes(150000)
            base = make_gpk(tmp, "1.0.0", b"old-payload", key=key,
                            extra_assets={"assets/data.bin": pattern})
            target = make_gpk(tmp, "1.0.1", b"new-payload", key=key,
                              extra_assets={"assets/data.bin": pattern + b"B" * 100})
            d1 = tmp / "d1.gpd"
            d2 = tmp / "d2.gpd"
            r1 = delta.generate_delta(base, target, d1, key=str(key))
            r2 = delta.generate_delta(base, target, d2, key=str(key))
            self.assertEqual(d1.read_bytes(), d2.read_bytes())
            self.assertEqual(r1["size"], len(d1.read_bytes()))
            self.assertLess(r1["size"], target.stat().st_size)
            self.assertEqual(r1["from_version"], "1.0.0")
            self.assertEqual(r1["to_version"], "1.0.1")

            v = delta.verify_delta(d1, key=str(pub))
            self.assertTrue(v["ok"])
            self.assertFalse(v["base_verified"])
            base_dir = tmp / "base"
            package.extract_package(base, base_dir, key=str(pub))
            v2 = delta.verify_delta(d1, key=str(pub), base_dir=base_dir)
            self.assertTrue(v2["base_verified"])
            dest = tmp / "target"
            delta.apply_delta(d1, base_dir, dest, key=str(pub))
            self.assertEqual((dest / "bin" / "game").read_bytes(),
                             (tmp / "proj-1.0.1" / "bin" / "game").read_bytes())
            self.assertEqual((dest / "assets" / "data.bin").read_bytes(),
                             pattern + b"B" * 100)
            self.assertTrue(os.access(dest / "bin" / "game", os.X_OK))

            # Base mismatch is rejected.
            (base_dir / "assets" / "data.bin").write_bytes(b"tampered")
            with self.assertRaises(CliError) as cm:
                delta.verify_delta(d1, key=str(pub), base_dir=base_dir)
            self.assertEqual(cm.exception.code, "base_mismatch")

            # Tampered signature and insert blob fail canonical codes.
            raw = bytearray(d1.read_bytes())
            raw[-1] ^= 0x01
            bad_sig = tmp / "bad-sig.gpd"
            bad_sig.write_bytes(raw)
            with self.assertRaises(CliError) as cm:
                delta.verify_delta(bad_sig, key=str(pub))
            self.assertEqual(cm.exception.code, "invalid_signature")
            raw = bytearray(d1.read_bytes())
            raw[10] ^= 0x01
            bad_hdr = tmp / "bad-hdr.gpd"
            bad_hdr.write_bytes(raw)
            with self.assertRaises(CliError) as cm:
                delta.verify_delta(bad_hdr, key=str(pub))
            self.assertIn(cm.exception.code, ("invalid_header", "invalid_structure",
                                              "invalid_signature"))

    def test_cli_delta_and_verify_delta(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            key, pub = make_key(tmp)
            base = make_gpk(tmp, "1.0.0", b"old", key=key)
            target = make_gpk(tmp, "1.0.1", b"new-content", key=key)
            out = tmp / "out.gpd"
            r = run_cli("pkg", "delta", "--from", str(base), "--to", str(target),
                        "-o", str(out), "--key", str(key), "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = parse_json(r)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["to_version"], "1.0.1")
            self.assertTrue(out.is_file())
            r = run_cli("pkg", "verify-delta", str(out), "--key", str(pub), "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(parse_json(r)["ok"])

    def test_deltas_index_signed_and_catalog_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            pkey, ppub = make_key(tmp, "pkgkey")
            base = make_gpk(tmp, "1.0.0", b"old", key=pkey)
            target = make_gpk(tmp, "1.0.1", b"new content" * 100, key=pkey)
            sdir = tmp / "store"
            r = run_cli("store", "init", str(sdir), "--store-id", "test", "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            r = run_cli("store", "add", str(sdir), str(base), "--key", str(ppub),
                        "--no-delta", "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            r = run_cli("publish", "--store", str(sdir), str(target),
                        "--key", str(ppub), "--delta-from", str(base),
                        "--delta-key", str(pkey), "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            result = parse_json(r)
            self.assertTrue(result["ok"])
            self.assertEqual(len(result["deltas"]), 1)
            catalog = json.loads((sdir / "catalog.json").read_text())
            self.assertEqual(catalog["catalog_version"], 1)
            self.assertNotIn("deltas", catalog["items"][0])
            dindex = json.loads((sdir / "deltas.json").read_text())
            self.assertEqual(dindex["deltas_version"], 1)
            self.assertEqual(len(dindex["items"]), 1)
            # Verify with the store public key (not package key).
            r = run_cli("store", "verify", str(sdir), "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            v = parse_json(r)
            self.assertTrue(v["ok"])
            self.assertEqual(v["deltas"], 1)
            self.assertEqual(v["deltas_checked"], 1)
            # Tamper a local delta -> store verify fails.
            rel = f"deltas/{dindex['items'][0]['app_id']}/1.0.0-to-1.0.1.gpd"
            bad = bytearray((sdir / rel).read_bytes())
            bad[-1] ^= 0x01
            (sdir / rel).write_bytes(bad)
            r = run_cli("store", "verify", str(sdir), "--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(parse_json(r)["error"]["code"], "hash_mismatch")


class FakeDeltaMarketplace:
    def __init__(self):
        self.uploads = []
        self.delta_uploads = []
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
                if self.path == "/api/v1/marketplace/packages":
                    fake.uploads.append(body)
                    self._send(201, {
                        "ok": True, "app_id": "com.example.delta",
                        "version": "1.0.1", "type": "game",
                        "sha256": hashlib.sha256(body).hexdigest(),
                        "size": len(body), "status": "draft",
                        "filename": "com.example.delta-1.0.1.gpk",
                        "download_url": "https://store.example/packages/com.example.delta/1.0.1/com.example.delta-1.0.1.gpk",
                    })
                    return
                parts = self.path.strip("/").split("/")
                if (len(parts) == 7 and parts[:4] == ["api", "v1", "marketplace", "packages"]
                        and parts[-1] == "publish"):
                    self._send(200, {"ok": True, "app_id": parts[4],
                                     "version": parts[5], "status": "published",
                                     "catalog_url": "https://store.example/api/v1/marketplace/catalog.json"})
                    return
                if (len(parts) == 7 and parts[:4] == ["api", "v1", "marketplace", "packages"]
                        and parts[-1] == "deltas"):
                    ctype = self.headers.get("Content-Type", "")
                    boundary = ctype.split("boundary=")[-1].encode()
                    marker = b"\r\n\r\n"
                    start = body.index(marker) + len(marker)
                    end = body.rindex(b"\r\n--" + boundary)
                    payload = body[start:end]
                    fake.delta_uploads.append((parts[4], parts[5], payload))
                    self._send(201, {
                        "ok": True, "app_id": parts[4], "from_version": "1.0.0",
                        "to_version": parts[5],
                        "sha256": hashlib.sha256(payload).hexdigest(),
                        "size": len(payload), "status": "stored",
                        "download_url": "https://store.example/deltas/x.gpd",
                    })
                    return
                self._send(404, {"ok": False, "error": {"code": "not_found",
                                                        "message": "not found"}})

            def do_GET(self):
                if self.path == "/api/v1/marketplace/catalog.json":
                    self._send(200, {"catalog_version": 1, "store_id": "official",
                                     "generated_at": "2026-12-28T00:00:00Z",
                                     "items": [], "signature": ""})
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


class HostedPublishDeltaTest(unittest.TestCase):
    def test_publish_with_explicit_delta_uploads(self):
        fake = FakeDeltaMarketplace()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                key, pub = make_key(tmp)
                base = make_gpk(tmp, "1.0.0", b"old", key=key)
                target = make_gpk(tmp, "1.0.1", b"new content", key=key)
                r = run_cli("publish", "--store", fake.url, "--token", "tok",
                            str(target), "--delta-from", str(base),
                            "--key", str(key), "--json")
                self.assertEqual(r.returncode, 0, r.stderr)
                res = parse_json(r)
                self.assertTrue(res["ok"])
                self.assertEqual(len(res["deltas"]), 1)
                self.assertEqual(len(fake.delta_uploads), 1)
                self.assertEqual(fake.delta_uploads[0][0], "com.example.delta")
                self.assertEqual(fake.delta_uploads[0][1], "1.0.1")
                # --no-delta uploads none.
                fake2 = FakeDeltaMarketplace()
                try:
                    r = run_cli("publish", "--store", fake2.url, "--token", "tok",
                                str(target), "--key", str(key), "--no-delta", "--json")
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(fake2.delta_uploads, [])
                finally:
                    fake2.stop()
        finally:
            fake.stop()


if __name__ == "__main__":
    unittest.main()
