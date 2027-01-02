# SPDX-License-Identifier: MIT
"""Generated-game acceptance tier (Sprint 139).

Runs a deterministic, bounded acceptance pipeline for a project and returns
the ``playos-acceptance-v1`` object nested in ``playos-test-report-v1``.
Standard library only; no project mutation; no network; bounded child runs.
"""

import base64
import hashlib
import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

from . import asset, check, manifest
from .sdk_info import resolve_sdk_root

SCHEMA = "playos-acceptance-v1"
DEFAULT_TIMEOUT = 60.0
BUILD_MIN_TIMEOUT = 300.0
STEP_IDS = (
    "validate",
    "check",
    "asset_check",
    "build:session",
    "session_smoke",
    "screenshot",
    "package_verify",
    "host_profile",
)
REQUIRED_STEPS = frozenset(STEP_IDS) - {"host_profile"}
MAX_EVIDENCE_FINDINGS = 20
MAX_LOG_LINES = 40
MAX_LOG_BYTES = 4096
WESTON_MIN_TIMEOUT = 10.0
MIN_SCREENSHOT_BYTES = 1024


class StepError(Exception):
    def __init__(self, code, message, *, hint=None, evidence=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.evidence = evidence or {}

    def to_dict(self):
        out = {"code": self.code, "message": self.message}
        if self.hint:
            out["hint"] = self.hint
        if self.evidence:
            out["evidence"] = self.evidence
        return out


def _step(step_id, status, message, *, evidence=None, parked_reason=None):
    item = {
        "id": step_id,
        "status": status,
        "required": step_id in REQUIRED_STEPS,
        "message": message,
    }
    if evidence is not None:
        item["evidence"] = evidence
    if parked_reason is not None:
        item["parked_reason"] = parked_reason
    return item


def _tail(text, max_lines=MAX_LOG_LINES, max_bytes=MAX_LOG_BYTES):
    if not text:
        return ""
    lines = text.splitlines()[-max_lines:]
    out = "\n".join(lines)
    if len(out.encode("utf-8")) > max_bytes:
        out = out.encode("utf-8")[-max_bytes:].decode("utf-8", errors="replace")
    return out


def _read_log(path):
    try:
        data = Path(path).read_bytes()
    except OSError:
        return ""
    if len(data) > 256 * 1024:
        data = data[-256 * 1024:]
    return data.decode("utf-8", errors="replace")


def _read_tail(path):
    return _tail(_read_log(path))


def _cli_bin(sdk_root, cli_bin=None):
    if cli_bin:
        return Path(cli_bin)
    return Path(sdk_root) / "bin" / "playos"


def _run_cli(sdk_root, args, env, timeout, *, cli_bin=None, label=None):
    """Run `playos <args> --json` in a child process group; bounded/killed."""
    cli = _cli_bin(sdk_root, cli_bin)
    cmd = ([str(cli)] if os.access(str(cli), os.X_OK) and cli_bin is None
           else [sys.executable, str(cli)]) + list(args) + ["--json"]
    run_env = dict(env)
    run_env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=run_env, start_new_session=True,
        )
    except OSError as exc:
        raise StepError("child_failed", f"failed to start playos: {exc}")
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        raise StepError(
            "timeout",
            f"{label or 'playos ' + ' '.join(args[:2])} timed out after {timeout:g}s",
            hint="increase --acceptance-timeout or fix the hanging step",
            evidence={"timeout": True, "seconds": timeout},
        )
    payload = None
    for line in reversed([ln for ln in out.splitlines() if ln.strip()]):
        try:
            payload = json.loads(line)
            break
        except ValueError:
            continue
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        err_obj = payload["error"]
        evidence = {}
        for key in ("timeout", "seconds", "log_tail", "log"):
            if key in err_obj:
                evidence[key] = err_obj[key]
        for key in ("timeout", "seconds"):
            if key in payload:
                evidence[key] = payload[key]
        if "errors" in payload:
            evidence["errors"] = payload["errors"][:MAX_EVIDENCE_FINDINGS]
        if payload.get("log_tail"):
            evidence["log_tail"] = payload["log_tail"][-MAX_LOG_LINES:]
        if err_obj.get("message"):
            evidence["error"] = {
                "code": err_obj.get("code", "error"),
                "message": err_obj.get("message", ""),
            }
            if err_obj.get("hint"):
                evidence["error"]["hint"] = err_obj["hint"]
        stderr_tail = _tail(err)
        if stderr_tail:
            evidence["stderr_tail"] = stderr_tail
        raise StepError(
            err_obj.get("code", "error"),
            err_obj.get("message", "command failed"),
            hint=err_obj.get("hint"),
            evidence=evidence or None,
        )
    if payload is None or proc.returncode != 0:
        stderr_tail = _tail(err or out)
        raise StepError(
            "child_failed",
            f"playos exited {proc.returncode} without a JSON result",
            hint=stderr_tail or None,
            evidence={"exit_code": proc.returncode,
                      "stderr_tail": stderr_tail} if stderr_tail else
                     {"exit_code": proc.returncode},
        )
    return payload


