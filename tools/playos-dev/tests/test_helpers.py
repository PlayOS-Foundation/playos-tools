# SPDX-License-Identifier: MIT
import base64
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import playos_dev


class HelpersTest(unittest.TestCase):
    def test_sdk_perf_header_host_compile(self):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))))
        src = os.path.join(root, "sdk", "perf", "test_playos_perf.c")
        with tempfile.TemporaryDirectory() as d:
            exe = os.path.join(d, "test_playos_perf")
            cc = os.environ.get("CC", "cc")
            subprocess.run(
                [cc, "-std=c99", "-Wall", "-Wextra", "-Werror",
                 "-DPLAYOS_PERF_WINDOW_MS=0", "-o", exe, src],
                check=True, capture_output=True, text=True)
            r = subprocess.run([exe], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)

    def test_monitor_line_scene(self):
        perf = {
            "fps_avg": 30.0, "frame_ms_p95": 20.0,
            "gpu": {"busy_percent": 10, "temp_c": 42},
            "power": {"performance_profile": "balanced"},
            "services": [{"name": "shell", "cpu_percent": 5.0}],
        }
        line = playos_dev.format_monitor_line(perf)
        self.assertNotIn("scene=", line)
        self.assertIn("shell fps=30.0 p95=20.0 cpu=5.0", line)
        perf["scene"] = "home"
        line = playos_dev.format_monitor_line(perf)
        self.assertIn("shell fps=30.0 scene=home p95=20.0 cpu=5.0", line)

    def test_shell_scenes_suite_schema(self):
        import json
        path = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "suites", "shell-scenes.json")
        with open(path) as f:
            suite = json.load(f)
        self.assertEqual(suite["name"], "shell-scenes")
        profiles = [st for st in suite["steps"] if st.get("op") == "profile"]
        expected = ["users", "home", "library", "settings"]
        self.assertEqual([p["expect_scene"] for p in profiles], expected)
        self.assertTrue(all(p["seconds"] >= 7 for p in profiles))
        self.assertEqual(suite["steps"][0]["op"], "attach")
        self.assertEqual(suite["steps"][-2]["op"], "destroy")
        self.assertEqual(suite["steps"][-1]["op"], "restart_shell")

    def test_bench_full_suite_and_baseline_schema(self):
        import json
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(base, "suites", "bench-full.json")) as f:
            suite = json.load(f)
        self.assertEqual(suite["name"], "bench-full")
        profiles = [st for st in suite["steps"] if st.get("op") == "profile"]
        self.assertEqual(
            [p["label"] for p in profiles],
            ["shell-idle", "shell-interaction", "bunnymark", "bullet-hell",
             "cel-shading", "gl-wsi-demo", "vulkan-wsi-demo"])
        self.assertTrue(all(p.get("seconds", 0) >= 10 for p in profiles))

        launches = {st["id"] for st in suite["steps"]
                    if st.get("op") == "launch"}
        self.assertEqual(launches, {
            "com.playos.sample-bunnymark",
            "com.playos.sample-bullet-hell",
            "com.playos.sample-cel-shading",
            "com.playos.sample-gl-wsi",
            "com.playos.sample-vulkan-wsi",
        })
        input_steps = [st for st in suite["steps"]
                       if st.get("op") in ("attach", "seq")
                       or st.get("label") == "shell-interaction"]
        self.assertTrue(input_steps)
        self.assertTrue(all("input" in (st.get("requires") or [])
                            for st in input_steps))
        self.assertEqual(suite["steps"][-1]["op"], "expect_game")
        self.assertTrue(any(st.get("op") == "destroy"
                            for st in suite["steps"]))

        with open(os.path.join(base, "baselines", "ally-1080p.json")) as f:
            baseline = json.load(f)
        self.assertEqual(baseline["schema"], "playos-bench-baseline-v1")
        self.assertEqual(baseline["target_class"], "ally-1080p")
        self.assertTrue({"shell-idle", "bunnymark"}.issubset(
            set(baseline["workloads"])))
        self.assertTrue(set(baseline["workloads"]).issuperset(
            {p["label"] for p in profiles}))

    def test_sha256_file(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"abc")
            path = f.name
        try:
            self.assertEqual(
                playos_dev._sha256_file(path),
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        finally:
            os.unlink(path)

    def test_make_ustar(self):
        with tempfile.TemporaryDirectory() as src:
            os.makedirs(os.path.join(src, "media_bar", "icons"))
            with open(os.path.join(src, "media_bar", "icons", "wifi.png"), "wb") as f:
                f.write(b"x")
            with tempfile.NamedTemporaryFile(suffix=".tar", delete=False) as t:
                tar_path = t.name
            try:
                playos_dev._make_ustar(src, tar_path)
                with tarfile.open(tar_path, "r:") as tf:
                    names = tf.getnames()
                self.assertIn("media_bar/icons/wifi.png", names)
            finally:
                os.unlink(tar_path)

    def test_default_refdistro(self):
        self.assertTrue(playos_dev.default_refdistro().endswith("playos-refdistro"))

    def test_build_update_bundle(self):
        script = os.path.join(playos_dev.default_refdistro(), "scripts",
                              "create-update-bundle.sh")
        if not os.path.isfile(script):
            self.skipTest("playos-refdistro sibling checkout not present")
        with tempfile.TemporaryDirectory() as d:
            squash = os.path.join(d, "rootfs.squashfs")
            with open(squash, "wb") as f:
                f.write(b"x" * 4096)
            out = os.path.join(d, "b.playosb")
            built, version = playos_dev.build_update_bundle(
                squash, "test-ver", out=out)
            self.assertEqual(built, out)
            self.assertEqual(version, "test-ver")
            with open(out, "rb") as f:
                self.assertEqual(f.read(4), b"PBS1")
            self.assertIn(b'"version":"test-ver"', open(out, "rb").read(512))

    def test_pngutil_roundtrip_crop_diff(self):
        import pngutil
        w, h = 4, 3
        px = bytes([(i * 7) & 0xFF for i in range(w * h * 4)])
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.png")
            pngutil.write_png(path, w, h, px)
            w2, h2, px2 = pngutil.read_png(path)
            self.assertEqual((w, h, px), (w2, h2, px2))
            cw, ch, cp = pngutil.crop(px2, w2, h2, (1, 1, 2, 2))
            self.assertEqual((cw, ch), (2, 2))
            changed, diffpx = pngutil.diff(px2, px2, 0)
            self.assertEqual(changed, 0)
            self.assertEqual(len(diffpx), len(px2))

    def test_targets_cache(self):
        with tempfile.TemporaryDirectory() as d:
            old = os.environ.get("XDG_CONFIG_HOME")
            os.environ["XDG_CONFIG_HOME"] = d
            try:
                playos_dev.save_targets([
                    {"host": "192.0.2.10", "port": 7788, "last_seen": 10},
                    {"host": "192.0.2.11", "port": 7788, "last_seen": 20},
                ])
                self.assertEqual(playos_dev.resolve_host("last"), "192.0.2.11")
                self.assertEqual(playos_dev.resolve_host("192.0.2.12"),
                                 "192.0.2.12")
            finally:
                if old is None:
                    os.environ.pop("XDG_CONFIG_HOME", None)
                else:
                    os.environ["XDG_CONFIG_HOME"] = old

    def test_suite_runner(self):
        import types, json as _json
        class Fake:
            def __init__(self):
                self.t = types.SimpleNamespace(host="fake")
                self.ops = []
            def request(self, op, args=None):
                self.ops.append(op)
                if op == "display":
                    return {"mode": "mirror"}
                if op == "screenshot":
                    return {"path": "screenshots/x.png"}
                if op == "logs":
                    return {"lines": ["line"]}
                if op == "bench":
                    return {"fps_avg": 9.0}
                return {}
            def download(self, path, dest):
                open(dest, "wb").write(b"x")
        with tempfile.TemporaryDirectory() as d:
            old = os.getcwd()
            os.chdir(d)
            try:
                suite = {"name": "t", "steps": [
                    {"op": "expect_display", "mode": "mirror"},
                    {"op": "screenshot", "name": "home"},
                    {"op": "expect_log", "grep": "", "lines": 1},
                    {"op": "bench", "min_fps": 5}]}
                ok, report = playos_dev.run_suite(Fake(), suite)
                self.assertTrue(ok)
                self.assertEqual(report["suite"], "t")
                self.assertTrue(os.path.exists(report["report"]))
            finally:
                os.chdir(old)

    def test_raw_frame(self):
        import struct
        frame = playos_dev._raw_frame(b"abc", 7)
        self.assertEqual(struct.unpack("<IQ", frame[:12]), (3, 7))
        self.assertEqual(frame[12:], b"abc")

    def test_free_port(self):
        port = playos_dev._free_port()
        self.assertGreater(port, 0)


if __name__ == "__main__":
    unittest.main()
