import json
import os
import socket
import sys
import tempfile
import threading
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import playos_dev


class FarmTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_xdg = os.environ.get("XDG_CONFIG_HOME")
        self._old_cwd = os.getcwd()
        os.environ["XDG_CONFIG_HOME"] = self._tmp.name
        os.chdir(self._tmp.name)

    def tearDown(self):
        os.chdir(self._old_cwd)
        if self._old_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = self._old_xdg
        self._tmp.cleanup()


class RegistryTest(FarmTestBase):
    def test_beacon_merge_preserves_labels_and_overrides(self):
        first = playos_dev.upsert_target({
            "id": "0123456789abcdef", "host": "192.0.2.10", "port": 7788,
            "model": "ROG Ally RC71L",
            "build": {"version": "devA"},
            "caps": {"input": True, "drm": True, "network": True},
        })
        self.assertEqual(first["labels"], ["ally"])
        playos_dev.update_target(first["id"], labels=["hdmi"],
                                 ssh_port=2222, caps_override={"input": False})
        second = playos_dev.upsert_target({
            "id": first["id"], "host": "192.0.2.11",
            "model": "ROG Ally RC71L", "build": {"version": "devB"},
            "caps": {"input": True, "drm": True, "network": True},
        })
        self.assertEqual(second["host"], "192.0.2.11")
        self.assertEqual(second["ssh_port"], 2222)
        self.assertIn("hdmi", second["labels"])
        self.assertFalse(second["caps"]["input"])  # user override wins
        self.assertEqual(second["build"]["version"], "devB")
        self.assertEqual(len(playos_dev.load_targets()), 1)

    def test_explicit_alias_folds_into_beacon_id(self):
        playos_dev.add_explicit("192.0.2.20", labels=["lab"])
        playos_dev.upsert_target({
            "id": "fedcba9876543210", "host": "192.0.2.20",
            "model": "ROG Ally RC71L", "caps": {"input": True},
        })
        targets = playos_dev.load_targets()
        self.assertEqual(len(targets), 1)
        self.assertEqual(playos_dev.target_key(targets[0]), "fedcba9876543210")
        self.assertIn("lab", targets[0]["labels"])

    def test_reinstall_adopts_new_beacon_id(self):
        playos_dev.upsert_target({"id": "0123456789abcdef", "host": "192.0.2.30"})
        t = playos_dev.upsert_target({"id": "aaaabbbbccccdddd", "host": "192.0.2.30"})
        self.assertEqual(playos_dev.target_key(t), "aaaabbbbccccdddd")
        self.assertEqual(len(playos_dev.load_targets()), 1)

    def test_explicit_id_conflict_is_rejected(self):
        playos_dev.upsert_target({"id": "0123456789abcdef", "host": "192.0.2.31"})
        with self.assertRaises(playos_dev.DevError):
            playos_dev.upsert_target(
                {"id": "aaaabbbbccccdddd", "host": "192.0.2.31"}, source="explicit")

    def test_explicit_survives_refresh_and_removes(self):
        playos_dev.add_explicit("192.0.2.40", labels=["lab"])
        playos_dev.upsert_target({"id": "1111222233334444", "host": "192.0.2.41"})
        self.assertEqual(len(playos_dev.load_targets()), 2)
        playos_dev.remove_target("manual-192.0.2.40")
        self.assertEqual(len(playos_dev.load_targets()), 1)

    def test_capability_match_uses_labels(self):
        target = {"caps": {"input": True}, "labels": ["hdmi"]}
        self.assertTrue(playos_dev._caps_has(target, "input"))
        self.assertTrue(playos_dev._caps_has(target, "hdmi"))
        self.assertFalse(playos_dev._caps_has(target, "audio"))


class LockTest(FarmTestBase):
    def test_second_lock_is_busy_until_release(self):
        first = playos_dev.DeviceLock("0123456789abcdef", "run-a", "192.0.2.10")
        second = playos_dev.DeviceLock("0123456789abcdef", "run-b", "192.0.2.10")
        first.acquire()
        try:
            with self.assertRaises(playos_dev.DevError) as ctx:
                second.acquire()
            self.assertIn("device_busy", str(ctx.exception))
            self.assertIn("run-a", str(ctx.exception))
        finally:
            first.release()
        second.acquire()
        second.release()

    def test_wait_lock_acquires_after_release(self):
        first = playos_dev.DeviceLock("0123456789abcdef", "run-a", "h")
        second = playos_dev.DeviceLock("0123456789abcdef", "run-b", "h")
        first.acquire()

        def release_later():
            import time
            time.sleep(0.6)
            first.release()

        t = threading.Thread(target=release_later)
        t.start()
        second.acquire(wait=3)
        second.release()
        t.join()


class FakeSock:
    def __init__(self):
        self.timeout = 30

    def gettimeout(self):
        return self.timeout

    def settimeout(self, value):
        self.timeout = value


