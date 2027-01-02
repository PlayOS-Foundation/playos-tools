#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for Sprint 138: game recipes, procedural generators and recipes staging."""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SDK = Path(__file__).resolve().parents[1]
PLAYOS = SDK / "bin" / "playos"
TEMPLATES_DIR = SDK.parent / "templates"
SPEC_SCHEMA = SDK.parent.parent / "playos-spec" / "schemas" / "game-recipe-v1.json"
sys.path.insert(0, str(SDK / "py"))

from playos_cli import asset, assetgen, check, codes, context, mcp, recipe, run, session, templates  # noqa: E402
from playos_cli.errors import CliError  # noqa: E402

GOLDEN = {
    "palette": "1afa9028f385baa9a7b080698ec83c9b0c185a73a884c44d8123b0daaaec5f38",
    "icon": "758b20bda497c926c35d1422c4cef06ad115f327e2269fa9b2342c41a04b4dd6",
    "sprite": "713bafa39b3bc1fb6ca9e37d447155c6bf9f24984bc14624378b1656cc76de53",
    "sfx": "843074adcf8eb0b3df60207c85fa7600fda7353e8409713175360d662c5c42c6",
    "music": "4cfa40c74b3b42940cdc5b0ce093ee65b3f744f89d87eb8d7b5cb87b0d3c62e1",
    "level": "8f5f56fdecf3be0c5906dc285a4cdd35a4261d771fa7aef422918d107f1e99d2",
}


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


def base_recipe():
    return json.loads((TEMPLATES_DIR / "raylib-recipe" / "recipes" / "arcade-dodge.json")
                      .read_text(encoding="utf-8"))


def make_recipe_project(tmp, *, recipe_obj=None, with_recipe=True):
    proj = Path(tmp) / "game"
    shutil.copytree(TEMPLATES_DIR / "raylib-recipe" / "assets", proj / "assets")
    (proj / "manifest.json").write_text(json.dumps({
        "id": "com.example.recipe-test", "name": "Recipe Test", "version": "1.0.0",
        "executable": "bin/game", "api_version": 1, "architecture": "x86_64",
        "graphics": "gles3", "controllers": True, "network": False,
        "description": "fixture", "icon": "assets/icon.png",
    }, indent=2) + "\n", encoding="utf-8")
    (proj / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.18)\n")
    if with_recipe:
        (proj / "data").mkdir()
        obj = recipe_obj if recipe_obj is not None else base_recipe()
        (proj / "data" / "recipe.json").write_text(
            json.dumps(obj, indent=2) + "\n", encoding="utf-8")
    return proj


