#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for PlayOS .gpk packaging, signing and static store tooling (Sprint 93).

Stdlib only; no exported SDK or cryptography package required:
    python3 -m unittest discover -s sdk/tests -v
"""

import hashlib
import json
import os
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

SDK = Path(__file__).resolve().parents[1]
PLAYOS = SDK / "bin" / "playos"
sys.path.insert(0, str(SDK / "py"))

from playos_cli import ed25519, package, store  # noqa: E402
from playos_cli.errors import CliError  # noqa: E402

TEST_SEED_HEX = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
GOLDEN_MERKLE = "a6b30d5277464fcc5b9f0bc4e10341eb250c65dbf2e52858a38e008c3cb35944"
GOLDEN_HEADER_SHA256 = "d41d35d5ddc65227c5dbd0f92d8b5ca7680e9ee8ab49534b8679050fba4e2260"
GOLDEN_PKG_SHA256 = "42545f2b8424baff7336929f2bb56a4a24847300526dbec8e2e0c9a703918d7b"
GOLDEN_SIZE = 1757
GOLDEN_HEADER_LEN = 1199
GOLDEN_TEST_PUB_B64 = "11qYAYKxCrfVS/7TyWQHOg7hcvPapiMlrwIaaPcHURo="
GOLDEN_FILES = [
    {"path": "assets/icon.png", "size": 12,
     "sha256": "68ee4598e64cd28eed508c333dfb14c745677f41e2b012e6256c9b138b304270"},
    {"path": "bin/game", "size": 17,
     "sha256": "306c6ca7407560340797866e077e053627ad409277d1b9da58106fce4cf717cb"},
    {"path": "data/hello.txt", "size": 6,
     "sha256": "5891b5b522d5df086d0ff0b110fbd9d21bb4fc7163af34d08286a2e846f6be03"},
    {"path": "manifest.json", "size": 447,
     "sha256": "2e48516e2629f96c2704779100dbb191992e01fefde747a3ca2ad7073ae0c0d2"},
]

FIXTURE_MANIFEST = {
    "id": "com.example.golden",
    "name": "Golden Game",
    "version": "1.2.0",
    "executable": "bin/game",
    "api_version": 1,
    "architecture": "x86_64",
    "graphics": "gles3",
    "controllers": True,
    "network": False,
    "description": "Golden fixture",
    "icon": "assets/icon.png",
    "leaderboards": [
        {"id": "high", "name": "High score", "score_type": "integer",
         "order": "higher", "min": 0, "max": 1000}],
    "achievements": [
        {"id": "first", "name": "First run", "description": "Finish",
         "points": 10, "target": 1}],
}


def run_cli(*args, env=None, cwd=None):
    e = os.environ.copy()
    for key in ("PLAYOS_SDK", "PLAYOS_TEMPLATES_DIR", "PLAYOS_REFDISTRO",
                "PLAYOS_DEV_KEY", "SOURCE_DATE_EPOCH"):
        e.pop(key, None)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        e.update(env)
    return subprocess.run([str(PLAYOS), *args], capture_output=True, text=True,
                          env=e, cwd=cwd)


def write_key(tmp, name="key.sec", seed_hex=TEST_SEED_HEX):
    p = Path(tmp) / name
    p.write_text(seed_hex + "\n", encoding="ascii")
    p.chmod(0o600)
    return p


def write_pub(tmp, seed_hex=TEST_SEED_HEX, name="key.pub"):
    p = Path(tmp) / name
    p.write_bytes(ed25519.public_key(bytes.fromhex(seed_hex)))
    return p


def make_fixture(tmp, name="golden", manifest_overrides=None, pretty=True):
    proj = Path(tmp) / name
    (proj / "bin").mkdir(parents=True)
    (proj / "assets").mkdir()
    (proj / "data").mkdir()
    (proj / "bin" / "game").write_bytes(b"#!/bin/sh\nexit 0\n")
    (proj / "assets" / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (proj / "data" / "hello.txt").write_bytes(b"hello\n")
    (proj / ".pkgignore").write_text("ignored.txt\ntmp/\n", encoding="utf-8")
    (proj / "ignored.txt").write_text("ignore me\n", encoding="utf-8")
    (proj / "tmp").mkdir()
    (proj / "tmp" / "x.txt").write_text("x", encoding="utf-8")
    (proj / ".hidden").write_text("hidden", encoding="utf-8")
    (proj / "old.gpk").write_bytes(b"old")
    manifest = json.loads(json.dumps(FIXTURE_MANIFEST))
    if manifest_overrides:
        manifest.update(manifest_overrides)
    if pretty:
        (proj / "manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    else:
        (proj / "manifest.json").write_text(
            json.dumps(manifest, separators=(",", ":")), encoding="utf-8")
    return proj, manifest


def fixture_blobs(manifest):
    return {
        "assets/icon.png": b"\x89PNG\r\n\x1a\nfake",
        "bin/game": b"#!/bin/sh\nexit 0\n",
        "data/hello.txt": b"hello\n",
        "manifest.json": package.canonical_json(manifest),
    }


def make_header(manifest, blobs, **overrides):
    entries = []
    leaves = []
    for rel in sorted(blobs, key=lambda s: s.encode("utf-8")):
        data = blobs[rel]
        entries.append({"path": rel, "size": len(data),
                        "sha256": hashlib.sha256(data).hexdigest()})
        leaves.append(hashlib.sha256(
            rel.encode("utf-8") + b"\x00" + data).digest())
    header = {
        "format": "gpk-1",
        "app_id": manifest["id"],
        "type": "game",
        "version": manifest["version"],
        "api_version": manifest["api_version"],
        "architecture": manifest["architecture"],
        "installed_manifest": manifest,
        "files": entries,
        "merkle_root": package.merkle_root(leaves),
        "data_version": 1,
        "sig_alg": "ed25519",
    }
    if isinstance(manifest.get("name"), str):
        header["name"] = manifest["name"]
    if isinstance(manifest.get("graphics"), str):
        header["graphics"] = manifest["graphics"]
    header.update(overrides)
    return header


def write_gpk(path, header, blobs, seed_hex=TEST_SEED_HEX, *, sign=True,
              magic=b"GPK1", siglen_override=None, trailing=b"",
              raw_header_bytes=None, bad_sig=False):
    header_bytes = (package.canonical_json(header) if raw_header_bytes is None
                    else raw_header_bytes)
    payload = b"".join(blobs[e["path"]] for e in header["files"])
    signed = magic + struct.pack("<I", len(header_bytes)) + header_bytes + payload
    if sign:
        sig = ed25519.sign(bytes.fromhex(seed_hex), signed)
        if bad_sig:
            sig = bytes([sig[0] ^ 0xFF]) + sig[1:]
    else:
        sig = b"\x00" * 64
    slen = 64 if siglen_override is None else siglen_override
    Path(path).write_bytes(signed + struct.pack("<I", slen) + sig + trailing)
    return Path(path)


class TestEd25519(unittest.TestCase):
    RFC_VECTORS = [
        ("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
         "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
         "",
         "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
        ("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
         "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
         "72",
         "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
        ("c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7",
         "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
         "af82",
         "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a"),
    ]

    def test_rfc8032_vectors(self):
        for seed_hex, pub_hex, msg_hex, sig_hex in self.RFC_VECTORS:
            seed = bytes.fromhex(seed_hex)
            pub = bytes.fromhex(pub_hex)
            msg = bytes.fromhex(msg_hex)
            self.assertEqual(ed25519.public_key(seed), pub)
            sig = ed25519.sign(seed, msg)
            self.assertEqual(sig, bytes.fromhex(sig_hex))
            self.assertTrue(ed25519.verify(pub, sig, msg))
            self.assertFalse(ed25519.verify(pub, sig, msg + b"!"))
            bad = bytes([sig[0] ^ 1]) + sig[1:]
            self.assertFalse(ed25519.verify(pub, bad, msg))
            self.assertFalse(ed25519.verify(pub, sig[:-1], msg))

    def test_streaming_matches_oneshot(self):
        seed = bytes.fromhex(self.RFC_VECTORS[1][0])
        pub = ed25519.public_key(seed)
        msg = bytes(range(256)) * 17
        chunks = [msg[i:i + 37] for i in range(0, len(msg), 37)]

        def factory():
            return iter(chunks)

        one = ed25519.sign(seed, msg)
        streamed = ed25519.sign_stream(seed, factory)
        self.assertEqual(streamed, one)
        self.assertTrue(ed25519.verify_stream(pub, streamed, factory))
        self.assertTrue(ed25519.verify(pub, one, msg))
        self.assertFalse(
            ed25519.verify_stream(pub, streamed, lambda: iter([b"different"])))

    def test_dev_pubkey_matches_embedded_and_repo(self):
        self.assertEqual(
            package.BUNDLED_DEV_PUBKEY.hex(),
            "ac908bc7d69f3a582c2f62c54b231a9ff2b9814983af3355cffc11473e0cc05d")
        repo_key = SDK.parent.parent / "playos-refdistro" / "keys" / "dev" / "manifest-key.pub"
        if repo_key.is_file():
            self.assertEqual(package.BUNDLED_DEV_PUBKEY, repo_key.read_bytes())
        repo_sec = SDK.parent.parent / "playos-refdistro" / "keys" / "dev" / "manifest-key.sec"
        if repo_sec.is_file():
            seed = bytes.fromhex(repo_sec.read_text().strip())
            self.assertEqual(ed25519.public_key(seed), package.BUNDLED_DEV_PUBKEY)
        hdr = SDK.parent.parent / "playos-init" / "src" / "security" / "game_key.h"
        if hdr.is_file():
            import re
            vals = re.findall(r"0x([0-9a-fA-F]{2})", hdr.read_text())
            self.assertEqual(bytes(int(v, 16) for v in vals),
                             package.BUNDLED_DEV_PUBKEY)

    def test_optional_cryptography_parity(self):
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import (
                Ed25519PrivateKey)
            from cryptography.hazmat.primitives import serialization
        except Exception:
            self.skipTest("cryptography not installed")
        seed = bytes.fromhex(TEST_SEED_HEX)
        msg = b"playos parity check"
        priv = Ed25519PrivateKey.from_private_bytes(seed)
        pub = priv.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.assertEqual(pub, ed25519.public_key(seed))
        self.assertEqual(priv.sign(msg), ed25519.sign(seed, msg))


class TestGoldenPackage(unittest.TestCase):
    def test_golden_package_vector(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj, manifest = make_fixture(tmp)
            key = write_key(tmp)
            out = Path(tmp) / "golden.gpk"
            res = package.package_project(proj, out, key=str(key))
            self.assertEqual(res["merkle_root"], GOLDEN_MERKLE)
            self.assertEqual(res["sha256"], GOLDEN_PKG_SHA256)
            self.assertEqual(res["size"], GOLDEN_SIZE)
            self.assertEqual(res["header_len"], GOLDEN_HEADER_LEN)
            self.assertEqual(res["files"], 4)
            self.assertEqual(res["public_key_b64"], GOLDEN_TEST_PUB_B64)
            self.assertFalse(res["signing_key_created"])
            info = package.inspect_package(out)
            header = info["header"]
            self.assertEqual(
                hashlib.sha256(package.canonical_json(header)).hexdigest(),
                GOLDEN_HEADER_SHA256)
            self.assertEqual(header["files"], GOLDEN_FILES)
            self.assertEqual([f["path"] for f in header["files"]],
                             ["assets/icon.png", "bin/game", "data/hello.txt",
                              "manifest.json"])
            self.assertEqual(header["installed_manifest"], manifest)
            self.assertEqual(header["installed_manifest"]["leaderboards"],
                             manifest["leaderboards"])
            self.assertEqual(header["installed_manifest"]["achievements"],
                             manifest["achievements"])
            # manifest blob is canonical JSON, not the pretty project file
            data = out.read_bytes()
            hlen = struct.unpack_from("<I", data, 4)[0]
            pos = 8 + hlen
            blobs = {}
            for entry in header["files"]:
                blobs[entry["path"]] = data[pos:pos + entry["size"]]
                pos += entry["size"]
            self.assertEqual(blobs["manifest.json"],
                             package.canonical_json(manifest))
            pub = write_pub(tmp)
            verified = package.verify_package(out, key=str(pub))
            self.assertTrue(verified["ok"])
            self.assertEqual(verified["app_id"], "com.example.golden")
            self.assertEqual(verified["merkle_root"], GOLDEN_MERKLE)
            self.assertEqual(verified["sha256"], GOLDEN_PKG_SHA256)
            names = [c["name"] for c in verified["checks"]]
            self.assertIn("structure", names)
            self.assertIn("signature", names)
            self.assertIn("merkle", names)
            with self.assertRaises(CliError) as cm:
                package.verify_package(out)  # default dev key, wrong for test seed
            self.assertEqual(cm.exception.code, "invalid_signature")

    def test_determinism_across_paths_and_mtimes(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj_a, _ = make_fixture(tmp, "alpha")
            proj_b, _ = make_fixture(tmp, "beta")
            os.utime(proj_a / "data" / "hello.txt", (1000000000, 1000000000))
            os.utime(proj_b / "data" / "hello.txt", (1700000000, 1700000000))
            key = write_key(tmp)
            out_a = Path(tmp) / "a.gpk"
            out_b = Path(tmp) / "b.gpk"
            res_a = package.package_project(proj_a, out_a, key=str(key))
            res_b = package.package_project(proj_b, out_b, key=str(key))
            self.assertEqual(res_a["sha256"], res_b["sha256"])
            self.assertEqual(res_a["sha256"], GOLDEN_PKG_SHA256)
            self.assertEqual(out_a.read_bytes(), out_b.read_bytes())

    def test_manifest_whitespace_and_key_order_irrelevant(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj_a, _ = make_fixture(tmp, "pretty", pretty=True)
            proj_b, _ = make_fixture(tmp, "compact", pretty=False)
            key = write_key(tmp)
            res_a = package.package_project(proj_a, Path(tmp) / "a.gpk", key=str(key))
            res_b = package.package_project(proj_b, Path(tmp) / "b.gpk", key=str(key))
            self.assertEqual(res_a["sha256"], res_b["sha256"])

    def test_output_inside_project_is_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj, _ = make_fixture(tmp)
            key = write_key(tmp)
            out = proj / "release.bin"  # not *.gpk: output path must be excluded
            res1 = package.package_project(proj, out, key=str(key))
            self.assertEqual(res1["sha256"], GOLDEN_PKG_SHA256)
            res2 = package.package_project(proj, out, key=str(key))
            self.assertEqual(res2["sha256"], GOLDEN_PKG_SHA256)

    def test_symlink_and_missing_files_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj, _ = make_fixture(tmp)
            os.symlink("data/hello.txt", proj / "link.txt")
            r = run_cli("pkg", "package", str(proj), str(Path(tmp) / "x.gpk"),
                        "--json", env={"PLAYOS_SDK": str(SDK)})
            self.assertEqual(r.returncode, 3)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],
                             "unsupported_file")
        with tempfile.TemporaryDirectory() as tmp:
            proj, _ = make_fixture(tmp)
            (proj / "bin" / "game").unlink()
            r = run_cli("pkg", "package", str(proj), str(Path(tmp) / "x.gpk"),
                        "--json", env={"PLAYOS_SDK": str(SDK)})
            self.assertEqual(r.returncode, 3)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],
                             "missing_executable")

    def test_invalid_manifest_and_missing_key_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj, _ = make_fixture(tmp)
            m = json.loads((proj / "manifest.json").read_text())
            del m["name"]
            (proj / "manifest.json").write_text(json.dumps(m))
            r = run_cli("pkg", "package", str(proj), str(Path(tmp) / "x.gpk"),
                        "--json", env={"PLAYOS_SDK": str(SDK)})
            self.assertEqual(r.returncode, 2)
            payload = json.loads(r.stdout)
            self.assertEqual(payload["error"]["code"], "invalid_manifest")
            self.assertTrue(payload.get("errors"))
        with tempfile.TemporaryDirectory() as tmp:
            proj, _ = make_fixture(tmp)
            r = run_cli("pkg", "package", str(proj), str(Path(tmp) / "x.gpk"),
                        "--key", str(Path(tmp) / "missing.sec"), "--json",
                        env={"PLAYOS_SDK": str(SDK)})
            self.assertEqual(r.returncode, 4)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],
                             "key_not_found")

    def test_default_dev_key_generation_and_no_secret_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj, _ = make_fixture(tmp)
            home = Path(tmp) / "home"
            home.mkdir()
            out = Path(tmp) / "p.gpk"
            env = {"PLAYOS_SDK": str(SDK), "HOME": str(home)}
            r = run_cli("pkg", "package", str(proj), str(out), "--json", env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["signing_key_created"])
            sec = home / ".playos" / "dev-key.sec"
            pub = home / ".playos" / "dev-key.pub"
            self.assertTrue(sec.is_file())
            self.assertTrue(pub.is_file())
            self.assertEqual(sec.stat().st_mode & 0o777, 0o600)
            self.assertEqual(len(sec.read_text().strip()), 64)
            self.assertEqual(len(pub.read_bytes()), 32)
            seed_text = sec.read_text().strip()
            self.assertNotIn(seed_text, r.stdout + r.stderr)
            # default verify uses the bundled dev key -> signature mismatch
            r_def = run_cli("pkg", "verify", str(out), "--json", env=env)
            self.assertEqual(r_def.returncode, 1)
            self.assertEqual(json.loads(r_def.stdout)["error"]["code"],
                             "invalid_signature")
            # verifying with the generated public key succeeds
            r_ok = run_cli("pkg", "verify", str(out), "--key", str(pub),
                           "--json", env=env)
            self.assertEqual(r_ok.returncode, 0, r_ok.stdout)
            self.assertTrue(json.loads(r_ok.stdout)["ok"])

    def test_repo_dev_key_compat(self):
        repo_sec = SDK.parent.parent / "playos-refdistro" / "keys" / "dev" / "manifest-key.sec"
        if not repo_sec.is_file():
            self.skipTest("playos-refdistro sibling not present")
        with tempfile.TemporaryDirectory() as tmp:
            proj, _ = make_fixture(tmp)
            out = Path(tmp) / "dev.gpk"
            r = run_cli("pkg", "package", str(proj), str(out), "--key", str(repo_sec),
                        "--json", env={"PLAYOS_SDK": str(SDK)})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = run_cli("pkg", "verify", str(out), env={"PLAYOS_SDK": str(SDK)})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("signature  OK (dev key)", r.stdout)

    def test_inspect_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj, _ = make_fixture(tmp)
            key = write_key(tmp)
            out = Path(tmp) / "pkg.gpk"
            package.package_project(proj, out, key=str(key))
            r = run_cli("pkg", "inspect", str(out), "--files")
            self.assertEqual(r.returncode, 0)
            self.assertEqual(r.stdout.strip().splitlines(),
                             ["assets/icon.png", "bin/game", "data/hello.txt",
                              "manifest.json"])
            r = run_cli("pkg", "inspect", str(out), "--json")
            payload = json.loads(r.stdout)
            self.assertEqual(payload["header"]["app_id"], "com.example.golden")
            bad = Path(tmp) / "bad.gpk"
            bad.write_bytes(b"nope")
            r = run_cli("pkg", "inspect", str(bad), "--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],
                             "unsupported_format")


class TestTamperMatrix(unittest.TestCase):
    def _verify_code(self, path, *extra):
        args = ["pkg", "verify", str(path), *extra]
        if "--key" not in extra:
            key_path = Path(str(path) + ".pub")
            key_path.write_bytes(ed25519.public_key(bytes.fromhex(TEST_SEED_HEX)))
            args += ["--key", str(key_path)]
        r = run_cli(*args, "--json", env={"PLAYOS_SDK": str(SDK)})
        self.assertNotEqual(r.returncode, 0, r.stdout)
        payload = json.loads(r.stdout)
        self.assertFalse(payload["ok"])
        return payload["error"]["code"]

    def test_container_and_header_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj, manifest = make_fixture(tmp)
            blobs = fixture_blobs(manifest)
            pub = write_pub(tmp)
            base = Path(tmp) / "base.gpk"
            package.package_project(proj, base, key=str(write_key(tmp)))
            # bad magic
            p = Path(tmp) / "badmagic.gpk"
            data = bytearray(base.read_bytes())
            data[0:4] = b"GPK0"
            p.write_bytes(bytes(data))
            self.assertEqual(self._verify_code(p), "unsupported_format")
            # truncated
            p = Path(tmp) / "trunc.gpk"
            p.write_bytes(base.read_bytes()[:100])
            self.assertEqual(self._verify_code(p), "invalid_structure")
            # trailing bytes
            p = Path(tmp) / "trail.gpk"
            p.write_bytes(base.read_bytes() + b"\x00" * 68)
            self.assertEqual(self._verify_code(p), "invalid_structure")
            # sig_len != 64
            p = Path(tmp) / "siglen.gpk"
            write_gpk(p, make_header(manifest, blobs), blobs, siglen_override=63)
            self.assertEqual(self._verify_code(p), "invalid_structure")
            # invalid header JSON
            p = Path(tmp) / "badjson.gpk"
            write_gpk(p, make_header(manifest, blobs), blobs, raw_header_bytes=b"{bad")
            self.assertEqual(self._verify_code(p), "invalid_header")
            # format / type / api / arch
            for override, code in [
                ({"format": "gpk-2"}, "unsupported_format"),
                ({"type": "theme"}, "unsupported_type"),
                ({"api_version": 2}, "api_too_new"),
                ({"architecture": "aarch64"}, "arch_mismatch"),
                ({"sig_alg": "rsa"}, "invalid_header"),
            ]:
                p = Path(tmp) / f"{code}.gpk"
                write_gpk(p, make_header(manifest, blobs, **override), blobs)
                self.assertEqual(self._verify_code(p), code, override)

    def test_path_and_file_list_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, manifest = make_fixture(tmp)
            blobs = fixture_blobs(manifest)
            # unsafe path
            unsafe_blobs = dict(blobs)
            unsafe_blobs["../evil"] = b"x"
            p = Path(tmp) / "unsafe.gpk"
            write_gpk(p, make_header(manifest, unsafe_blobs), unsafe_blobs)
            self.assertEqual(self._verify_code(p), "unsafe_path")
            # duplicate path
            header = make_header(manifest, blobs)
            header["files"].append(dict(header["files"][0]))
            p = Path(tmp) / "dup.gpk"
            write_gpk(p, header, blobs)
            self.assertEqual(self._verify_code(p), "duplicate_path")
            # unsorted files
            header = make_header(manifest, blobs)
            header["files"] = list(reversed(header["files"]))
            p = Path(tmp) / "unsorted.gpk"
            write_gpk(p, header, blobs)
            self.assertEqual(self._verify_code(p), "invalid_header")
            # missing manifest.json
            no_manifest = {k: v for k, v in blobs.items() if k != "manifest.json"}
            p = Path(tmp) / "nomanifest.gpk"
            write_gpk(p, make_header(manifest, no_manifest), no_manifest)
            self.assertEqual(self._verify_code(p), "manifest_missing")

    def test_manifest_and_hash_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, manifest = make_fixture(tmp)
            blobs = fixture_blobs(manifest)
            # app_id != installed_manifest.id
            bad_id = json.loads(json.dumps(manifest))
            bad_id["id"] = "com.example.other"
            p = Path(tmp) / "badid.gpk"
            write_gpk(p, make_header(manifest, blobs, installed_manifest=bad_id),
                      blobs)
            self.assertEqual(self._verify_code(p), "manifest_mismatch")
            # manifest.json blob differs from installed_manifest
            other = json.loads(json.dumps(manifest))
            other["name"] = "Different"
            mismatch_blobs = dict(blobs)
            mismatch_blobs["manifest.json"] = package.canonical_json(other)
            p = Path(tmp) / "manifestmismatch.gpk"
            write_gpk(p, make_header(manifest, mismatch_blobs), mismatch_blobs)
            self.assertEqual(self._verify_code(p), "manifest_mismatch")
            # invalid installed manifest (missing required field)
            invalid = json.loads(json.dumps(manifest))
            del invalid["name"]
            invalid_blobs = dict(blobs)
            invalid_blobs["manifest.json"] = package.canonical_json(invalid)
            p = Path(tmp) / "invalidmanifest.gpk"
            write_gpk(p, make_header(invalid, invalid_blobs), invalid_blobs)
            self.assertEqual(self._verify_code(p), "invalid_manifest")
            # executable absent from files
            no_exe = {k: v for k, v in blobs.items() if k != "bin/game"}
            p = Path(tmp) / "noexe.gpk"
            write_gpk(p, make_header(manifest, no_exe), no_exe)
            self.assertEqual(self._verify_code(p), "invalid_manifest")
            # icon absent from files
            no_icon = {k: v for k, v in blobs.items() if k != "assets/icon.png"}
            p = Path(tmp) / "noicon.gpk"
            write_gpk(p, make_header(manifest, no_icon), no_icon)
            self.assertEqual(self._verify_code(p), "invalid_manifest")
            # SHA-256 mismatch (signed header with wrong file digest)
            header = make_header(manifest, blobs)
            for e in header["files"]:
                if e["path"] == "data/hello.txt":
                    e["sha256"] = "0" * 64
            p = Path(tmp) / "hash.gpk"
            write_gpk(p, header, blobs)
            self.assertEqual(self._verify_code(p), "hash_mismatch")
            # size mismatch (declared file size differs from payload)
            header = make_header(manifest, blobs)
            for e in header["files"]:
                if e["path"] == "data/hello.txt":
                    e["size"] += 1
            p = Path(tmp) / "size.gpk"
            write_gpk(p, header, blobs)
            self.assertEqual(self._verify_code(p), "size_mismatch")
            # bad merkle root (signed header with wrong root)
            header = make_header(manifest, blobs, merkle_root="0" * 64)
            p = Path(tmp) / "merkle.gpk"
            write_gpk(p, header, blobs)
            self.assertEqual(self._verify_code(p), "bad_merkle")

    def test_signature_checked_first_and_key_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj, manifest = make_fixture(tmp)
            blobs = fixture_blobs(manifest)
            # tampered blob under a valid signature range -> signature fails first
            p = Path(tmp) / "tampered_blob.gpk"
            header = make_header(manifest, blobs)
            write_gpk(p, header, blobs)
            data = bytearray(p.read_bytes())
            hlen = struct.unpack_from("<I", data, 4)[0]
            pos = 8 + hlen
            data[pos] ^= 0xFF
            p.write_bytes(bytes(data))
            self.assertEqual(self._verify_code(p), "invalid_signature")
            # flipped signature
            p2 = Path(tmp) / "badsig.gpk"
            write_gpk(p2, make_header(manifest, blobs), blobs, bad_sig=True)
            self.assertEqual(self._verify_code(p2), "invalid_signature")
            # wrong public key
            p3 = Path(tmp) / "good.gpk"
            write_gpk(p3, make_header(manifest, blobs), blobs)
            wrong = write_pub(tmp, seed_hex=self.RFC2_SEED, name="wrong.pub")
            r = run_cli("pkg", "verify", str(p3), "--key", str(wrong), "--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],
                             "invalid_signature")
            # correct key passes
            good_pub = write_pub(tmp)
            r = run_cli("pkg", "verify", str(p3), "--key", str(good_pub), "--json")
            self.assertEqual(r.returncode, 0, r.stdout)
            # compatibility checks precede signature
            p4 = Path(tmp) / "apinew.gpk"
            write_gpk(p4, make_header(manifest, blobs, api_version=2), blobs,
                      bad_sig=True)
            self.assertEqual(self._verify_code(p4), "api_too_new")

    RFC2_SEED = "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb"


class TestStore(unittest.TestCase):
    def _pkg(self, tmp, name="pkg", **manifest_overrides):
        proj, manifest = make_fixture(tmp, name, manifest_overrides or None)
        out = Path(tmp) / f"{name}.gpk"
        res = package.package_project(proj, out, key=str(write_key(tmp)))
        return out, res, manifest

    def test_bundled_schema_pins_and_catalog_validation(self):
        self.assertEqual(package.bundled_schema_sha256("catalog-v1.json"),
                         package.CATALOG_SCHEMA_SHA256)
        self.assertEqual(package.bundled_schema_sha256("gpk-header-v1.json"),
                         package.HEADER_SCHEMA_SHA256)
        self.assertEqual(package.bundled_schema_sha256("gpd-header-v1.json"),
                         package.GPD_HEADER_SCHEMA_SHA256)
        self.assertEqual(package.bundled_schema_sha256("store-deltas-v1.json"),
                         package.STORE_DELTAS_SCHEMA_SHA256)
        spec_dir = SDK.parent.parent / "playos-spec" / "schemas"
        if (spec_dir / "catalog-v1.json").is_file():
            self.assertEqual(package.bundled_schema_bytes("catalog-v1.json"),
                             (spec_dir / "catalog-v1.json").read_bytes())
        if (spec_dir / "gpk-header-v1.json").is_file():
            self.assertEqual(package.bundled_schema_bytes("gpk-header-v1.json"),
                             (spec_dir / "gpk-header-v1.json").read_bytes())
        for name in ("gpd-header-v1.json", "store-deltas-v1.json"):
            if (spec_dir / name).is_file():
                self.assertEqual(package.bundled_schema_bytes(name),
                                 (spec_dir / name).read_bytes())
        good = {
            "catalog_version": 1, "store_id": "s",
            "generated_at": "2026-12-26T00:00:00Z", "items": [], "signature": "",
        }
        self.assertEqual(store.validate_catalog(good), [])
        bad = dict(good)
        bad["items"] = [{"app_id": "x", "type": "game", "version": "1",
                         "size": 1, "sha256": "0" * 64,
                         "url": "https://e/x.gpk"}]  # missing min_api
        self.assertTrue(store.validate_catalog(bad))
        bad2 = dict(good)
        bad2["extra"] = 1
        self.assertTrue(store.validate_catalog(bad2))

    def test_keygen_and_init(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "store"
            r = run_cli("store", "keygen", str(sdir), "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(len(payload["public_key_b64"]), 44)
            self.assertEqual(len(payload["public_key_fingerprint"]), 64)
            sec = sdir / "store.key.sec"
            pub = sdir / "store.key.pub"
            self.assertEqual(sec.stat().st_mode & 0o777, 0o600)
            self.assertEqual(len(pub.read_bytes()), 32)
            self.assertEqual(
                payload["public_key_b64"],
                package.pubkey_b64(pub.read_bytes()))
            # refuses overwrite; --force replaces
            r = run_cli("store", "keygen", str(sdir), "--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(json.loads(r.stdout)["error"]["code"], "key_exists")
            first_pub = pub.read_bytes()
            r = run_cli("store", "keygen", str(sdir), "--force", "--json")
            self.assertEqual(r.returncode, 0)
            self.assertNotEqual(pub.read_bytes(), first_pub)
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "mystore"
            r = run_cli("store", "init", str(sdir), "--store-id", "teststore",
                        "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertEqual(payload["store_id"], "teststore")
            self.assertTrue(payload["key_created"])
            catalog = json.loads((sdir / "catalog.json").read_text())
            self.assertEqual(set(catalog.keys()),
                             {"catalog_version", "store_id", "generated_at",
                              "items", "signature"})
            self.assertEqual(catalog["signature"], "")
            self.assertEqual(catalog["items"], [])
            self.assertTrue((sdir / "store.key.sec").is_file())
            self.assertTrue((sdir / "store.key.pub").is_file())
            # existing catalog refused
            r = run_cli("store", "init", str(sdir), "--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],
                             "catalog_exists")
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "defaultid"
            r = run_cli("store", "init", str(sdir), "--json")
            self.assertEqual(r.returncode, 0)
            self.assertEqual(json.loads(r.stdout)["store_id"], "defaultid")

    def test_sign_catalog_determinism_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "store"
            run_cli("store", "init", str(sdir), "--store-id", "s")
            r = run_cli("store", "verify", str(sdir), "--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],
                             "invalid_catalog_signature")
            r = run_cli("store", "sign-catalog", str(sdir),
                        "--generated-at", "2026-12-26T00:00:00Z", "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            first = (sdir / "catalog.json").read_bytes()
            r = run_cli("store", "sign-catalog", str(sdir),
                        "--generated-at", "2026-12-26T00:00:00Z", "--json")
            self.assertEqual(r.returncode, 0)
            self.assertEqual((sdir / "catalog.json").read_bytes(), first)
            r = run_cli("store", "verify", str(sdir), "--json")
            self.assertEqual(r.returncode, 0, r.stdout)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["items"], 0)
            # tamper catalog -> signature invalid
            catalog = json.loads((sdir / "catalog.json").read_text())
            catalog["store_id"] = "evil"
            (sdir / "catalog.json").write_text(json.dumps(catalog))
            r = run_cli("store", "verify", str(sdir), "--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],
                             "invalid_catalog_signature")

    def test_add_verify_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "store"
            run_cli("store", "init", str(sdir), "--store-id", "s")
            gpk, pkg_res, _ = self._pkg(tmp)
            pub = write_pub(tmp)
            r = run_cli("store", "add", str(sdir), str(gpk),
                        "--base-url", "https://store.example/",
                        "--key", str(pub), "--json")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            payload = json.loads(r.stdout)
            item = payload["item"]
            self.assertEqual(item["app_id"], "com.example.golden")
            self.assertEqual(item["type"], "game")
            self.assertEqual(item["version"], "1.2.0")
            self.assertEqual(item["min_api"], 1)
            self.assertEqual(item["size"], pkg_res["size"])
            self.assertEqual(item["sha256"], pkg_res["sha256"])
            self.assertEqual(item["url"],
                             "https://store.example/com.example.golden-1.2.0.gpk")
            self.assertEqual(item["name"], "Golden Game")
            stored = sdir / "com.example.golden-1.2.0.gpk"
            self.assertTrue(stored.is_file())
            catalog = json.loads((sdir / "catalog.json").read_text())
            self.assertEqual(len(catalog["items"]), 1)
            self.assertTrue(catalog["signature"])
            r = run_cli("store", "verify", str(sdir), "--json")
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertEqual(json.loads(r.stdout)["items_checked"], 1)
            # tamper stored package -> hash_mismatch
            data = bytearray(stored.read_bytes())
            data[-1] ^= 0xFF
            stored.write_bytes(bytes(data))
            r = run_cli("store", "verify", str(sdir), "--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],
                             "hash_mismatch")
            # restore package; tamper catalog sha (re-sign to isolate) -> hash
            stored.write_bytes(gpk.read_bytes())
            cat = json.loads((sdir / "catalog.json").read_text())
            cat["items"][0]["sha256"] = "0" * 64
            # re-sign with the store key so only the item hash is wrong
            seed = store._load_store_secret(sdir)
            cat = store._sign_catalog_document(cat, seed)
            (sdir / "catalog.json").write_bytes(package.canonical_json(cat))
            r = run_cli("store", "verify", str(sdir), "--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],
                             "hash_mismatch")
            # missing local package is skipped, catalog still verifies
            stored.unlink()
            r = run_cli("store", "verify", str(sdir), "--json")
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertEqual(json.loads(r.stdout)["items_skipped"], 1)

    def test_add_refuses_unverified_and_replaces_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "store"
            run_cli("store", "init", str(sdir), "--store-id", "s")
            gpk, _, manifest = self._pkg(tmp)
            pub = write_pub(tmp)
            r = run_cli("store", "add", str(sdir), str(gpk),
                        "--base-url", "https://store.example/",
                        "--key", str(pub), "--json")
            self.assertEqual(r.returncode, 0)
            # tampered package refused
            bad = Path(tmp) / "bad.gpk"
            data = bytearray(gpk.read_bytes())
            data[-1] ^= 0xFF
            bad.write_bytes(bytes(data))
            before = (sdir / "catalog.json").read_bytes()
            r = run_cli("store", "add", str(sdir), str(bad),
                        "--base-url", "https://store.example/",
                        "--key", str(pub), "--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],
                             "invalid_signature")
            self.assertEqual((sdir / "catalog.json").read_bytes(), before)
            # add a newer version -> single item replaced
            m = json.loads(json.dumps(manifest))
            m["version"] = "1.3.0"
            proj = Path(tmp) / "v13"
            shutil.copytree(Path(tmp) / "pkg", proj)
            (proj / "manifest.json").write_text(json.dumps(m, indent=2))
            gpk2 = Path(tmp) / "v13.gpk"
            package.package_project(proj, gpk2, key=str(write_key(tmp)))
            r = run_cli("store", "add", str(sdir), str(gpk2),
                        "--base-url", "https://store.example/",
                        "--key", str(pub), "--json")
            self.assertEqual(r.returncode, 0, r.stdout)
            catalog = json.loads((sdir / "catalog.json").read_text())
            self.assertEqual(len(catalog["items"]), 1)
            self.assertEqual(catalog["items"][0]["version"], "1.3.0")
            self.assertEqual(
                catalog["items"][0]["url"],
                "https://store.example/com.example.golden-1.3.0.gpk")

    def test_publish_and_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "store"
            run_cli("store", "init", str(sdir), "--store-id", "s")
            gpk, _, _ = self._pkg(tmp)
            pub = write_pub(tmp)
            r = run_cli("publish", "--store", str(sdir), str(gpk),
                        "--base-url", "https://store.example/",
                        "--key", str(pub), "--json")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["filename"], "com.example.golden-1.2.0.gpk")
            r = run_cli("publish", "--store", str(sdir), str(gpk),
                        "--token", "abc", "--json")
            self.assertEqual(r.returncode, 2)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],
                             "usage")
            r = run_cli("publish", "--store", "https://example.com/store",
                        str(gpk), "--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],
                             "auth_required")
            r = run_cli("publish", "--store", "ftp://example.com/store",
                        str(gpk), "--json")
            self.assertEqual(r.returncode, 2)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],
                             "unsupported_store_url")
            r = run_cli("publish", "--store", str(Path(tmp) / "nostore"),
                        str(gpk), "--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(json.loads(r.stdout)["error"]["code"],
                             "store_not_initialized")

    def test_serve_http_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "store"
            run_cli("store", "init", str(sdir), "--store-id", "s")
            gpk, _, _ = self._pkg(tmp)
            pub = write_pub(tmp)
            r = run_cli("store", "add", str(sdir), str(gpk),
                        "--base-url", "http://127.0.0.1:1/",
                        "--key", str(pub), "--json")
            self.assertEqual(r.returncode, 0)
            e = os.environ.copy()
            e["PYTHONDONTWRITEBYTECODE"] = "1"
            proc = subprocess.Popen(
                [str(PLAYOS), "store", "serve", str(sdir), "--host", "127.0.0.1",
                 "--port", "0", "--json"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=e)
            try:
                ready, _, _ = select.select([proc.stdout], [], [], 15)
                if not ready:
                    self.fail("store serve did not start: " +
                              (proc.stderr.read() if proc.poll() is not None else "timeout"))
                line = proc.stdout.readline()
                startup = json.loads(line)
                self.assertTrue(startup["ok"])
                self.assertGreater(startup["port"], 0)
                self.assertIn("/catalog.json", startup["catalog_url"])
                with urllib.request.urlopen(startup["catalog_url"], timeout=5) as resp:
                    served = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(served["store_id"], "s")
                self.assertEqual(served["items"][0]["app_id"], "com.example.golden")
                item_url = startup["catalog_url"].rsplit("/", 1)[0] + "/" + \
                    served["items"][0]["url"].rsplit("/", 1)[-1]
                with urllib.request.urlopen(item_url, timeout=5) as resp:
                    served_pkg = resp.read()
                self.assertEqual(served_pkg, gpk.read_bytes())
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.stderr is not None:
                    proc.stderr.close()


if __name__ == "__main__":
    unittest.main()
