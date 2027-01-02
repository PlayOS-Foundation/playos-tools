#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for Sprint 130: `playos asset check` (playos-asset-check-v1)."""

import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

SDK = Path(__file__).resolve().parents[1]
PLAYOS = SDK / "bin" / "playos"
TEMPLATES_DIR = SDK.parent / "templates"
SAMPLES_DIR = SDK.parent.parent / "playos-samples"
sys.path.insert(0, str(SDK / "py"))

from playos_cli import asset  # noqa: E402


def run_cli(*args, env=None, cwd=None):
    e = os.environ.copy()
    for key in ("PLAYOS_SDK", "PLAYOS_TEMPLATES_DIR", "PLAYOS_REFDISTRO",
                "PLAYOS_DEV_KEY", "SOURCE_DATE_EPOCH", "DISPLAY", "WAYLAND_DISPLAY"):
        e.pop(key, None)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        e.update(env)
    return subprocess.run([str(PLAYOS), *args], capture_output=True, text=True,
                          env=e, cwd=cwd)


def png_bytes(w=128, h=128, ct=6, bd=8, interlace=0, *, crc_ok=True,
              signature=True):
    ihdr = struct.pack(">IIBBBBB", w, h, bd, ct, 0, 0, interlace)
    crc = zlib.crc32(b"IHDR" + ihdr) & 0xFFFFFFFF
    if not crc_ok:
        crc ^= 0x1
    sig = b"\x89PNG\r\n\x1a\n" if signature else b"\x89PNG\r\n\x1aX"
    return sig + struct.pack(">I", 13) + b"IHDR" + ihdr + struct.pack(">I", crc)


def jpeg_bytes(w=128, h=128):
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9
    sof = (b"\xff\xc0" + struct.pack(">H", 17) + b"\x08"
           + struct.pack(">HH", h, w) + b"\x03" + b"\x01\x22\x00" * 3)
    return b"\xff\xd8" + app0 + sof + b"\xff\xd9"


def wav_bytes(n=64):
    body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + struct.pack(
        "<HHIIHH", 1, 1, 8000, 16000, 2, 16) + b"data" + struct.pack("<I", 0)
    return b"RIFF" + struct.pack("<I", len(body)) + body + b"\x00" * n


def ogg_bytes():
    return b"OggS" + b"\x00" * 23


def mp3_bytes():
    return b"ID3" + b"\x00" * 7


def flac_bytes():
    return b"fLaC" + b"\x00" * 38


def spv_bytes():
    return b"\x03\x02\x23\x07" + b"\x00" * 16


def base_manifest(**overrides):
    m = {
        "id": "com.example.asset",
        "name": "Asset Fixture",
        "version": "1.0.0",
        "executable": "bin/game",
        "api_version": 1,
        "architecture": "x86_64",
        "graphics": "gles3",
        "icon": "assets/icon.png",
    }
    m.update(overrides)
    return m


def make_project(tmp, name="proj", *, icon=True, manifest_overrides=None):
    proj = Path(tmp) / name
    (proj / "assets").mkdir(parents=True)
    (proj / "src").mkdir()
    (proj / "assets" / "icon.png").write_bytes(png_bytes())
    (proj / "src" / "main.c").write_text("int main(void){return 0;}\n",
                                         encoding="utf-8")
    m = base_manifest(**(manifest_overrides or {}))
    if not icon:
        m.pop("icon", None)
    (proj / "manifest.json").write_text(json.dumps(m, indent=2) + "\n",
                                        encoding="utf-8")
    return proj