class HeadlessDisplay:
    """Use the parent Wayland display or spawn a private headless Weston."""

    def __init__(self, env, timeout=WESTON_MIN_TIMEOUT):
        self.env = dict(env)
        self.timeout = max(1.0, float(timeout))
        self.mode = "parked"
        self.parked_reason = None
        self.child_env = None
        self.runtime_dir = None
        self.proc = None
        self._log_fh = None
        self.log_path = None

    def start(self):
        if self.env.get("WAYLAND_DISPLAY"):
            self.mode = "parent"
            self.child_env = dict(self.env)
            return self
        weston = shutil.which("weston", path=self.env.get("PATH",
                                                         os.environ.get("PATH", "")))
        if not weston:
            self.mode = "parked"
            self.parked_reason = "no WAYLAND_DISPLAY and weston not found on PATH"
            return self
        self.runtime_dir = Path(tempfile.mkdtemp(prefix="playos-accept-wl-"))
        try:
            os.chmod(str(self.runtime_dir), 0o700)
        except OSError:
            pass
        self.log_path = self.runtime_dir / "weston.log"
        try:
            self._log_fh = open(self.log_path, "wb")
            wenv = dict(self.env)
            wenv["XDG_RUNTIME_DIR"] = str(self.runtime_dir)
            self.proc = subprocess.Popen(
                [weston, "--backend=headless-backend.so", "--socket=wayland-0",
                 "--width=1280", "--height=720", "--idle-time=0"],
                env=wenv, stdin=subprocess.DEVNULL, stdout=self._log_fh,
                stderr=self._log_fh, start_new_session=True,
            )
        except OSError as exc:
            self._cleanup(force=True)
            raise StepError("weston_start_failed",
                            f"cannot start headless weston: {exc}")
        socket_path = self.runtime_dir / "wayland-0"
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                rc = self.proc.returncode
                tail = _read_tail(self.log_path)
                self._cleanup(force=True)
                raise StepError(
                    "weston_start_failed",
                    f"headless weston exited {rc}",
                    evidence={"log_tail": tail} if tail else None)
            if socket_path.exists():
                break
            time.sleep(0.05)
        else:
            tail = _read_tail(self.log_path)
            self._cleanup(force=True)
            raise StepError(
                "weston_start_failed",
                f"headless weston socket not ready after {self.timeout:g}s",
                evidence={"log_tail": tail} if tail else None)
        self.mode = "headless"
        child = dict(self.env)
        child["XDG_RUNTIME_DIR"] = str(self.runtime_dir)
        child["WAYLAND_DISPLAY"] = "wayland-0"
        self.child_env = child
        return self

    def _cleanup(self, force=False):
        proc = self.proc
        if proc is not None:
            if force and proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
            elif proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except OSError:
                    pass
                try:
                    proc.wait(timeout=3.0)
                except Exception:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    try:
                        proc.wait(timeout=2.0)
                    except Exception:
                        pass
            self.proc = None
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except OSError:
                pass
            self._log_fh = None
        if self.runtime_dir is not None:
            shutil.rmtree(str(self.runtime_dir), ignore_errors=True)
            self.runtime_dir = None

    def stop(self):
        self._cleanup(force=False)


