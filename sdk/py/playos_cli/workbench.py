# SPDX-License-Identifier: MIT
"""Developer workbench: watch loop and structured device queries (Sprint 123).

All device access goes through the stdlib devd client in device.py and the
S94 deploy helpers; this module adds no wire-protocol operations.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import build, deploy, device
from .errors import CliError

POLL_S = 0.05
IGNORE_DIRS = {".git", "dist", "out", "__pycache__"}
IGNORE_SUFFIXES = (".pyc", ".gpk")


def _wrap_result(result, command):
    out = dict(result) if isinstance(result, dict) else {"result": result}
    out["ok"] = True
    out["command"] = command
    return out


def _connect(device_kwargs, env):
    return device.connect(env=env, **device_kwargs)


def device_profile(*, seconds=10.0, targets=None, label=None, out_json=None,
                   out_csv=None, sdk_root=None, env=None, device_kwargs):
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        raise CliError("--seconds must be a number", code="usage",
                       exit_code=2)
    seconds = max(1.0, min(seconds, 300.0))
    clean_targets = []
    for target in targets or []:
        if target in ("shell", "game", "overlay"):
            clean_targets.append(target)
        elif (isinstance(target, str) and target.startswith("game:")
              and len(target) > 5):
            clean_targets.append("game")
        else:
            raise CliError(
                f"invalid profile target: {target}",
                code="usage", exit_code=2,
                hint="targets: shell, game, overlay, game:<id>",
            )
    req = {"duration_ms": int(seconds * 1000)}
    if clean_targets:
        req["targets"] = clean_targets
    if label:
        req["label"] = str(label)

    tr = cli = None
    try:
        tr, cli = _connect(device_kwargs, env)
        cli.require("profile")
        result = cli.request("profile", req,
                             timeout=max(30.0, seconds + 20.0))
        out = _wrap_result(result, "profile")
        if out_json and result.get("path"):
            parent = os.path.dirname(os.path.abspath(out_json))
            os.makedirs(parent, exist_ok=True)
            cli.download(result["path"], out_json)
            out["downloaded_json"] = out_json
        if out_csv and result.get("csv_path"):
            parent = os.path.dirname(os.path.abspath(out_csv))
            os.makedirs(parent, exist_ok=True)
            cli.download(result["csv_path"], out_csv)
            out["downloaded_csv"] = out_csv
        return out
    finally:
        device.close(tr, cli)


def device_bench(*, duration_ms=2000, target=None, sdk_root=None, env=None,
                 device_kwargs):
    try:
        duration = int(duration_ms)
    except (TypeError, ValueError):
        raise CliError("--duration-ms must be an integer", code="usage",
                       exit_code=2)
    if duration <= 0:
        raise CliError("--duration-ms must be positive", code="usage",
                       exit_code=2)
    duration = max(100, min(duration, 300000))
    req = {"duration_ms": duration}
    if target:
        req["target"] = str(target)
    tr = cli = None
    try:
        tr, cli = _connect(device_kwargs, env)
        cli.require("bench")
        result = cli.request("bench", req,
                             timeout=max(30.0, duration / 1000.0 + 20.0))
        return _wrap_result(result, "bench")
    finally:
        device.close(tr, cli)


def device_crashes(*, lines=200, sdk_root=None, env=None, device_kwargs):
    try:
        count = int(lines)
    except (TypeError, ValueError):
        raise CliError("--lines must be an integer", code="usage",
                       exit_code=2)
    count = max(10, min(count, 500))
    tr = cli = None
    try:
        tr, cli = _connect(device_kwargs, env)
        cli.require("crashes")
        result = cli.request("crashes", {"lines": count})
        return _wrap_result(result, "crash")
    finally:
        device.close(tr, cli)


def _ignored_dir(name):
    return (name in IGNORE_DIRS or name.startswith("build")
            or name.startswith("cmake-build") or name.startswith(".playos-"))


def _ignored_file(name):
    return name.endswith(IGNORE_SUFFIXES)


def snapshot_project(project):
    """Return {relative path: (mtime_ns, size)} for watched project files."""
    project = Path(project)
    out = {}
    for root, dirs, files in os.walk(project):
        dirs[:] = sorted(d for d in dirs if not _ignored_dir(d))
        for name in sorted(files):
            if _ignored_file(name):
                continue
            full = Path(root) / name
            try:
                st = full.stat()
            except OSError:
                continue
            rel = full.relative_to(project).as_posix()
            out[rel] = (st.st_mtime_ns, st.st_size)
    return out


def _stop_child(child):
    if child is None:
        return None
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.kill()
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
    return None


def _launch_desktop(project, artifact, sdk_root, env, json_mode):
    if not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY"):
        raise CliError(
            "no display available for the desktop profile",
            code="no_display", exit_code=1,
            hint="run inside a graphical session, or use --profile device/emulator",
        )
    child_env = dict(env)
    child_env["PLAYOS_SDK"] = str(sdk_root)
    try:
        proc = subprocess.Popen(
            [str(artifact)], cwd=str(project), env=child_env,
            stdout=(sys.stderr if json_mode else None),
        )
    except OSError as exc:
        raise CliError(f"failed to run desktop binary: {exc}",
                       code="run_failed", exit_code=1)
    return proc


def _launch_session(project, artifact, sdk_root, env, json_mode):
    from . import session as session_mod
    session_mod.resolve_parent_display(env)
    child_env = dict(env)
    child_env["PLAYOS_SDK"] = str(sdk_root)
    cli_bin = Path(sdk_root) / "bin" / "playos"
    sink = sys.stderr if json_mode else subprocess.DEVNULL
    try:
        proc = subprocess.Popen(
            [sys.executable, str(cli_bin), "session", str(project),
             "--no-build", "--launch"],
            cwd=str(project), env=child_env, stdout=sink, stderr=sink,
        )
    except OSError as exc:
        raise CliError(f"failed to launch the session: {exc}",
                       code="run_failed", exit_code=1)
    return proc


def _device_deploy_launch(project, res, *, replace_running, sdk_root, env,
                          device_kwargs):
    workroot = tempfile.mkdtemp(prefix="playos-dev-")
    tr = cli = None
    try:
        prep = deploy.prepare_project(
            project, build_first=False, build_dir=res["build_dir"],
            sdk_root=sdk_root, env=env, workdir=workroot)
        tr, cli = device.connect(env=env, **device_kwargs)
        deployed = deploy.deploy_with_client(
            cli, prep, replace_running=bool(replace_running))
        launch = cli.request("games_launch", {"id": prep["game_id"]})
        return deployed, {
            "profile": "device",
            "id": prep["game_id"],
            "launched": bool(launch.get("launched")),
            "pid": launch.get("pid"),
        }
    finally:
        device.close(tr, cli)
        shutil.rmtree(workroot, ignore_errors=True)


def _build_summary(res):
    return {key: res.get(key) for key in (
        "ok", "profile", "build_system", "variant", "build_dir", "artifact",
        "abi", "warnings")}


def _run_cycle(iteration_no, project, profile, *, variant, build_dir,
               replace_running, sdk_root, env, json_mode, device_kwargs,
               child_holder):
    if profile in ("desktop", "session"):
        child_holder[0] = _stop_child(child_holder[0])
    res = build.run_build(project, profile, variant=variant,
                          build_dir=build_dir, sdk_root=sdk_root, env=env)
    out = {"iteration": iteration_no, "ok": True,
           "build": _build_summary(res)}
    if profile == "desktop":
        proc = _launch_desktop(project, res["artifact"], sdk_root, env,
                               json_mode)
        child_holder[0] = proc
        out["run"] = {
            "profile": "desktop",
            "artifact": res["artifact"],
            "pid": proc.pid,
        }
    elif profile == "session":
        proc = _launch_session(project, res["artifact"], sdk_root, env,
                               json_mode)
        child_holder[0] = proc
        out["run"] = {
            "profile": "session",
            "artifact": res["artifact"],
            "pid": proc.pid,
        }
    else:
        deployed, launch = _device_deploy_launch(
            project, res, replace_running=replace_running, sdk_root=sdk_root,
            env=env, device_kwargs=device_kwargs)
        out["deploy"] = deployed
        out["run"] = launch
    return out


def run_dev(project, *, profile="desktop", variant=None, build_dir=None,
            debounce_ms=300, once=False, max_builds=0, replace_running=False,
            sdk_root=None, env=None, device_kwargs=None, json_mode=False):
    """Watch-rebuild-relaunch loop for desktop, a hosted session or a dev device."""
    env = dict(os.environ if env is None else env)
    if profile not in ("desktop", "session", "device"):
        raise CliError(f"unknown dev profile: {profile}", code="usage",
                       exit_code=2, hint="profiles: desktop, session, device")
    try:
        debounce_s = max(0.0, float(debounce_ms) / 1000.0)
        limit = int(max_builds or 0)
    except (TypeError, ValueError):
        raise CliError("--debounce-ms/--max-builds must be numbers",
                       code="usage", exit_code=2)
    if limit < 0:
        raise CliError("--max-builds must be >= 0", code="usage",
                       exit_code=2)
    project_p = Path(project).expanduser().resolve()
    if not project_p.is_dir():
        raise CliError(f"project directory not found: {project_p}",
                       code="project_missing", exit_code=1)
    if sdk_root is None:
        from .sdk_info import resolve_sdk_root
        sdk_root = resolve_sdk_root(env)[0]
    device_kwargs = dict(device_kwargs or {})

    iterations = []
    stopped = ""
    child_holder = [None]

    def progress(message):
        if not json_mode:
            print(message, file=sys.stderr, flush=True)

    def cycle(number, initial=False):
        try:
            iteration = _run_cycle(
                number, project_p, profile, variant=variant,
                build_dir=build_dir, replace_running=replace_running,
                sdk_root=sdk_root, env=env, json_mode=json_mode,
                device_kwargs=device_kwargs, child_holder=child_holder)
        except CliError as exc:
            if initial:
                raise
            iteration = {"iteration": number, "ok": False,
                         "error": exc.to_dict()}
        iterations.append(iteration)
        if iteration.get("ok"):
            progress(f"dev[{number}] {profile}: ok "
                     f"{iteration['build']['artifact']}")
        else:
            err = iteration.get("error", {})
            progress(f"dev[{number}] {profile}: failed "
                     f"({err.get('code', 'error')}: {err.get('message', '')})")
        return iteration

    try:
        progress(f"dev: watching {project_p} ({profile}, debounce {int(debounce_s*1000)} ms)")
        initial_snapshot = snapshot_project(project_p)
        cycle(1, initial=True)
        if once:
            stopped = "once"
        elif limit and len(iterations) >= limit:
            stopped = "max_builds"
        else:
            snapshot = snapshot_project(project_p)
            deadline = (time.monotonic() + debounce_s
                        if snapshot != initial_snapshot else None)
            while True:
                time.sleep(min(POLL_S, max(0.01, debounce_s / 4.0))
                           if debounce_s else POLL_S)
                now = time.monotonic()
                current = snapshot_project(project_p)
                if current != snapshot:
                    changed = sorted(
                        (set(current) ^ set(snapshot))
                        | {k for k in current if k in snapshot
                           and current[k] != snapshot[k]})
                    snapshot = current
                    deadline = now + debounce_s
                    progress(f"dev: change detected ({', '.join(changed[:5])}"
                             f"{'…' if len(changed) > 5 else ''})")
                if deadline is not None and now >= deadline:
                    deadline = None
                    before = snapshot
                    cycle(len(iterations) + 1)
                    if limit and len(iterations) >= limit:
                        stopped = "max_builds"
                        break
                    after = snapshot_project(project_p)
                    snapshot = after
                    if after != before:
                        deadline = time.monotonic() + debounce_s
    except KeyboardInterrupt:
        stopped = "sigint"
    finally:
        child_holder[0] = _stop_child(child_holder[0])

    ok = bool(iterations) and all(item.get("ok") for item in iterations)
    return {
        "ok": ok,
        "command": "dev",
        "profile": profile,
        "project": str(project_p),
        "builds": len(iterations),
        "iterations": iterations,
        "stopped": stopped,
    }