def tree_hash(root):
    h = hashlib.sha256()
    for p in sorted(Path(root).rglob("*")):
        if p.is_file() and not p.is_symlink():
            h.update(str(p.relative_to(root)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


class AssetCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="s130-asset-")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ids(self, report, severity=None):
        return [f["id"] for f in report["findings"]
                if severity is None or f["severity"] == severity]

    def test_good_project_cli_json_and_report(self):
        proj = make_project(self.tmp)
        (proj / "assets" / "beep.wav").write_bytes(wav_bytes())
        (proj / "assets" / "locales").mkdir()
        (proj / "assets" / "locales" / "en.json").write_text(
            json.dumps({"title": "Hello", "start": "Press A"}), encoding="utf-8")
        (proj / "assets" / "locales" / "de.json").write_text(
            json.dumps({"title": "Hallo", "start": "Druecke A"}), encoding="utf-8")
        (proj / "shaders").mkdir()
        (proj / "shaders" / "tri.vert").write_text(
            "#version 450\nvoid main(){}\n", encoding="utf-8")
        (proj / "shaders" / "tri.vert.spv").write_bytes(spv_bytes())
        before = tree_hash(proj)
        r1 = run_cli("asset", "check", str(proj), "--json")
        r2 = run_cli("asset", "check", str(proj), "--json")
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        self.assertEqual(r1.stdout, r2.stdout)
        data = json.loads(r1.stdout)
        self.assertEqual(data["schema"], "playos-asset-check-v1")
        self.assertEqual(data["command"], "asset check")
        self.assertTrue(data["ok"])
        self.assertEqual(data["project"]["id"], "com.example.asset")
        self.assertEqual(data["findings"], [])
        self.assertEqual(data["summary"]["errors"], 0)
        self.assertEqual(data["summary"]["warnings"], 0)
        self.assertGreaterEqual(data["summary"]["files_scanned"], 5)
        self.assertEqual(data["parked"], [])
        # read-only
        self.assertEqual(tree_hash(proj), before)
        # --report equals parsed JSON, '-' writes stdout
        rep = Path(self.tmp) / "report.json"
        r3 = run_cli("asset", "check", str(proj), "--report", str(rep))
        self.assertEqual(r3.returncode, 0)
        self.assertEqual(json.loads(rep.read_text()), data)
        r4 = run_cli("asset", "check", str(proj), "--report", "-")
        self.assertEqual(r4.returncode, 0)
        self.assertEqual(json.loads(r4.stdout), data)
        # human mode
        r5 = run_cli("asset", "check", str(proj))
        self.assertEqual(r5.returncode, 0)
        self.assertIn("asset check: ok", r5.stdout)

    def test_missing_project_and_manifest(self):
        r = run_cli("asset", "check", str(Path(self.tmp) / "nope"), "--json")
        self.assertEqual(r.returncode, 1)
        d = json.loads(r.stdout)
        self.assertFalse(d["ok"])
        self.assertEqual(d["error"]["code"], "project_missing")
        proj = Path(self.tmp) / "empty"
        proj.mkdir()
        r = run_cli("asset", "check", str(proj), "--json")
        self.assertEqual(r.returncode, 1)
        d = json.loads(r.stdout)
        self.assertFalse(d["ok"])
        self.assertIn("asset.manifest", self.ids(d, "error"))
        # malformed JSON manifest
        proj2 = Path(self.tmp) / "badjson"
        proj2.mkdir()
        (proj2 / "manifest.json").write_text("{not json", encoding="utf-8")
        d = asset.run_asset_check(proj2)
        self.assertFalse(d["ok"])
        self.assertIn("asset.manifest", self.ids(d, "error"))

    def test_usage_errors_exit_2(self):
        r = run_cli("asset")
        self.assertEqual(r.returncode, 2)
        r = run_cli("asset", "check", "--json", "--bogus")
        self.assertEqual(r.returncode, 2)

    def test_icon_rules(self):
        proj = make_project(self.tmp, "noicon")
        (proj / "manifest.json").write_text(json.dumps({
            k: v for k, v in base_manifest().items() if k != "icon"
        }), encoding="utf-8")
        d = asset.run_asset_check(proj)
        self.assertIn("asset.icon", self.ids(d, "error"))
        # unsafe path
        proj = make_project(self.tmp, "unsafe", manifest_overrides={"icon": "../x.png"})
        d = asset.run_asset_check(proj)
        self.assertIn("asset.icon", self.ids(d, "error"))
        # non-square, too small, too large, not png, corrupt
        for name, blob, kwargs in [
            ("nonsquare", png_bytes(128, 64), {}),
            ("toosmall", png_bytes(16, 16), {}),
            ("toolarge", png_bytes(2048, 2048), {}),
            ("jpegicon", jpeg_bytes(128, 128), {}),
            ("corrupt", png_bytes(crc_ok=False), {}),
            ("badsig", png_bytes(signature=False), {}),
            ("baddepth", png_bytes(ct=2, bd=4), {}),
        ]:
            proj = make_project(self.tmp, name)
            (proj / "assets" / "icon.png").write_bytes(blob)
            d = asset.run_asset_check(proj)
            self.assertFalse(d["ok"], name)
            self.assertIn("asset.icon", self.ids(d, "error"), name)
        # icon too large bytes (>4 MiB)
        proj = make_project(self.tmp, "bigicon")
        (proj / "assets" / "icon.png").write_bytes(png_bytes() + b"\x00" * (4 * 1024 * 1024))
        d = asset.run_asset_check(proj)
        self.assertIn("asset.icon", self.ids(d, "error"))

    def test_image_rules(self):
        proj = make_project(self.tmp, "imgs")
        (proj / "assets" / "good.jpg").write_bytes(jpeg_bytes(640, 480))
        (proj / "assets" / "good.png").write_bytes(png_bytes(640, 480))
        d = asset.run_asset_check(proj)
        self.assertTrue(d["ok"], d["findings"])
        (proj / "assets" / "bad.png").write_bytes(b"\x89PNG\r\n\x1a\nshort")
        (proj / "assets" / "bad.jpg").write_bytes(b"\xff\xd8\xff\xe0\x00")
        (proj / "assets" / "huge.png").write_bytes(png_bytes(9000, 10))
        d = asset.run_asset_check(proj)
        self.assertFalse(d["ok"])
        paths = {f["path"] for f in d["findings"] if f["id"] == "asset.image"}
        self.assertEqual(paths, {"assets/bad.jpg", "assets/bad.png", "assets/huge.png"})

    def test_audio_rules(self):
        proj = make_project(self.tmp, "audio")
        (proj / "assets" / "a.wav").write_bytes(wav_bytes())
        (proj / "assets" / "b.ogg").write_bytes(ogg_bytes())
        (proj / "assets" / "c.mp3").write_bytes(mp3_bytes())
        (proj / "assets" / "d.flac").write_bytes(flac_bytes())
        (proj / "assets" / "song.mod").write_bytes(b"MOD!")
        d = asset.run_asset_check(proj)
        self.assertTrue(d["ok"], d["findings"])
        self.assertIn("asset.audio", self.ids(d, "warning"))
        for name, blob in [
            ("empty.wav", b""), ("bad.wav", b"RIFFxxxxWAVE"),
            ("bad.ogg", b"notogg"), ("bad.mp3", b"\x00\x00"),
            ("bad.flac", b"flacnope"),
        ]:
            (proj / "assets" / name).write_bytes(blob)
        d = asset.run_asset_check(proj)
        self.assertFalse(d["ok"])
        bad = {f["path"] for f in d["findings"]
               if f["id"] == "asset.audio" and f["severity"] == "error"}
        self.assertEqual(bad, {"assets/" + n for n in (
            "empty.wav", "bad.wav", "bad.ogg", "bad.mp3", "bad.flac")})

    def test_shader_rules(self):
        proj = make_project(self.tmp, "shaders")
        (proj / "shaders").mkdir()
        (proj / "shaders" / "tri.vert").write_text("#version 450\nvoid main(){}\n",
                                                   encoding="utf-8")
        (proj / "shaders" / "tri.vert.spv").write_bytes(spv_bytes())
        d = asset.run_asset_check(proj)
        self.assertTrue(d["ok"], d["findings"])
        (proj / "shaders" / "notes.txt").write_text("hi", encoding="utf-8")
        d = asset.run_asset_check(proj)
        self.assertTrue(d["ok"])
        self.assertIn("asset.shader", self.ids(d, "warning"))
        # negatives
        (proj / "shaders" / "empty.frag").write_text("  \n", encoding="utf-8")
        (proj / "shaders" / "bad.glsl").write_bytes(b"\xff\xfe\x00")
        (proj / "shaders" / "bad.spv").write_bytes(b"\x03\x02\x23\x07" + b"\x00")
        d = asset.run_asset_check(proj)
        self.assertFalse(d["ok"])
        bad = {f["path"] for f in d["findings"]
               if f["id"] == "asset.shader" and f["severity"] == "error"}
        self.assertEqual(bad, {"shaders/empty.frag", "shaders/bad.glsl",
                               "shaders/bad.spv"})

    def test_locale_rules(self):
        proj = make_project(self.tmp, "loc")
        ld = proj / "assets" / "locales"
        ld.mkdir()
        (ld / "en.json").write_text(json.dumps({"a": "A", "b": "B"}), encoding="utf-8")
        (ld / "de.json").write_text(json.dumps({"a": "A", "b": "B"}), encoding="utf-8")
        d = asset.run_asset_check(proj)
        self.assertTrue(d["ok"], d["findings"])
        # parity warnings
        (ld / "fr.json").write_text(json.dumps({"a": "A", "c": "C"}), encoding="utf-8")
        d = asset.run_asset_check(proj)
        self.assertTrue(d["ok"])
        kinds = {f.get("detail", {}).get("kind") for f in d["findings"]
                 if f["id"] == "asset.locale"}
        self.assertIn("missing_keys", kinds)
        self.assertIn("extra_keys", kinds)
        # errors: duplicate key, invalid utf8, nested, bad name, missing en
        (ld / "es.json").write_text('{"a":"A","a":"B"}', encoding="utf-8")
        (ld / "it.json").write_bytes(b'{"a":"\xff"}')
        (ld / "pt.json").write_text('{"a":{"x":"y"}}', encoding="utf-8")
        (ld / "Bad Name.json").write_text('{"a":"A"}', encoding="utf-8")
        (ld / "empty.json").write_text("{}", encoding="utf-8")
        d = asset.run_asset_check(proj)
        self.assertFalse(d["ok"])
        errs = {f["path"] for f in d["findings"]
                if f["id"] == "asset.locale" and f["severity"] == "error"}
        self.assertTrue({"assets/locales/es.json", "assets/locales/it.json",
                         "assets/locales/pt.json",
                         "assets/locales/Bad Name.json"} <= errs)
        # directory exists without en.json
        ld2 = Path(self.tmp) / "loc2"
        proj2 = make_project(self.tmp, "loc2")
        (proj2 / "assets" / "locales").mkdir()
        (proj2 / "assets" / "locales" / "de.json").write_text('{"a":"A"}',
                                                             encoding="utf-8")
        d = asset.run_asset_check(proj2)
        self.assertIn("asset.locale", self.ids(d, "error"))

    def test_path_and_symlink_rules(self):
        proj = make_project(self.tmp, "paths")
        target = Path(self.tmp) / "outside.png"
        target.write_bytes(png_bytes())
        os.symlink(str(target), str(proj / "assets" / "link.png"))
        d = asset.run_asset_check(proj)
        self.assertFalse(d["ok"])
        self.assertIn("asset.path", self.ids(d, "error"))

    def test_size_rules_and_caps(self):
        proj = make_project(self.tmp, "size")
        big = proj / "assets" / "big.wav"
        with open(big, "wb") as fh:
            fh.write(wav_bytes())
            fh.truncate(9 * 1024 * 1024)
        d = asset.run_asset_check(proj)
        self.assertTrue(d["ok"], d["findings"])
        self.assertIn("asset.size", self.ids(d, "warning"))
        huge = proj / "assets" / "huge.bin"
        with open(huge, "wb") as fh:
            fh.truncate(17 * 1024 * 1024)
        d = asset.run_asset_check(proj)
        self.assertIn("asset.size", self.ids(d, "warning"))
        # max_files cap (error)
        proj2 = make_project(self.tmp, "many")
        for i in range(6):
            (proj2 / "assets" / f"n{i}.txt").write_text("x", encoding="utf-8")
        d = asset.run_asset_check(proj2, max_files=3)
        self.assertFalse(d["ok"])
        self.assertIn("asset.size", self.ids(d, "error"))

    def test_deterministic_golden(self):
        proj = make_project(self.tmp, "golden", manifest_overrides={"icon": "assets/icon.png"})
        (proj / "assets" / "x.png").write_bytes(b"bad")
        d1 = asset.run_asset_check(proj)
        d2 = asset.run_asset_check(proj)
        self.assertEqual(json.dumps(d1, sort_keys=True), json.dumps(d2, sort_keys=True))
        paths = [f["path"] for f in d1["findings"]]
        self.assertEqual(paths, sorted(paths))
        self.assertNotIn(str(proj), json.dumps(d1))

    def test_existing_templates_and_samples_pass(self):
        if not TEMPLATES_DIR.is_dir():
            self.skipTest("templates dir not present")
        for tdir in sorted(TEMPLATES_DIR.iterdir()):
            if not (tdir / "manifest.json").is_file():
                continue
            d = asset.run_asset_check(tdir)
            self.assertTrue(d["ok"], f"{tdir.name}: {d['findings']}")
        sample = SAMPLES_DIR / "sdk-reference"
        if sample.is_dir():
            d = asset.run_asset_check(sample)
            self.assertTrue(d["ok"], d["findings"])


if __name__ == "__main__":
    unittest.main()