def validate_screenshot(path, expected_width=None, expected_height=None):
    """Validate a PNG screenshot (signature/IHDR/size floor). Returns step tuple."""
    p = Path(path)
    if not p.is_file():
        return False, "screenshot file was not created", {"path": str(p)}
    try:
        data = p.read_bytes()
    except OSError as exc:
        return False, f"cannot read screenshot: {exc}", {"path": str(p)}
    info = {"path": str(p), "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return False, "screenshot is not a valid PNG (signature/size)", info
    length = struct.unpack(">I", data[8:12])[0]
    ctype = data[12:16]
    if ctype != b"IHDR" or length != 13:
        return False, "screenshot PNG has no valid IHDR", info
    stored_crc = struct.unpack(">I", data[29:33])[0]
    calc_crc = zlib.crc32(data[12:29]) & 0xFFFFFFFF
    if stored_crc != calc_crc:
        return False, "screenshot PNG IHDR CRC mismatch", info
    w, h = struct.unpack(">II", data[16:24])
    info["width"] = w
    info["height"] = h
    if w == 0 or h == 0:
        return False, "screenshot PNG has zero dimensions", info
    if expected_width is not None and w != expected_width:
        return False, f"screenshot width {w} != expected {expected_width}", info
    if expected_height is not None and h != expected_height:
        return False, f"screenshot height {h} != expected {expected_height}", info
    if len(data) < MIN_SCREENSHOT_BYTES:
        return False, f"screenshot PNG is too small ({len(data)} < {MIN_SCREENSHOT_BYTES} bytes)", info
    return True, f"valid PNG {w}x{h} ({len(data)} bytes)", info


def _copy_project_stage(project, dest):
    """Copy a project into a temp dir without build dirs/git/gpk."""
    ignore = shutil.ignore_patterns(
        ".git", ".gitignore", "build", "build-*", "dist", "out",
        "cmake-build", "__pycache__", "*.pyc", "*.gpk", ".playos-*",
    )
    shutil.copytree(str(project), str(dest), ignore=ignore, dirs_exist_ok=True)


def _failed_checks(report):
    out = []
    for c in report.get("checks", []):
        if c.get("severity") == "error" and c.get("status") == "fail":
            out.append({"id": c.get("id"), "message": c.get("message", "")})
    return out


def _write_pub_key(b64_value, path):
    raw = base64.b64decode(b64_value)
    Path(path).write_bytes(raw)


def _step_list(steps):
    by_id = {s["id"]: s for s in steps}
    return [by_id[sid] for sid in STEP_IDS if sid in by_id]


def run_acceptance(project=".", *, sdk_root=None, env=None, static_report=None,
                   timeout=DEFAULT_TIMEOUT, screenshot=None, screenshot_dir=None,
                   require_session=False, keep=False, report_path=None,
                   cli_bin=None):
    """Run the acceptance step machine; returns the playos-acceptance-v1 dict."""
    env = dict(os.environ if env is None else env)
    root = Path(sdk_root) if sdk_root else Path(resolve_sdk_root(env)[0])
    project = Path(project).expanduser().resolve()
    timeout = max(0.5, float(timeout))
    work = Path(tempfile.mkdtemp(prefix="playos-accept-"))
    steps = []
    warnings = []
    parked = []
    artifacts = {"screenshot": None, "report": report_path, "logs": {}}
    display = None
    build_artifact = None
    try:
        report = static_report if static_report is not None else check.run_check(
            project, sdk_root=root, env=env)
        checks = {c["id"]: c for c in report.get("checks", [])}
        mcheck = checks.get("manifest.valid", {})
        if mcheck.get("status") == "pass":
            steps.append(_step("validate", "pass", "manifest is valid",
                               evidence={"id": report.get("project", {}).get("id")}))
        else:
            steps.append(_step("validate", "fail",
                               mcheck.get("message", "manifest is invalid"),
                               evidence={"errors": (mcheck.get("evidence") or {}).get("errors", [])}))
        failed = _failed_checks(report)
        if report.get("ok"):
            steps.append(_step("check", "pass", "contract checks passed",
                               evidence={"checks": [c.get("id") for c in report.get("checks", [])]}))
        else:
            steps.append(_step("check", "fail",
                               f"contract checks failed: {len(failed)} error(s)",
                               evidence={"failed": failed[:MAX_EVIDENCE_FINDINGS]}))
        asset_rep = asset.run_asset_check(project, env=env)
        if asset_rep.get("ok"):
            steps.append(_step("asset_check", "pass", "asset check passed",
                               evidence={"summary": asset_rep.get("summary", {})}))
        else:
            err_findings = [f for f in asset_rep.get("findings", [])
                            if f.get("severity") == "error"]
            steps.append(_step("asset_check", "fail",
                               f"asset check failed: {len(err_findings)} error finding(s)",
                               evidence={"summary": asset_rep.get("summary", {}),
                                         "findings": err_findings[:MAX_EVIDENCE_FINDINGS]}))

        static_ok = bool(report.get("ok")) and bool(asset_rep.get("ok"))
        if not static_ok:
            reason = "skipped: static checks failed"
            steps.append(_step("build:session", "skip", reason))
            steps.append(_step("session_smoke", "skip", reason))
            steps.append(_step("screenshot", "skip", reason))
            steps.append(_step("package_verify", "skip", reason))
        else:
            # build:session
            build_ok = False
            build_timeout = max(timeout, BUILD_MIN_TIMEOUT)
            try:
                bres = _run_cli(
                    root, ["build", str(project), "--profile", "session",
                           "--build-dir", str(work / "build-session")],
                    env, build_timeout, cli_bin=cli_bin, label="build:session")
                build_artifact = bres.get("artifact")
                build_ok = bool(bres.get("ok"))
                size = None
                if build_artifact and Path(build_artifact).is_file():
                    size = Path(build_artifact).stat().st_size
                steps.append(_step(
                    "build:session", "pass" if build_ok else "fail",
                    "session build succeeded" if build_ok else "session build failed",
                    evidence={"artifact": build_artifact, "abi": bres.get("abi"),
                              "size": size, "build_dir": bres.get("build_dir")}))
                build_ok = build_ok and bool(build_artifact)
            except StepError as exc:
                steps.append(_step("build:session", "fail", exc.message,
                                   evidence=exc.to_dict()))

            if not build_ok:
                reason = "skipped: session build failed"
                steps.append(_step("session_smoke", "skip", reason))
                steps.append(_step("screenshot", "skip", reason))
            else:
                # session_smoke + screenshot via one session run
                game_id = report.get("project", {}).get("id")
                if screenshot:
                    shot_path = Path(screenshot).expanduser()
                    if not shot_path.is_absolute():
                        shot_path = Path.cwd() / shot_path
                elif screenshot_dir:
                    sdir = Path(screenshot_dir).expanduser()
                    shot_path = (sdir / f"acceptance-{game_id or 'game'}.png")
                else:
                    shot_path = work / "screenshot.png"
                try:
                    display = HeadlessDisplay(env, timeout=WESTON_MIN_TIMEOUT).start()
                    if display.mode == "parked":
                        reason = display.parked_reason or "no headless display available"
                        steps.append(_step("session_smoke", "parked",
                                           "session smoke parked: " + reason,
                                           parked_reason=reason))
                        steps.append(_step("screenshot", "parked",
                                           "screenshot parked: " + reason,
                                           parked_reason=reason))
                        parked.append("session_smoke: " + reason)
                        parked.append("screenshot: " + reason)
                    else:
                        try:
                            shot_path.parent.mkdir(parents=True, exist_ok=True)
                        except OSError:
                            pass
                        session_root = work / "session"
                        senv = dict(display.child_env)
                        senv["PLAYOS_SESSION_ROOT"] = str(session_root)
                        try:
                            spayload = _run_cli(
                                root,
                                ["session", str(project), "--no-build",
                                 "--build-dir", str(work / "build-session"),
                                 "--launch", "--screenshot", str(shot_path),
                                 "--screenshot-timeout", f"{timeout:g}"],
                                senv, timeout + 30.0, cli_bin=cli_bin,
                                label="session_smoke")
                        except StepError as exc:
                            ev = exc.to_dict()
                            slog = _read_log(session_root / "data" / "log" / "session.log")
                            msg = exc.message
                            if "game " in slog and "exited" in slog:
                                msg = msg + " (game exited before first frame)"
                                ev["session_log_tail"] = _tail(slog)
                            steps.append(_step("session_smoke", "fail", msg,
                                               evidence=ev))
                            steps.append(_step("screenshot", "skip",
                                               "skipped: session smoke failed"))
                            spayload = None
                        if spayload is not None:
                            logdir = session_root / "data" / "log"
                            shell_full = _read_log(logdir / "shell.log")
                            sess_full = _read_log(logdir / "session.log")
                            comp_full = _read_log(logdir / "compositor.log")
                            shell_log = _tail(shell_full)
                            sess_log = _tail(sess_full)
                            comp_log = _tail(comp_full)
                            logs_map = {}
                            for name in ("session", "compositor", "shell"):
                                p = logdir / f"{name}.log"
                                if p.is_file():
                                    logs_map[name] = str(p)
                            artifacts["logs"] = logs_map
                            shell_ready = "entering main loop" in shell_full
                            game_start = ("async: game started" in shell_full
                                          or "GameSurfaceReady" in sess_full
                                          or "GAME_FOREGROUND" in comp_full)
                            exits = spayload.get("exit_codes") or {}
                            exit_ok = bool(exits) and all(
                                code in (0, None, -signal.SIGTERM, -signal.SIGINT)
                                for code in exits.values())
                            ok_sess = bool(spayload.get("ok")) and bool(
                                spayload.get("launched")) and shell_ready and game_start and exit_ok
                            session_ev = {
                                "launched": spayload.get("launched"),
                                "exit_codes": exits,
                                "shell_ready": shell_ready,
                                "game_start": game_start,
                                "display": spayload.get("display"),
                                "session_root": str(session_root),
                                "log_tail": _tail(shell_log, 20),
                            }
                            if ok_sess:
                                steps.append(_step("session_smoke", "pass",
                                                   "session launched and exited cleanly",
                                                   evidence=session_ev))
                                meta = spayload.get("screenshot") or {}
                                ew = meta.get("width")
                                eh = meta.get("height")
                                ok_png, msg_png, info_png = validate_screenshot(
                                    shot_path, expected_width=ew, expected_height=eh)
                                if ok_png and meta:
                                    for key in ("source_path", "captured_by"):
                                        if key in meta:
                                            info_png[key] = meta[key]
                                    if meta.get("sha256") and info_png.get("sha256") != meta["sha256"]:
                                        ok_png = False
                                        msg_png = "screenshot sha256 does not match session metadata"
                                if ok_png:
                                    artifacts["screenshot"] = str(shot_path) if shot_path.exists() else None
                                    steps.append(_step("screenshot", "pass", msg_png,
                                                       evidence=info_png))
                                else:
                                    steps.append(_step("screenshot", "fail", msg_png,
                                                       evidence=info_png))
                            else:
                                reasons = []
                                if not spayload.get("launched"):
                                    reasons.append("game not launched")
                                if not shell_ready:
                                    reasons.append("shell not ready")
                                if not game_start:
                                    reasons.append("game did not start/present")
                                if not exit_ok:
                                    reasons.append("session exit codes not clean")
                                steps.append(_step(
                                    "session_smoke", "fail",
                                    "session smoke failed: " + ", ".join(reasons),
                                    evidence=session_ev))
                                steps.append(_step("screenshot", "skip",
                                                   "skipped: session smoke failed"))
                except StepError as exc:
                    steps.append(_step("session_smoke", "fail", exc.message,
                                       evidence=exc.to_dict()))
                    steps.append(_step("screenshot", "skip",
                                       "skipped: session smoke failed"))
                finally:
                    if display is not None:
                        display.stop()
                        display = None

            # package_verify (independent of session display; requires build)
            if not build_ok:
                steps.append(_step("package_verify", "skip",
                                   "skipped: session build failed"))
            else:
                try:
                    staged = work / "pkg-project"
                    _copy_project_stage(project, staged)
                    man, _ = manifest.read_manifest(project / "manifest.json")
                    exe_rel = None
                    if isinstance(man, dict) and isinstance(man.get("executable"), str):
                        exe_rel = man["executable"]
                    if not exe_rel:
                        exe_rel = "bin/game"
                    exe_path = staged / exe_rel
                    if not exe_path.is_file() and build_artifact and Path(build_artifact).is_file():
                        exe_path.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(str(build_artifact), str(exe_path))
                        try:
                            os.chmod(str(exe_path), 0o755)
                        except OSError:
                            pass
                    out_gpk = work / "acceptance.gpk"
                    pkg = _run_cli(root, ["pkg", "package", str(staged), str(out_gpk)],
                                   env, timeout, cli_bin=cli_bin, label="package")
                    pub_path = work / "acceptance.pub"
                    if pkg.get("public_key_b64"):
                        _write_pub_key(pkg["public_key_b64"], pub_path)
                        ver = _run_cli(
                            root, ["pkg", "verify", str(out_gpk), "--key", str(pub_path)],
                            env, timeout, cli_bin=cli_bin, label="package_verify")
                        ok_pkg = bool(pkg.get("ok")) and bool(ver.get("ok"))
                        steps.append(_step(
                            "package_verify", "pass" if ok_pkg else "fail",
                            "temp package built and verified" if ok_pkg else "package verify failed",
                            evidence={"app_id": pkg.get("app_id"),
                                      "version": pkg.get("version"),
                                      "files": pkg.get("files"),
                                      "size": pkg.get("size"),
                                      "sha256": pkg.get("sha256"),
                                      "merkle_root": pkg.get("merkle_root"),
                                      "verify": {k: ver.get(k) for k in
                                                 ("ok", "app_id", "files", "checks")}}))
                    else:
                        steps.append(_step("package_verify", "fail",
                                           "pkg package returned no public key",
                                           evidence={"package": pkg}))
                except StepError as exc:
                    steps.append(_step("package_verify", "fail", exc.message,
                                       evidence=exc.to_dict()))
        steps.append(_step(
            "host_profile", "parked",
            "host profiling parked: playos profile/bench are device-only",
            parked_reason="host profiling is device-only (playos profile/bench)"))
        steps = _step_list(steps)
        if require_session:
            for s in steps:
                if s["id"] in ("session_smoke", "screenshot") and s["status"] == "parked":
                    s["status"] = "fail"
                    s["message"] = s["message"] + " (--require-session)"
                    parked = [p for p in parked if not p.startswith(s["id"] + ":")]
        for s in steps:
            if s["status"] == "warn":
                warnings.append(f"{s['id']}: {s['message']}")
            if s["status"] == "parked" and s["required"]:
                pass
        failed_steps = [s for s in steps if s["required"] and s["status"] == "fail"]
        completed = all(
            s["status"] in ("pass", "warn", "skip")
            for s in steps if s["required"])
        ok = not failed_steps
        if failed_steps:
            tier = "fail"
        elif not completed:
            tier = "parked"
        else:
            tier = "pass"
        # failure hints (S131 optional)
        report_hint = None
        if failed_steps:
            has_report_cmd = False
            try:
                from . import cli as cli_mod
                has_report_cmd = hasattr(cli_mod, "cmd_report")
            except Exception:
                has_report_cmd = False
            first = failed_steps[0]
            if has_report_cmd:
                report_hint = f"run `playos report {project}` for details"
            else:
                report_hint = ("use `playos explain <code>` with the failing code "
                               "and inspect the step evidence/log excerpt")
            warnings.append(f"{first['id']}: {report_hint}")
        artifacts["report"] = report_path
        return {
            "schema": SCHEMA,
            "ok": ok,
            "completed": completed,
            "steps": steps,
            "artifacts": artifacts,
            "warnings": warnings,
            "parked": parked,
        }
    finally:
        if display is not None:
            display.stop()
        if not keep:
            shutil.rmtree(str(work), ignore_errors=True)


def acceptance_tier(acc):
    if not isinstance(acc, dict):
        return "parked"
    steps = acc.get("steps") or []
    if any(s.get("required", True) and s.get("status") == "fail" for s in steps):
        return "fail"
    if not acc.get("completed"):
        return "parked"
    return "pass"
