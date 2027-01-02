#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host tests for Sprint 137: `playos mcp` stdio server and tool dispatch."""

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
sys.path.insert(0, str(SDK / "py"))

from playos_cli import mcp  # noqa: E402

EXPECTED_TOOLS = {
    "sdk_context", "sdk_explain", "sdk_templates_list", "sdk_project_new",
    "sdk_validate", "sdk_check", "sdk_asset_check", "sdk_asset_generate", "sdk_build",
    "sdk_run_desktop", "sdk_session_run", "sdk_session_screenshot",
    "sdk_logs_local", "sdk_test", "sdk_doctor", "sdk_lock_update",
    "sdk_pkg_package", "sdk_pkg_verify",
}


def run_mcp(lines, env=None, timeout=90):
    e = os.environ.copy()
    for key in ("PLAYOS_SDK", "PLAYOS_TEMPLATES_DIR", "WAYLAND_DISPLAY",
                "DISPLAY", "PLAYOS_RUNTIME_DIR", "PLAYOS_DATA_DIR"):
        e.pop(key, None)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    e["PLAYOS_TEMPLATES_DIR"] = str(TEMPLATES_DIR)
    if env:
        e.update(env)
    proc = subprocess.Popen([str(PLAYOS), "mcp"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=e)
    text = "".join(line + "\n" for line in lines)
    out, err = proc.communicate(text, timeout=timeout)
    responses = []
    for line in out.splitlines():
        if line.strip():
            responses.append(json.loads(line))
    return proc.returncode, responses, err


def req(mid, method, params=None):
    obj = {"jsonrpc": "2.0", "id": mid, "method": method}
    if params is not None:
        obj["params"] = params
    return json.dumps(obj)


def call(mid, name, arguments):
    return req(mid, "tools/call", {"name": name, "arguments": arguments})


def png_bytes(w=64, h=64):
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)

    def chunk(t, d):
        return (struct.pack(">I", len(d)) + t + d
                + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(b"\x00" * 4))
            + chunk(b"IEND", b""))


def result_payload(resp):
    content = resp["result"]["content"][0]["text"]
    return json.loads(content)


