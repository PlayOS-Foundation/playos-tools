#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Agent-path smoke: new raylib-2d-starter -> validate -> package -> verify (Sprint 95).

Stdlib only; uses no exported SDK or device. The build step is covered by the exported-SDK
smoke (`sdk/scripts/smoke.sh`) and documented in docs/cookbook.md.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SDK = Path(__file__).resolve().parents[1]
PLAYOS = SDK / "bin" / "playos"
sys.path.insert(0, str(SDK / "py"))
from playos_cli import ed25519  # noqa: E402

TEST_SEED_HEX = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"


def run_cli(*args, env=None, cwd=None):
    e = os.environ.copy()
    for key in ("PLAYOS_SDK", "PLAYOS_TEMPLATES_DIR", "PLAYOS_REFDISTRO",
                "PLAYOS_DEV_KEY", "SOURCE_DATE_EPOCH", "PLAYOS_MARKETPLACE_TOKEN"):
        e.pop(key, None)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        e.update(env)
    return subprocess.run([str(PLAYOS), *args], capture_output=True, text=True,
                          env=e, cwd=cwd)


class TestAgentPath(unittest.TestCase):
    def test_new_starter_validate_package_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            proj = tmp / "agent-game"
            key = tmp / "agent.sec"
            pub = tmp / "agent.pub"
            key.write_text(TEST_SEED_HEX + "\n", encoding="ascii")
            key.chmod(0o600)
            pub.write_bytes(ed25519.public_key(bytes.fromhex(TEST_SEED_HEX)))

            r = run_cli("new", "raylib-2d-starter", str(proj),
                        "--id", "com.example.agentpath", "--name", "Agent Path",
                        "--version", "1.2.3", "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(r.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["template"], "raylib-2d-starter")
            for rel in ("manifest.json", "README.md", "CMakeLists.txt", "src/main.c",
                        "assets/icon.png", "assets/beep.wav"):
                self.assertTrue((proj / rel).is_file(), rel)
            manifest = json.loads((proj / "manifest.json").read_text())
            self.assertEqual(manifest["id"], "com.example.agentpath")
            self.assertEqual(manifest["name"], "Agent Path")
            self.assertEqual(manifest["version"], "1.2.3")
            self.assertEqual(manifest["icon"], "assets/icon.png")

            r = run_cli("validate", str(proj), "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(json.loads(r.stdout)["ok"])

            # Stand-in binary for the host-only packaging step (device build is smoke.sh).
            (proj / "bin").mkdir()
            (proj / "bin" / "game").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            (proj / "bin" / "game").chmod(0o755)
            gpk = tmp / "agent-game.gpk"
            r = run_cli("pkg", "package", str(proj), str(gpk), "--key", str(key), "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            pkg = json.loads(r.stdout)
            self.assertTrue(pkg["ok"])
            self.assertEqual(pkg["app_id"], "com.example.agentpath")
            self.assertEqual(pkg["version"], "1.2.3")
            r = run_cli("pkg", "verify", str(gpk), "--key", str(pub), "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(json.loads(r.stdout)["ok"])
            r = run_cli("pkg", "inspect", str(gpk), "--files", "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            inspected = json.loads(r.stdout)
            files = inspected.get("files") or []
            paths = {f.get("path") for f in files if isinstance(f, dict)}
            self.assertIn("bin/game", paths)
            self.assertIn("assets/beep.wav", paths)


if __name__ == "__main__":
    unittest.main()
