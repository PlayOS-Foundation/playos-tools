# SPDX-License-Identifier: MIT
"""Sprint 123 tests: MCP device select, workbench parity and tool catalog."""

import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEV_DIR = HERE.parent
if str(DEV_DIR) not in sys.path:
    sys.path.insert(0, str(DEV_DIR))

import playos_dev  # noqa: E402
import playos_dev_mcp  # noqa: E402


class WorkbenchBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_xdg = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = self._tmp.name
        playos_dev_mcp._SELECTED_TARGET = None

    def tearDown(self):
        playos_dev_mcp._SELECTED_TARGET = None
        if self._old_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = self._old_xdg
        self._tmp.cleanup()


class ToolCatalogTest(WorkbenchBase):
    OLD_TOOLS = {
        "dev_doctor", "dev_status", "dev_deploy", "dev_hotswap",
        "dev_screenshot", "dev_logs", "dev_restart", "dev_rollback",
        "dev_bench", "dev_update", "dev_reboot", "dev_display", "dev_wifi",
        "dev_time", "dev_config", "dev_games", "dev_slots", "dev_discover",
        "dev_targets", "dev_deploy_all", "dev_input", "dev_test",
        "dev_crashes", "dev_perf", "dev_stream", "dev_profile",
        "dev_monitor", "dev_compare",
    }

    def test_tool_list_preserves_old_tools_and_adds_select(self):
        listed = {t["name"]: t for t in playos_dev_mcp._tool_list()}
        self.assertTrue(self.OLD_TOOLS.issubset(listed))
        self.assertEqual(len(listed), len(self.OLD_TOOLS) + 1)
        self.assertIn("dev_select", listed)
        props = listed["dev_select"]["inputSchema"]["properties"]
        self.assertEqual(props["target"]["type"], "string")
        self.assertIn("lines", listed["dev_crashes"]["inputSchema"]["properties"])
        self.assertEqual(
            listed["dev_crashes"]["inputSchema"]["properties"]["lines"]["type"],
            "integer")

    def test_mcp_stdio_lists_select_tool(self):
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ]
        r = subprocess.run(
            [sys.executable, str(DEV_DIR / "playos_dev.py"), "mcp"],
            input="\n".join(json.dumps(x) for x in reqs) + "\n",
            capture_output=True, text=True, env=env, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        objs = [json.loads(line) for line in r.stdout.splitlines() if line.strip()]
        tools = {t["name"] for t in objs[1]["result"]["tools"]}
        self.assertIn("dev_select", tools)
        self.assertTrue(self.OLD_TOOLS.issubset(tools))


class SelectTest(WorkbenchBase):
    def test_select_registered_last_and_literal(self):
        playos_dev.save_targets([
            {"id": "dev-a", "host": "192.0.2.10", "port": 7788,
             "ssh_port": 22, "ssh_user": "root", "last_seen": 10},
            {"id": "dev-b", "host": "192.0.2.11", "port": 7790,
             "ssh_port": 2222, "ssh_user": "admin", "last_seen": 20},
        ])
        r = playos_dev_mcp._call(types.SimpleNamespace(), "dev_select",
                                 {"target": "dev-a"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["command"], "select")
        self.assertEqual(r["target"]["host"], "192.0.2.10")
        self.assertEqual(playos_dev_mcp._SELECTED_TARGET["id"], "dev-a")
        r2 = playos_dev_mcp._call(types.SimpleNamespace(), "dev_select",
                                  {"target": "last"})
        self.assertEqual(r2["target"]["id"], "dev-b")
        params = playos_dev_mcp._connection_params(types.SimpleNamespace())
        self.assertEqual(params["host"], "192.0.2.11")
        self.assertEqual(params["port"], 7790)
        self.assertEqual(params["ssh_port"], 2222)
        self.assertEqual(params["ssh_user"], "admin")
        r3 = playos_dev_mcp._call(types.SimpleNamespace(), "dev_select",
                                  {"target": "192.0.2.99"})
        self.assertEqual(r3["target"]["host"], "192.0.2.99")
        with self.assertRaises(playos_dev.DevError):
            playos_dev_mcp._call(types.SimpleNamespace(), "dev_select",
                                 {"target": "bad host"})

    def test_select_without_targets_errors(self):
        with self.assertRaises(playos_dev.DevError):
            playos_dev_mcp._call(types.SimpleNamespace(), "dev_select", {})


class FakeClient:
    def __init__(self):
        self.calls = []
        self.file = types.SimpleNamespace(close=lambda: None)
        self.sock = None

    def request(self, op, args=None):
        self.calls.append((op, dict(args or {})))
        if op == "profile":
            return {"report_id": "p-1", "path": "reports/p-1.json",
                    "csv_path": "reports/p-1.csv",
                    "duration_ms": args.get("duration_ms"), "summary": {}}
        if op == "bench":
            return {"duration_ms": args.get("duration_ms"), "fps_avg": 7.4}
        if op == "crashes":
            return {"dmesg": ["line"], "coredumps": [], "context": {}}
        return {}

    def download(self, path, out):
        Path(out).write_text('{"report": 1}\n', encoding="utf-8")


class ParityCallTest(WorkbenchBase):
    def _call(self, name, arguments):
        fake = FakeClient()
        orig = playos_dev_mcp._connect
        playos_dev_mcp._connect = lambda args: (
            types.SimpleNamespace(close=lambda: None), fake)
        try:
            result = playos_dev_mcp._call(types.SimpleNamespace(), name, arguments)
        finally:
            playos_dev_mcp._connect = orig
        return result, fake

    def test_profile_bench_crash_additive_shape(self):
        r, fake = self._call("dev_profile", {"seconds": 2, "label": "x",
                                             "target": "shell"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["command"], "profile")
        self.assertIn("report", r)
        op, args = fake.calls[0]
        self.assertEqual(op, "profile")
        self.assertEqual(args["duration_ms"], 2000)
        self.assertEqual(args["targets"], ["shell"])
        self.assertEqual(args["label"], "x")

        rb, fake = self._call("dev_bench", {"duration_ms": 500,
                                            "target": "shell"})
        self.assertTrue(rb["ok"])
        self.assertEqual(rb["command"], "bench")
        self.assertEqual(fake.calls[0][1], {"duration_ms": 500,
                                            "target": "shell"})

        rc, fake = self._call("dev_crashes", {"lines": 50})
        self.assertTrue(rc["ok"])
        self.assertEqual(rc["command"], "crash")
        self.assertEqual(fake.calls[0][1], {"lines": 50})


if __name__ == "__main__":
    unittest.main()
