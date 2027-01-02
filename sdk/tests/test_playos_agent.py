#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for Sprint 137: context, explain/catalogue and project AGENTS.md."""

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SDK = Path(__file__).resolve().parents[1]
PLAYOS = SDK / "bin" / "playos"
TEMPLATES_DIR = SDK.parent / "templates"
DOCS_DIR = SDK.parent / "docs"
sys.path.insert(0, str(SDK / "py"))

from playos_cli import asset, check, codes, context, project_agents  # noqa: E402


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


def cli_error_codes_from_source():
    found = set()
    for path in sorted((SDK / "py" / "playos_cli").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "CliError"):
                for kw in node.keywords:
                    if kw.arg == "code" and isinstance(kw.value, ast.Constant):
                        if isinstance(kw.value.value, str):
                            found.add(kw.value.value)
    return found


class ContextTests(unittest.TestCase):
    def test_context_cli_json_deterministic_bounded(self):
        env = {"PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR)}
        r1 = run_cli("context", "--json", env=env)
        r2 = run_cli("context", "--json", env=env)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertEqual(r1.stdout, r2.stdout)
        self.assertLessEqual(len(r1.stdout.encode("utf-8")),
                             context.MAX_CONTEXT_JSON_BYTES)
        data = json.loads(r1.stdout)
        self.assertEqual(data["schema"], "playos-sdk-context-v1")
        self.assertIn("cli_version", data)
        self.assertIn("version", data["api"])
        self.assertIn("minor", data["api"])
        self.assertIsInstance(data["api"]["exported"], bool)
        self.assertIsInstance(data["api"]["headers"], list)
        self.assertIsInstance(data["api"]["symbols"], list)
        self.assertEqual([p["id"] for p in data["profiles"]],
                         ["device", "desktop", "emulator", "session"])
        self.assertEqual(len(data["templates"]), 9)
        self.assertIsInstance(data["manifest_schema"], dict)
        for cmd in ("asset", "context", "explain", "mcp", "session", "test"):
            self.assertIn(cmd, data["commands"])
        self.assertGreater(len(data["error_codes"]), 100)
        for entry in data["error_codes"]:
            self.assertEqual(set(entry), {"code", "kind", "summary", "doc"})
        self.assertTrue(data["limits"])
        for doc in data["docs"]:
            self.assertTrue((DOCS_DIR.parent / doc["path"]).is_file(), doc["path"])
        self.assertNotIn(str(SDK.resolve()), r1.stdout)

    def test_context_markdown_and_format_alias(self):
        env = {"PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR)}
        r_md = run_cli("context", "--format", "markdown", env=env)
        self.assertEqual(r_md.returncode, 0)
        self.assertIn("# PlayOS SDK context", r_md.stdout)
        self.assertIn("## Profiles", r_md.stdout)
        r_json = run_cli("context", "--format", "json", env=env)
        r_alias = run_cli("context", "--json", env=env)
        self.assertEqual(json.loads(r_json.stdout), json.loads(r_alias.stdout))

    def test_context_template_filter_and_unknown(self):
        env = {"PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR)}
        r = run_cli("context", "--json", "--template", "raylib-game", env=env)
        self.assertEqual(r.returncode, 0)
        data = json.loads(r.stdout)
        self.assertEqual(data["template"]["id"], "raylib-game")
        self.assertIn("required_files", data["template"])
        r = run_cli("context", "--json", "--template", "nope", env=env)
        self.assertEqual(r.returncode, 2)
        err = json.loads(r.stdout)
        self.assertEqual(err["error"]["code"], "unknown_template")

    def test_context_exported_and_unexported_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            fake = tmp / "sdk"
            (fake / "include" / "playos").mkdir(parents=True)
            (fake / "include" / "playos" / "playos.h").write_text(
                "#define PLAYOS_API_VERSION 1\n"
                "#define PLAYOS_API_VERSION_MINOR 7\n"
                "int playos_test_api(void);\n"
                "#define PLAYOS_TEST_MACRO 1\n", encoding="utf-8")
            (fake / "toolchain" / "bin").mkdir(parents=True)
            (fake / "toolchain" / "bin"
             / "x86_64-buildroot-linux-musl-gcc").write_text("#!/bin/sh\n",
                                                             encoding="utf-8")
            ctx = context.build_context(
                {"PLAYOS_SDK": str(fake),
                 "PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR)})
            self.assertTrue(ctx["api"]["exported"])
            self.assertEqual(ctx["api"]["version"], 1)
            self.assertEqual(ctx["api"]["minor"], 7)
            self.assertEqual(ctx["api"]["headers"], ["playos.h"])
            self.assertIn("playos_test_api", ctx["api"]["symbols"])
            self.assertIn("PLAYOS_TEST_MACRO", ctx["api"]["symbols"])
            empty = tmp / "empty-sdk"
            empty.mkdir()
            ctx2 = context.build_context(
                {"PLAYOS_SDK": str(empty),
                 "PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR)})
            self.assertFalse(ctx2["api"]["exported"])
            self.assertEqual(ctx2["api"]["headers"], [])
            self.assertEqual(ctx2["api"]["symbols"], [])
            self.assertEqual(ctx2["api"]["version"], 1)
            self.assertIsNone(ctx2["api"]["minor"])


class ExplainCatalogueTests(unittest.TestCase):
    def test_explain_cli_found_and_unknown(self):
        r = run_cli("explain", "asset.icon", "--json")
        self.assertEqual(r.returncode, 0)
        data = json.loads(r.stdout)
        self.assertEqual(data["schema"], "playos-explain-v1")
        self.assertTrue(data["ok"])
        self.assertEqual(data["code"], "asset.icon")
        self.assertEqual(data["kind"], "asset-finding")
        self.assertIn("hint", data) if "hint" in codes.CATALOGUE["asset.icon"] else None
        r = run_cli("explain", "build_failed", "--json")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["kind"], "error")
        r = run_cli("explain", "manifest.valid", "--json")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["kind"], "check")
        r = run_cli("explain", "definitely_not_a_code", "--json")
        self.assertEqual(r.returncode, 2)
        err = json.loads(r.stdout)
        self.assertFalse(err["ok"])
        self.assertEqual(err["error"]["code"], "unknown_code")
        r = run_cli("explain", "usage")
        self.assertEqual(r.returncode, 0)
        self.assertIn("summary:", r.stdout)

    def test_catalogue_covers_all_codes_both_directions(self):
        literal = cli_error_codes_from_source()
        # CliError's default code is "error" (calls that omit code=).
        source_errors = literal | {"error"}
        cat_errors = {c["code"] for c in codes.CATALOGUE.values()
                      if c["kind"] == "error"}
        self.assertEqual(source_errors, cat_errors)
        cat_checks = {c["code"] for c in codes.CATALOGUE.values()
                      if c["kind"] == "check"}
        self.assertEqual(set(check.CHECK_IDS), cat_checks)
        cat_assets = {c["code"] for c in codes.CATALOGUE.values()
                      if c["kind"] == "asset-finding"}
        self.assertEqual(set(asset.FINDING_IDS), cat_assets)

    def test_catalogue_docs_and_entry_shape(self):
        for code, entry in codes.CATALOGUE.items():
            self.assertEqual(entry["code"], code)
            self.assertIn(entry["kind"], ("error", "check", "asset-finding"))
            self.assertTrue(entry["summary"])
            self.assertTrue(entry["doc"])
            self.assertTrue((DOCS_DIR.parent / entry["doc"]).is_file(), entry["doc"])
            self.assertIsInstance(entry["cli_commands"], list)
            self.assertTrue(entry["cli_commands"])
            out = codes.explain(code)
            self.assertEqual(out["schema"], "playos-explain-v1")
            self.assertTrue(out["ok"])


class ProjectAgentsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="s137-agents-")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_writes_deterministic_agents_md(self):
        dest = self.root / "my-game"
        env = {"PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR)}
        r = run_cli("new", "raylib-game", str(dest), "--id", "com.example.agent",
                    "--name", "Agent Game", "--json", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        agents = dest / "AGENTS.md"
        self.assertTrue(agents.is_file())
        self.assertEqual(payload["agents_md"], str(agents))
        self.assertTrue(payload["agents_md_written"])
        text = agents.read_text(encoding="utf-8")
        self.assertIn("com.example.agent", text)
        self.assertIn("raylib-game", text)
        self.assertIn("playos asset check", text)
        self.assertIn('"$PLAYOS_SDK/bin/playos" context --json', text)
        self.assertNotIn(str(self.root), text)
        # Deterministic content across fresh scaffolds
        dest2 = self.root / "my-game2"
        r2 = run_cli("new", "raylib-game", str(dest2),
                     "--id", "com.example.agent", "--name", "Agent Game",
                     "--json", env=env)
        self.assertEqual(r2.returncode, 0)
        self.assertEqual((dest2 / "AGENTS.md").read_text(encoding="utf-8"), text)

    def test_agents_md_preserve_and_force(self):
        dest = self.root / "existing"
        dest.mkdir()
        (dest / "AGENTS.md").write_text("custom local notes\n", encoding="utf-8")
        payload = {"manifest_id": "com.example.x", "name": "X", "version": "1.0.0",
                   "template": "raylib-game", "build_system": "cmake",
                   "profiles": ["device", "desktop"], "variants": ["es3"]}
        res = project_agents.write_agents_md(dest, payload=payload, force=False,
                                             sdk_root=SDK, env={})
        self.assertFalse(res["written"])
        self.assertEqual((dest / "AGENTS.md").read_text(encoding="utf-8"),
                         "custom local notes\n")
        res = project_agents.write_agents_md(dest, payload=payload, force=True,
                                             sdk_root=SDK, env={})
        self.assertTrue(res["written"])
        self.assertIn("com.example.x", (dest / "AGENTS.md").read_text(encoding="utf-8"))
        # Second forced write with identical generated content is a no-op
        res = project_agents.write_agents_md(dest, payload=payload, force=True,
                                             sdk_root=SDK, env={})
        self.assertFalse(res["written"])

    def test_new_force_preserves_then_overwrites_agents(self):
        dest = self.root / "force-game"
        env = {"PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR)}
        r = run_cli("new", "raylib-game", str(dest), "--json", env=env)
        self.assertEqual(r.returncode, 0)
        # A custom AGENTS.md in an existing project is overwritten only with --force
        (dest / "AGENTS.md").write_text("custom\n", encoding="utf-8")
        r = run_cli("new", "raylib-game", str(dest), "--force", "--json", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertTrue(payload["agents_md_written"])
        self.assertIn('"$PLAYOS_SDK/bin/playos" context --json',
                      (dest / "AGENTS.md").read_text(encoding="utf-8"))

    def test_other_templates_agents_md(self):
        env = {"PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR)}
        for template, expect_system in (("sdl3-game", "meson"),
                                        ("rust-game", "cargo"),
                                        ("zig-game", "zig")):
            dest = self.root / f"proj-{template}"
            r = run_cli("new", template, str(dest), "--json", env=env)
            self.assertEqual(r.returncode, 0, f"{template}: {r.stderr}")
            text = (dest / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn(f"({expect_system})", text)
            if expect_system == "cargo":
                self.assertNotIn("--profile session", text)
            if expect_system == "zig":
                self.assertNotIn("--profile session", text)
            if expect_system == "meson":
                self.assertIn("--profile session", text)


if __name__ == "__main__":
    unittest.main()
