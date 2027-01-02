# SPDX-License-Identifier: MIT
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
        cli = FakeClient({"bench": {"fps_avg": 1.0}})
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
        cli = FakeClient({"bench": {"fps_avg": 1.0}})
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



class ProfilingTest(FarmTestBase):
    def _suite_target(self):
        return {"id": "t", "host": "h", "caps": {}, "labels": []}

    def test_bench_threshold_missing_and_failure(self):
        cli = FakeClient({"bench": {"fps_avg": 30.0}})
        suite = {"name": "b", "steps": [
            {"op": "bench", "max_frame_ms_p95": 20},
        ]}
        ok, report = playos_dev.run_suite(cli, suite, target=self._suite_target())
        self.assertFalse(ok)
        self.assertEqual(report["steps"][0]["reason"],
                         "missing_metric:frame_ms_p95")
        self.assertTrue(report["benchmarks"][0]["workload"].startswith("bench:"))

        cli = FakeClient({"bench": {"fps_avg": 10.0}})
        suite = {"name": "b", "steps": [{"op": "bench", "min_fps": 20}]}
        ok, report = playos_dev.run_suite(cli, suite, target=self._suite_target())
        self.assertFalse(ok)
        self.assertEqual(report["steps"][0]["reason"], "threshold_failed:min_fps")

    def test_profile_step_downloads_and_records_benchmark(self):
        cli = FakeClient({"profile": {
            "report_id": "p-1",
            "path": "reports/p-1.json",
            "csv_path": "reports/p-1.csv",
            "duration_ms": 3000,
            "summary": {
                "shell": {"fps_avg": 30.0, "fps_1pct_low": 12.0,
                          "frame_ms_p95": 20.0, "source": "metrics",
                          "scene": "home"},
                "scenes": {"home": {"fps_avg": 30.0, "source": "metrics",
                                    "scene": "home"}},
                "max_gpu_temp_c": 70.0, "cpu_percent": 40.0,
            },
        }})
        suite = {"name": "prof", "steps": [
            {"op": "profile", "seconds": 3, "label": "shell-idle",
             "target": "shell", "min_fps": 20, "expect_scene": "home",
             "max_frame_ms_p95": 25, "max_cpu_percent": 80},
        ]}
        ok, report = playos_dev.run_suite(cli, suite,
                                          target=self._suite_target())
        self.assertTrue(ok)
        self.assertEqual(len(report["benchmarks"]), 1)
        b = report["benchmarks"][0]
        self.assertEqual(b["workload"], "shell-idle")
        self.assertTrue(b["ok"])
        self.assertEqual(b["metrics"]["fps_avg"], 30.0)
        self.assertEqual(b["metrics"]["max_gpu_temp_c"], 70.0)
        self.assertEqual(b["scenes"]["home"]["fps_avg"], 30.0)
        self.assertTrue(b["artifacts"])
        self.assertTrue(os.path.exists(os.path.join(
            os.path.dirname(report["report"]), "reports", "p-1.json")))
        self.assertTrue(os.path.exists(os.path.join(
            os.path.dirname(report["report"]), "reports", "p-1.csv")))

    def test_profile_expect_scene_missing(self):
        cli = FakeClient({"profile": {
            "report_id": "p-scene",
            "summary": {"shell": {"fps_avg": 30.0, "source": "metrics"},
                        "scenes": {"home": {"fps_avg": 30.0}},
                        "cpu_percent": 40.0},
        }})
        suite = {"name": "prof", "steps": [
            {"op": "profile", "seconds": 3, "label": "s", "target": "shell",
             "expect_scene": "library"},
        ]}
        ok, report = playos_dev.run_suite(cli, suite,
                                          target=self._suite_target())
        self.assertFalse(ok)
        self.assertEqual(report["steps"][0]["reason"],
                         "missing_scene:library")

    def test_profile_threshold_missing_metric(self):
        cli = FakeClient({"profile": {
            "report_id": "p-2", "path": "reports/p-2.json",
            "summary": {"shell": {"fps_avg": 30.0, "source": "metrics"},
                        "cpu_percent": 40.0},
        }})
        suite = {"name": "prof", "steps": [
            {"op": "profile", "seconds": 2, "label": "s", "target": "shell",
             "min_fps_1pct_low": 10},
        ]}
        ok, report = playos_dev.run_suite(cli, suite,
                                          target=self._suite_target())
        self.assertFalse(ok)
        self.assertEqual(report["steps"][0]["reason"],
                         "missing_metric:fps_1pct_low")

    def test_baseline_compare_matrix(self):
        baseline = {
            "schema": playos_dev.BENCH_BASELINE_SCHEMA,
            "workloads": {
                "shell-idle": {"fps_avg": 60.0, "fps_1pct_low": 50.0,
                               "frame_ms_p95": 17.0, "max_gpu_temp_c": 70.0},
            },
        }
        good_metrics = {"fps_avg": 58.0, "fps_1pct_low": 48.0,
                        "frame_ms_p95": 17.5, "max_gpu_temp_c": 72.0}

        def report_for(metrics):
            return {"id": "t", "ok": True, "status": "passed",
                    "benchmarks": [{"workload": "shell-idle", "ok": True,
                                    "metrics": dict(metrics)}]}

        r = playos_dev.compare_reports(report_for(good_metrics), baseline)
        self.assertTrue(r["ok"])
        entry = r["targets"]["t"]["benchmarks"][0]
        self.assertEqual(entry["baseline"]["status"], "passed")
        self.assertEqual(entry["baseline"]["metrics"]["fps_avg"]["status"], "ok")

        r = playos_dev.compare_reports(
            report_for({**good_metrics, "fps_avg": 50.0}), baseline)
        self.assertFalse(r["ok"])
        entry = r["targets"]["t"]["benchmarks"][0]
        self.assertEqual(entry["baseline"]["metrics"]["fps_avg"]["status"],
                         "regressed")

        r = playos_dev.compare_reports(
            report_for({**good_metrics, "frame_ms_p95": 20.0}), baseline)
        self.assertFalse(r["ok"])
        entry = r["targets"]["t"]["benchmarks"][0]
        self.assertEqual(entry["baseline"]["metrics"]["frame_ms_p95"]["status"],
                         "regressed")

        r = playos_dev.compare_reports(
            report_for({**good_metrics, "max_gpu_temp_c": 76.0}), baseline)
        self.assertFalse(r["ok"])
        entry = r["targets"]["t"]["benchmarks"][0]
        self.assertEqual(entry["baseline"]["metrics"]["max_gpu_temp_c"]["status"],
                         "regressed")

        missing = dict(good_metrics)
        missing.pop("fps_1pct_low")
        r = playos_dev.compare_reports(report_for(missing), baseline)
        self.assertTrue(r["ok"])
        entry = r["targets"]["t"]["benchmarks"][0]
        self.assertEqual(entry["baseline"]["metrics"]["fps_1pct_low"]["status"],
                         "skipped:missing_metric")

    def test_compare_command_off_device(self):
        baseline = {
            "schema": playos_dev.BENCH_BASELINE_SCHEMA,
            "workloads": {"w": {"fps_avg": 60.0}},
        }
        run = {"id": "t", "ok": True, "status": "passed",
               "benchmarks": [{"workload": "w", "ok": True,
                               "metrics": {"fps_avg": 59.0}}]}
        with tempfile.TemporaryDirectory() as d:
            rp = os.path.join(d, "run.json")
            bp = os.path.join(d, "base.json")
            with open(rp, "w") as f:
                json.dump(run, f)
            with open(bp, "w") as f:
                json.dump(baseline, f)
            self.assertEqual(playos_dev.main(
                ["compare", "--run", rp, "--baseline", bp]), 0)
            write_bad = json.loads(json.dumps(run))
            write_bad["benchmarks"][0]["metrics"]["fps_avg"] = 20.0
            with open(rp, "w") as f:
                json.dump(write_bad, f)
            self.assertEqual(playos_dev.main(
                ["compare", "--run", rp, "--baseline", bp]), 1)

    def test_make_baseline_and_update_baseline(self):
        report = {"benchmarks": [
            {"workload": "shell-idle", "ok": True,
             "metrics": {"fps_avg": 8.0, "frame_ms_p95": 125.0,
                         "max_gpu_temp_c": 45.0},
             "scenes": {"home": {"fps_avg": 8.0, "scene": "home"}}},
        ], "build": {"version": "dev"}}
        data = playos_dev.make_baseline_from_report(report, "ally-1080p")
        self.assertEqual(data["schema"], playos_dev.BENCH_BASELINE_SCHEMA)
        self.assertEqual(data["target_class"], "ally-1080p")
        self.assertEqual(data["workloads"]["shell-idle"]["fps_avg"], 8.0)
        self.assertEqual(data["scenes"]["shell-idle"]["home"]["fps_avg"], 8.0)

        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "baseline.json")
            original = playos_dev._run_target

            def fake_run(target, suite, run_id, root, args):
                return {"id": target["id"], "host": target["host"],
                        "suite": suite["name"], "ok": True,
                        "status": "passed", "steps": [], "artifacts": [],
                        "benchmarks": report["benchmarks"],
                        "build": {}, "labels": [], "caps": {},
                        "started": "", "finished": "", "report": None}

            playos_dev._run_target = fake_run
            try:
                args = types.SimpleNamespace(
                    jobs=1, fail_fast=False, wait_lock=0,
                    update_baseline=out, baseline_target_class="ally-1080p")
                code, agg = playos_dev.execute_tests(
                    args, {"name": "b", "steps": []},
                    [{"id": "t", "host": "h"}])
                self.assertEqual(code, 0)
                self.assertTrue(os.path.exists(out))
                with open(out) as f:
                    saved = json.load(f)
                    self.assertEqual(
                        saved["workloads"]["shell-idle"]["fps_avg"], 8.0)
                    self.assertEqual(
                        saved["scenes"]["shell-idle"]["home"]["fps_avg"], 8.0)
                with self.assertRaises(playos_dev.DevError):
                    playos_dev.execute_tests(
                        args, {"name": "b", "steps": []},
                        [{"id": "a", "host": "h1"}, {"id": "b", "host": "h2"}])
            finally:
                playos_dev._run_target = original

    def test_mcp_schemas_include_profiling_tools(self):
        import playos_dev_mcp
        tools = {t[0]: t for t in playos_dev_mcp.TOOLS}
        for name in ("dev_profile", "dev_monitor", "dev_compare"):
            self.assertIn(name, tools)
        test_props = tools["dev_test"][2]
        for key in ("baseline", "update_baseline", "tolerance_pct"):
            self.assertIn(key, test_props)
        listed = {t["name"]: t for t in playos_dev_mcp._tool_list()}
        self.assertFalse(listed["dev_test"]["inputSchema"]["additionalProperties"])
        self.assertEqual(
            listed["dev_test"]["inputSchema"]["properties"]["tolerance_pct"]["type"],
            "number")


if __name__ == "__main__":
    unittest.main()