class RecipeSchemaTests(unittest.TestCase):
    def test_schema_pin_and_spec_equality(self):
        self.assertEqual(recipe.bundled_schema_sha256(), recipe.SCHEMA_SHA256)
        self.assertTrue(recipe.load_schema()["properties"]["schema"])
        if SPEC_SCHEMA.is_file():
            self.assertEqual(recipe.bundled_schema_bytes(), SPEC_SCHEMA.read_bytes())

    def test_valid_recipe_and_all_packs(self):
        self.assertEqual(recipe.validate_recipe(base_recipe()), [])
        for name in ("arcade-dodge", "star-shooter", "brick-breaker"):
            obj = json.loads((TEMPLATES_DIR / "raylib-recipe" / "recipes"
                              / f"{name}.json").read_text(encoding="utf-8"))
            self.assertEqual(recipe.validate_recipe(obj, root=TEMPLATES_DIR / "raylib-recipe"),
                             [], name)

    def test_validator_rejects_invalid_recipes(self):
        base = base_recipe()

        def errs(mutate, root=None):
            obj = copy.deepcopy(base)
            mutate(obj)
            return recipe.validate_recipe(obj, root=root)

        self.assertTrue(recipe.validate_recipe([]))
        self.assertTrue(errs(lambda o: o.update(unknown=1)))
        self.assertTrue(errs(lambda o: o.update(schema="game-recipe-v2")))
        self.assertTrue(errs(lambda o: o["palette"].update(bg="red")))
        self.assertTrue(errs(lambda o: o["player"].update(speed=10)))
        self.assertTrue(errs(lambda o: o["player"].update(lives=10)))
        self.assertTrue(errs(lambda o: o["player"].update(movement="up")))
        self.assertTrue(errs(lambda o: o["entities"].clear()))
        self.assertTrue(errs(lambda o: o["entities"][0].update(behavior="bounce")))
        self.assertTrue(errs(lambda o: o["entities"].append(
            dict(o["entities"][0]))))
        self.assertTrue(errs(lambda o: o["levels"][0]["spawns"][0].update(
            entity="missing")))
        self.assertTrue(errs(lambda o: o["levels"][0]["spawns"][0].update(
            cols=8, rows=4)))
        self.assertTrue(errs(lambda o: o["levels"][0]["spawns"].append(
            {"entity": "hazard", "pattern": "grid", "count": 9,
             "cols": 2, "rows": 2})))
        self.assertTrue(errs(lambda o: o["rules"].pop("duration_s")))
        self.assertTrue(errs(lambda o: o["rules"].update(target_score=5)))
        self.assertTrue(errs(lambda o: o["rules"].update(
            objective="score", duration_s=30)))
        self.assertTrue(errs(lambda o: o["audio"].update(shoot="assets/missing.ogg")))
        self.assertTrue(errs(lambda o: o["player"].update(sprite="../escape.png")))
        self.assertTrue(errs(lambda o: o["player"].update(sprite="assets/player.PNG")))
        self.assertTrue(errs(lambda o: o["audio"].update(hit="assets/sfx.WAV")))
        with tempfile.TemporaryDirectory() as tmp:
            proj = make_recipe_project(tmp)
            obj = copy.deepcopy(base)
            obj["player"]["sprite"] = "assets/missing.png"
            self.assertTrue(recipe.validate_recipe(obj, root=proj))
            obj = copy.deepcopy(base)
            obj["audio"]["shoot"] = "assets/missing.wav"
            self.assertTrue(recipe.validate_recipe(obj, root=proj))
            obj = copy.deepcopy(base)
            obj["player"]["sprite"] = "assets/escape.png"
            (Path(tmp) / "escape.png").write_bytes(b"x")
            (proj / "assets" / "escape.png").symlink_to(Path(tmp) / "escape.png")
            self.assertTrue(any(e["code"] == "symlink_path"
                                for e in recipe.validate_recipe(obj, root=proj)))

    def test_read_recipe_bounds_and_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "r.json"
            p.write_text('{"a": 1, "a": 2}', encoding="utf-8")
            obj, errs = recipe.read_recipe(p)
            self.assertIsNone(obj)
            self.assertEqual(errs[0]["code"], "invalid_json")
            p.write_text("{" + " " * (recipe.MAX_RECIPE_BYTES + 1) + "}", encoding="utf-8")
            obj, errs = recipe.read_recipe(p)
            self.assertIsNone(obj)
            self.assertEqual(errs[0]["code"], "file_too_large")
            p.write_bytes(b"\xff\xfe")
            obj, errs = recipe.read_recipe(p)
            self.assertEqual(errs[0]["code"], "invalid_json")

    def test_check_recipe_valid_pass_fail_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = make_recipe_project(tmp)
            r = run_cli("check", str(proj), "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            by_id = {c["id"]: c for c in json.loads(r.stdout)["checks"]}
            self.assertEqual(len(by_id), 9)
            self.assertEqual(by_id["recipe.valid"]["status"], "pass")

            bad = Path(tmp) / "bad"
            shutil.copytree(proj, bad)
            obj = base_recipe()
            obj["rules"].pop("duration_s")
            (bad / "data" / "recipe.json").write_text(json.dumps(obj), encoding="utf-8")
            r2 = run_cli("check", str(bad), "--json")
            self.assertEqual(r2.returncode, 1, r2.stderr)
            by_id2 = {c["id"]: c for c in json.loads(r2.stdout)["checks"]}
            self.assertEqual(by_id2["recipe.valid"]["status"], "fail")
            self.assertTrue(by_id2["recipe.valid"]["evidence"]["errors"])

            plain = Path(tmp) / "plain"
            plain.mkdir()
            (plain / "manifest.json").write_text(json.dumps({
                "id": "plain", "name": "Plain", "version": "1.0.0",
                "executable": "bin/game", "api_version": 1, "architecture": "x86_64",
                "graphics": "gles3", "controllers": True, "network": False,
                "description": "plain", "icon": "icon.png"}), encoding="utf-8")
            (plain / "icon.png").write_bytes(
                (TEMPLATES_DIR / "raylib-recipe" / "assets" / "icon.png").read_bytes())
            (plain / "bin").mkdir()
            (plain / "bin" / "game").write_text("#!/bin/sh\nexit 0\n")
            (plain / "bin" / "game").chmod(0o755)
            r3 = run_cli("check", str(plain), "--json")
            self.assertEqual(r3.returncode, 0, r3.stderr)
            by_id3 = {c["id"]: c for c in json.loads(r3.stdout)["checks"]}
            self.assertEqual(by_id3["recipe.valid"]["status"], "skip")


class GeneratorTests(unittest.TestCase):
    def test_generate_all_kinds_golden_and_repeatable(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            for kind, digest in GOLDEN.items():
                args = ["asset", "generate", kind, "--seed", "7",
                        "--out", str(out / kind), "--json"]
                r1 = run_cli(*args)
                self.assertEqual(r1.returncode, 0, r1.stderr)
                p1 = json.loads(r1.stdout)
                self.assertEqual(p1["schema"], "playos-asset-generate-v1")
                self.assertEqual(p1["command"], "asset generate")
                self.assertEqual(p1["kind"], kind)
                self.assertEqual(p1["seed"], 7)
                self.assertEqual(p1["sha256"], digest, kind)
                self.assertTrue(p1["bytes"] > 0)
                data1 = (out / kind).read_bytes()
                r2 = run_cli(*args)
                self.assertEqual(r2.returncode, 0, r2.stderr)
                self.assertEqual((out / kind).read_bytes(), data1)
            palette = json.loads((out / "palette").read_text(encoding="utf-8"))
            self.assertEqual(palette["schema"], "playos-palette-v1")
            self.assertEqual(set(palette["colors"]), {"bg", "fg", "accent", "danger"})

            # Generated PNG/WAV pass playos asset check.
            proj = make_recipe_project(tmp, with_recipe=False)
            shutil.copy2(out / "icon", proj / "assets" / "icon.png")
            shutil.copy2(out / "sprite", proj / "assets" / "player.png")
            shutil.copy2(out / "sfx", proj / "assets" / "sfx.wav")
            rep = asset.run_asset_check(proj)
            self.assertTrue(rep["ok"], rep["findings"])
            self.assertEqual(rep["summary"]["errors"], 0)
            # Generated level validates inside a recipe project.
            (proj / "data").mkdir()
            shutil.copy2(out / "level", proj / "data" / "recipe.json")
            rec_obj, rec_errs = recipe.load_project_recipe(proj)
            self.assertEqual(rec_errs, [])

    def test_generate_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = run_cli("asset", "generate", "nope", "--seed", "1",
                        "--out", str(Path(tmp) / "x"), "--json")
            self.assertEqual(r.returncode, 2)
            self.assertEqual(json.loads(r.stdout)["error"]["code"], "unknown_asset_kind")
            r = run_cli("asset", "generate", "icon", "--seed", "-1",
                        "--out", str(Path(tmp) / "x"), "--json")
            self.assertEqual(r.returncode, 2)
            self.assertEqual(json.loads(r.stdout)["error"]["code"], "usage")
            d = Path(tmp) / "dir"
            d.mkdir()
            r = run_cli("asset", "generate", "icon", "--seed", "1",
                        "--out", str(d), "--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(json.loads(r.stdout)["error"]["code"], "asset_write_failed")

    def test_explain_and_context_entries(self):
        self.assertEqual(codes.lookup("recipe.valid")["kind"], "check")
        for code in ("unknown_recipe", "recipe_invalid", "unknown_asset_kind",
                     "asset_write_failed"):
            self.assertEqual(codes.lookup(code)["kind"], "error")
            self.assertEqual(codes.lookup(code)["doc"], "docs/recipes.md")
        self.assertEqual(len(codes.CATALOGUE), 131)
        env = {"PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR)}
        r = run_cli("context", "--json", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(len(data["templates"]), 9)
        self.assertEqual(len(data["docs"]), 16)
        self.assertIn("docs/recipes.md", [d["path"] for d in data["docs"]])
        self.assertEqual(len(data["limits"]), 10)
        by_id = {t["id"]: t for t in data["templates"]}
        self.assertEqual([x["id"] for x in by_id["raylib-recipe"]["recipes"]],
                         ["arcade-dodge", "brick-breaker", "star-shooter"])
        self.assertEqual(by_id["raylib-game"]["recipes"], [])
        r = run_cli("context", "--template", "raylib-recipe", "--json", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        tpl = json.loads(r.stdout)["template"]
        self.assertIn("data/recipe.json", tpl["required_files"])
        self.assertEqual(len(tpl["recipes"]), 3)


class NewRecipeTests(unittest.TestCase):
    def test_new_recipe_default_and_selected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR)}
            d1 = Path(tmp) / "default"
            r = run_cli("new", "raylib-recipe", str(d1), "--json", env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            p1 = json.loads(r.stdout)
            self.assertEqual(p1["recipe"], "arcade-dodge")
            self.assertTrue(Path(p1["recipe_path"]).is_file())
            self.assertFalse((d1 / "recipes").exists())
            self.assertEqual(json.loads((d1 / "data" / "recipe.json")
                                        .read_text(encoding="utf-8"))["id"],
                             "arcade-dodge")
            agents = (d1 / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("recipe: `arcade-dodge`", agents)
            self.assertIn("docs/recipes.md", agents)
            chk = run_cli("check", str(d1), "--json")
            self.assertEqual(chk.returncode, 0, chk.stderr)
            by_id = {c["id"]: c for c in json.loads(chk.stdout)["checks"]}
            self.assertEqual(by_id["recipe.valid"]["status"], "pass")

            d2 = Path(tmp) / "star"
            r2 = run_cli("new", "raylib-recipe", str(d2), "--recipe", "star-shooter",
                         "--json", env=env)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            p2 = json.loads(r2.stdout)
            self.assertEqual(p2["recipe"], "star-shooter")
            self.assertEqual(json.loads((d2 / "data" / "recipe.json")
                                        .read_text(encoding="utf-8"))["id"],
                             "star-shooter")
            self.assertTrue((d2 / "playos.lock.json").is_file())

            d3 = Path(tmp) / "plain"
            r3 = run_cli("new", "raylib-game", str(d3), "--json", env=env)
            self.assertEqual(r3.returncode, 0, r3.stderr)
            self.assertIsNone(json.loads(r3.stdout)["recipe"])

    def test_new_recipe_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR)}
            r = run_cli("new", "raylib-recipe", str(Path(tmp) / "x"),
                        "--recipe", "nope", "--json", env=env)
            self.assertEqual(r.returncode, 2)
            err = json.loads(r.stdout)["error"]
            self.assertEqual(err["code"], "unknown_recipe")
            self.assertIn("arcade-dodge", err["hint"])
            r2 = run_cli("new", "raylib-game", str(Path(tmp) / "y"),
                         "--recipe", "arcade-dodge", "--json", env=env)
            self.assertEqual(r2.returncode, 2)
            self.assertEqual(json.loads(r2.stdout)["error"]["code"], "unknown_recipe")

    def test_recipe_invalid_on_broken_pack(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "tpl"
            (src / "recipes").mkdir(parents=True)
            (src / "data").mkdir()
            (src / "assets").mkdir()
            (src / "src").mkdir()
            (src / "assets" / "icon.png").write_bytes(
                (TEMPLATES_DIR / "raylib-recipe" / "assets" / "icon.png").read_bytes())
            (src / "assets" / "player.png").write_bytes(
                (TEMPLATES_DIR / "raylib-recipe" / "assets" / "player.png").read_bytes())
            (src / "src" / "main.c").write_text("int main(void){return 0;}\n")
            (src / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.18)\n")
            (src / "README.md").write_text("fixture\n")
            (src / "manifest.json").write_text(json.dumps({
                "id": "com.example.broken", "name": "Broken", "version": "1.0.0",
                "executable": "bin/game", "api_version": 1, "architecture": "x86_64",
                "graphics": "gles3", "controllers": True, "network": False,
                "description": "broken pack", "icon": "assets/icon.png"}) + "\n")
            bad = base_recipe()
            bad["id"] = "bad-pack"
            bad["rules"].pop("duration_s")
            (src / "recipes" / "arcade-dodge.json").write_text(json.dumps(bad))
            (src / "data" / "recipe.json").write_text(json.dumps(bad))
            meta = {"id": "raylib-recipe", "title": "Fixture", "description": "x",
                    "template_dir": str(src), "build_system": "cmake",
                    "variants": ["es3"], "default_variant": "es3",
                    "profiles": ["device"], "recipes": [{
                        "id": "arcade-dodge", "title": "Bad", "genre": "dodge"}]}
            with mock.patch.object(templates, "get_template", return_value=meta):
                with self.assertRaises(CliError) as ctx:
                    templates.new_project("raylib-recipe", Path(tmp) / "out",
                                          templates_dir=Path(tmp) / "unused",
                                          recipe=None)
            self.assertEqual(ctx.exception.code, "recipe_invalid")


class StagingAndMcpTests(unittest.TestCase):
    def test_stage_payload_and_session_copy_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = make_recipe_project(tmp)
            (proj / "assets" / "player.png").write_bytes(
                (TEMPLATES_DIR / "raylib-recipe" / "assets" / "player.png").read_bytes())
            artifact = Path(tmp) / "artifact"
            artifact.write_bytes(b"#!/bin/sh\nexit 0\n")
            artifact.chmod(0o755)
            payload = run.stage_payload(proj, Path(tmp) / "build", artifact)
            self.assertTrue((payload / "data" / "recipe.json").is_file())
            self.assertTrue((payload / "assets" / "icon.png").is_file())
            # symlink entries are skipped by the safe copy
            outside = Path(tmp) / "outside.txt"
            outside.write_text("x", encoding="utf-8")
            (proj / "data" / "link.json").symlink_to(outside)
            payload2 = run.stage_payload(proj, Path(tmp) / "build2", artifact)
            self.assertFalse((payload2 / "data" / "link.json").exists())
            self.assertTrue((payload2 / "data" / "recipe.json").is_file())
            # session staging copies data/ too
            data_dir = Path(tmp) / "session-data"
            game_id, dest = session._stage_game(proj, artifact, data_dir, env={})
            self.assertEqual(game_id, "com.example.recipe-test")
            self.assertTrue((dest / "data" / "recipe.json").is_file())

    def test_mcp_asset_generate_and_new_recipe(self):
        tool_names = [t["name"] for t in mcp.TOOLS]
        self.assertEqual(len(tool_names), 18)
        self.assertIn("sdk_asset_generate", tool_names)
        new_tool = next(t for t in mcp.TOOLS if t["name"] == "sdk_project_new")
        self.assertIn("recipe", new_tool["inputSchema"]["properties"])
        tool = next(t for t in mcp.TOOLS if t["name"] == "sdk_asset_generate")
        self.assertEqual(tool["inputSchema"]["required"], ["kind", "seed", "out"])
        self.assertFalse(tool["inputSchema"]["additionalProperties"])
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PLAYOS_TEMPLATES_DIR": str(TEMPLATES_DIR)}
            out = Path(tmp) / "palette.json"
            p = mcp.call_tool("sdk_asset_generate",
                              {"kind": "palette", "seed": 7, "out": str(out)},
                              env=env)
            self.assertEqual(p["schema"], "playos-asset-generate-v1")
            self.assertEqual(p["sha256"], GOLDEN["palette"])
            proj = Path(tmp) / "mcp-recipe"
            n = mcp.call_tool("sdk_project_new",
                              {"template": "raylib-recipe", "dir": str(proj),
                               "recipe": "brick-breaker"}, env=env)
            self.assertEqual(n["recipe"], "brick-breaker")
            self.assertIn("brick-breaker",
                          (proj / "AGENTS.md").read_text(encoding="utf-8"))
            tl = mcp.call_tool("sdk_templates_list", {}, env=env)
            by_id = {t["id"]: t for t in tl["templates"]}
            self.assertEqual(len(by_id), 9)
            self.assertEqual(len(by_id["raylib-recipe"]["recipes"]), 3)


if __name__ == "__main__":
    unittest.main()