class McpProtocolTests(unittest.TestCase):
    def test_initialize_tools_list_and_errors(self):
        rc, responses, err = run_mcp([
            req(1, "initialize", {"protocolVersion": "2024-11-05",
                                  "capabilities": {},
                                  "clientInfo": {"name": "t", "version": "1"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            req(2, "tools/list"),
            req(3, "bogus/method"),
            "this is not json",
        ])
        self.assertEqual(rc, 0, err)
        by_id = {r.get("id"): r for r in responses if "id" in r}
        init = by_id[1]["result"]
        self.assertEqual(init["protocolVersion"], "2024-11-05")
        self.assertEqual(init["capabilities"], {"tools": {}})
        self.assertEqual(init["serverInfo"]["name"], "playos-sdk")
        self.assertIn("version", init["serverInfo"])
        tools = by_id[2]["result"]["tools"]
        names = {t["name"] for t in tools}
        self.assertEqual(names, EXPECTED_TOOLS)
        for tool in tools:
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertFalse(tool["inputSchema"]["additionalProperties"])
            self.assertIn("properties", tool["inputSchema"])
            self.assertIn("required", tool["inputSchema"])
        self.assertEqual(by_id[3]["error"]["code"], -32601)
        parse_errors = [r for r in responses if r.get("id") is None
                        and "error" in r]
        self.assertTrue(parse_errors)
        self.assertEqual(parse_errors[0]["error"]["code"], -32700)
        # stdout is JSON-RPC only (no stray output lines)
        self.assertEqual(len(responses), 4)


class McpToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="s137-mcp-")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_quick_tools_via_stdio(self):
        proj = self.root / "game"
        rc, responses, err = run_mcp([
            req(1, "initialize", {}),
            call(2, "sdk_context", {}),
            call(3, "sdk_context", {"format": "markdown"}),
            call(4, "sdk_explain", {"code": "asset.icon"}),
            call(5, "sdk_explain", {"code": "nope-nope"}),
            call(6, "sdk_templates_list", {}),
            call(7, "sdk_project_new", {"template": "raylib-game",
                                        "dir": str(proj),
                                        "id": "com.example.mcp"}),
            call(8, "sdk_validate", {"dir": str(proj)}),
            call(9, "sdk_check", {"dir": str(proj)}),
            call(10, "sdk_asset_check", {"dir": str(proj)}),
            call(11, "sdk_lock_update", {"dir": str(proj)}),
            call(12, "sdk_logs_local", {"session_root": str(self.root / "none")}),
            call(13, "sdk_doctor", {}),
        ], env={"PLAYOS_SESSION_ROOT": str(self.root / "session")},
            timeout=120)
        self.assertEqual(rc, 0, err)
        by_id = {r["id"]: r for r in responses}
        self.assertFalse(by_id[2]["result"]["isError"])
        ctx = result_payload(by_id[2])
        self.assertEqual(ctx["schema"], "playos-sdk-context-v1")
        md = result_payload(by_id[3])
        self.assertEqual(md["format"], "markdown")
        self.assertIn("# PlayOS SDK context", md["markdown"])
        ex = result_payload(by_id[4])
        self.assertEqual(ex["schema"], "playos-explain-v1")
        self.assertEqual(ex["code"], "asset.icon")
        self.assertTrue(by_id[5]["result"]["isError"])
        self.assertEqual(result_payload(by_id[5])["error"]["code"], "unknown_code")
        tl = result_payload(by_id[6])
        self.assertTrue(tl["ok"])
        self.assertEqual(len(tl["templates"]), 9)
        new = result_payload(by_id[7])
        self.assertTrue(new["ok"])
        self.assertTrue(Path(new["agents_md"]).is_file())
        self.assertTrue(new["agents_md_written"])
        val = result_payload(by_id[8])
        self.assertIn("ok", val)
        chk = result_payload(by_id[9])
        self.assertEqual(chk["schema"], "playos-test-report-v1")
        self.assertTrue(chk["checks"])
        ast = result_payload(by_id[10])
        self.assertEqual(ast["schema"], "playos-asset-check-v1")
        self.assertTrue(ast["ok"])
        lk = result_payload(by_id[11])
        self.assertTrue(lk["ok"])
        logs = result_payload(by_id[12])
        self.assertTrue(logs["ok"])
        self.assertEqual(set(logs["logs"]), {"session", "compositor", "shell"})
        doc = result_payload(by_id[13])
        self.assertIn("ok", doc)
        self.assertIn("checks", doc)

    def test_argument_validation_and_unknown_tool(self):
        rc, responses, err = run_mcp([
            call(1, "sdk_explain", {}),
            call(2, "sdk_explain", {"code": "usage", "extra": "x"}),
            call(3, "sdk_context", {"format": "yaml"}),
            call(4, "sdk_not_a_tool", {}),
            call(5, "sdk_session_run", {"timeout_s": -1}),
        ])
        self.assertEqual(rc, 0, err)
        by_id = {r["id"]: r for r in responses}
        for mid, code in ((1, "usage"), (2, "usage"), (3, "usage"),
                          (4, "unknown_tool"), (5, "usage")):
            self.assertTrue(by_id[mid]["result"]["isError"], mid)
            self.assertEqual(result_payload(by_id[mid])["error"]["code"], code, mid)

    def test_pkg_package_and_verify(self):
        proj = self.root / "pkgproj"
        (proj / "assets").mkdir(parents=True)
        (proj / "bin").mkdir()
        (proj / "assets" / "icon.png").write_bytes(png_bytes())
        (proj / "bin" / "game").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (proj / "bin" / "game").chmod(0o755)
        (proj / "manifest.json").write_text(json.dumps({
            "id": "com.example.pkgproj", "name": "Pkg", "version": "1.0.0",
            "executable": "bin/game", "api_version": 1, "architecture": "x86_64",
            "graphics": "none", "icon": "assets/icon.png",
        }), encoding="utf-8")
        dev_key = (SDK.parent.parent / "playos-refdistro" / "keys" / "dev"
                   / "manifest-key.sec")
        if not dev_key.is_file():
            self.skipTest("dev manifest signing key not present")
        gpk = self.root / "pkgproj.gpk"
        rc, responses, err = run_mcp([
            call(1, "sdk_pkg_package", {"dir": str(proj), "out": str(gpk)}),
            call(2, "sdk_pkg_verify", {"file": str(gpk)}),
        ], env={"PLAYOS_DEV_KEY": str(dev_key)}, timeout=90)
        self.assertEqual(rc, 0, err)
        by_id = {r["id"]: r for r in responses}
        self.assertFalse(by_id[1]["result"]["isError"])
        pkg = result_payload(by_id[1])
        self.assertTrue(pkg["ok"])
        self.assertTrue(gpk.is_file())
        self.assertFalse(by_id[2]["result"]["isError"])
        ver = result_payload(by_id[2])
        self.assertTrue(ver["ok"])

    def test_long_running_tools_bounded_and_errors(self):
        # Long-running tools spawn the CLI child; without a session/desktop they
        # fail fast or hit the bounded timeout with structured error data.
        proj = self.root / "longproj"
        rc, responses, err = run_mcp([
            req(1, "initialize", {}),
            call(2, "sdk_project_new", {"template": "raylib-game",
                                        "dir": str(proj)}),
            call(3, "sdk_test", {"dir": str(proj), "timeout_s": 0.05}),
            call(4, "sdk_build", {"dir": str(proj), "profile": "device",
                                  "timeout_s": 0.05}),
            call(5, "sdk_run_desktop", {"dir": str(proj), "timeout_s": 0.05}),
            call(6, "sdk_session_run", {"timeout_s": 0.5}),
            call(7, "sdk_session_screenshot", {"timeout_s": 0.5}),
        ], env={"PLAYOS_SESSION_ROOT": str(self.root / "sess")}, timeout=120)
        self.assertEqual(rc, 0, err)
        by_id = {r["id"]: r for r in responses}
        for mid in (3, 4, 5):
            self.assertTrue(by_id[mid]["result"]["isError"], mid)
            self.assertEqual(result_payload(by_id[mid])["error"]["code"],
                             "timeout", mid)
        for mid in (6, 7):
            self.assertTrue(by_id[mid]["result"]["isError"], mid)
            code = result_payload(by_id[mid])["error"]["code"]
            # No parent Wayland display in the test env (or runtime missing)
            self.assertIn(code, ("no_wayland_display", "session_runtime_missing",
                                 "timeout", "session_start_failed"), mid)

    def test_run_cli_timeout_kills_child(self):
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        with self.assertRaises(mcp.McpToolError) as ctx:
            mcp._run_cli(["sdk", "info"], env, 0.0001)
        self.assertEqual(ctx.exception.code, "timeout")


if __name__ == "__main__":
    unittest.main()