class FakeClient:
    def __init__(self, replies=None):
        self.t = types.SimpleNamespace(host="fake")
        self.sock = FakeSock()
        self.replies = replies or {}
        self.ops = []

    def request(self, op, args=None):
        self.ops.append(op)
        value = self.replies.get(op, {})
        if callable(value):
            return value()
        return value

    def download(self, path, dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(b"x")


class SuiteTest(FarmTestBase):
    def test_missing_capability_is_skipped(self):
        cli = FakeClient()
        suite = {"name": "s", "steps": [
            {"op": "bench", "requires": ["audio"], "min_fps": 0},
            {"op": "bench", "min_fps": 0},
        ]}
        ok, report = playos_dev.run_suite(cli, suite, target={
            "id": "t", "host": "h", "caps": {"input": True}, "labels": []})
        self.assertTrue(ok)
        self.assertEqual(report["steps"][0]["status"], "skipped")
        self.assertEqual(report["steps"][0]["reason"], "missing_cap:audio")
        self.assertEqual(report["steps"][1]["status"], "passed")

    def test_optional_failure_does_not_fail_target(self):
        cli = FakeClient()
        suite = {"name": "s", "steps": [
            {"op": "nope", "optional": True},
            {"op": "bench", "min_fps": 0},
        ]}
        ok, report = playos_dev.run_suite(cli, suite, target={"id": "t", "host": "h"})
        self.assertTrue(ok)
        self.assertEqual(report["steps"][0]["status"], "failed")
        self.assertTrue(report["steps"][0].get("optional"))

    def test_retries_record_attempts(self):
        calls = {"n": 0}

        def bench():
            calls["n"] += 1
            return {"fps_avg": 1.0 if calls["n"] == 1 else 9.0}

        cli = FakeClient({"bench": bench})
        suite = {"name": "s", "steps": [
            {"op": "bench", "min_fps": 5, "retries": 1}]}
        ok, report = playos_dev.run_suite(cli, suite, target={"id": "t", "host": "h"})
        self.assertTrue(ok)
        self.assertEqual(report["steps"][0]["attempts"], 2)
        self.assertEqual(report["steps"][0]["status"], "passed")

    def test_timeout_fails_and_stops(self):
        def slow():
            raise socket.timeout("timed out")

        cli = FakeClient({"bench": slow})
        suite = {"name": "s", "steps": [
            {"op": "bench", "timeout_ms": 50},
            {"op": "bench"},
        ]}
        ok, report = playos_dev.run_suite(cli, suite, target={"id": "t", "host": "h"})
        self.assertFalse(ok)
        self.assertEqual(report["steps"][0]["reason"], "timeout")
        self.assertEqual(len(report["steps"]), 1)

    def test_redaction_removes_tokens(self):
        value = {"token": "abc", "nested": [{"password": "x"},
                                           "/run/playos/devd.token"]}
        self.assertEqual(
            playos_dev.redact(value),
            {"token": "<redacted>",
             "nested": [{"password": "<redacted>"}, "<redacted>"]})

    def test_suite_name_resolution(self):
        os.makedirs("suites", exist_ok=True)
        with open("suites/demo.json", "w") as f:
            json.dump({"name": "demo", "steps": []}, f)
        suite, path = playos_dev.resolve_suite("demo")
        self.assertEqual(suite["name"], "demo")
        self.assertTrue(path.endswith("demo.json"))
        with self.assertRaises(playos_dev.DevError):
            playos_dev.resolve_suite("missing")


class AggregateTest(FarmTestBase):
    def _args(self, **kw):
        base = dict(jobs=2, fail_fast=False, wait_lock=0)
        base.update(kw)
        return types.SimpleNamespace(**base)

    def test_aggregate_report_and_exit_code(self):
        original = playos_dev._run_target

        def fake_run(target, suite, run_id, root, args):
            ok = target["id"] != "bad"
            return {"id": target["id"], "host": target["host"], "suite": suite["name"],
                    "ok": ok, "status": "passed" if ok else "failed",
                    "steps": [], "artifacts": [], "build": {}, "labels": [],
                    "caps": {}, "started": "", "finished": "", "report": None}

        playos_dev._run_target = fake_run
        try:
            suite = {"name": "smoke", "steps": []}
            targets = [{"id": "good", "host": "h1"}, {"id": "bad", "host": "h2"}]
            code, report = playos_dev.execute_tests(self._args(jobs=1), suite, targets)
        finally:
            playos_dev._run_target = original
        self.assertEqual(code, 1)
        self.assertFalse(report["ok"])
        self.assertEqual(set(report["targets"]), {"good", "bad"})
        self.assertTrue(os.path.exists(os.path.join(report["report"])))
        self.assertEqual(report["targets"]["good"]["status"], "passed")

    def test_zero_targets_is_usage_error(self):
        args = types.SimpleNamespace(
            suite="smoke", all=True, target=None, host=None, port=7788,
            ssh_user="root", ssh_port=22, report=None)
        self.assertEqual(playos_dev.cmd_test(args), 2)


if __name__ == "__main__":
    unittest.main()
