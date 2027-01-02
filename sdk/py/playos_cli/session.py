# SPDX-License-Identifier: MIT
"""Desktop-hosted PlayOS session launcher (Sprint 135).

`playos session` starts the host PlayOS runtime payload (playos-session,
playos-compositor with the nested Wayland backend, playos-shell and the overlay)
inside the current Wayland desktop and optionally stages + launches a session-
profile build of a project.
"""

import hashlib
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

from . import build
from .errors import CliError
from .manifest import read_manifest
from .sdk_info import resolve_sdk_root
from .run import copy_payload_tree

PLOS_MAGIC = 0x504C4F53
DEFAULT_SIZE = "1280x720"


def _env(env=None):
    return dict(os.environ if env is None else env)


def session_root(env=None):
    env = _env(env)
    root = env.get("PLAYOS_SESSION_ROOT")
    if root:
        return Path(root).expanduser()
    base = env.get("XDG_DATA_HOME")
    if base:
        return Path(base).expanduser() / "playos" / "session"
    home = env.get("HOME") or str(Path.home())
    return Path(home).expanduser() / ".local" / "share" / "playos" / "session"


def session_paths(env=None):
    """Return (root, runtime_dir, data_dir) for the session."""
    env = _env(env)
    root = session_root(env)
    runtime = Path(env["PLAYOS_RUNTIME_DIR"]).expanduser() if env.get(
        "PLAYOS_RUNTIME_DIR") else root / "run"
    data = Path(env["PLAYOS_DATA_DIR"]).expanduser() if env.get(
        "PLAYOS_DATA_DIR") else root / "data"
    return root, runtime, data


def session_bin_dir(sdk_root, env=None):
    env = _env(env)
    override = env.get("PLAYOS_SESSION_BIN")
    if override:
        return Path(override).expanduser()
    return Path(sdk_root) / "session" / "bin"


def session_runtime_bins(sdk_root, env=None):
    bindir = session_bin_dir(sdk_root, env)
    return {
        "session": bindir / "playos-session",
        "compositor": bindir / "playos-compositor",
        "shell": bindir / "playos-shell",
        "overlay": bindir / "playos-overlay",
    }


def _parse_size(size):
    raw = (size or DEFAULT_SIZE).strip().lower().replace("×", "x")
    if "x" not in raw:
        raise CliError(f"invalid session size: {size!r} (use WxH, e.g. 1280x720)",
                       code="usage", exit_code=2)
    w_s, h_s = raw.split("x", 1)
    try:
        w, h = int(w_s), int(h_s)
    except ValueError:
        raise CliError(f"invalid session size: {size!r} (use WxH, e.g. 1280x720)",
                       code="usage", exit_code=2)
    if not (320 <= w <= 7680 and 240 <= h <= 4320):
        raise CliError(f"session size out of range: {w}x{h}",
                       code="usage", exit_code=2)
    return w, h


def resolve_parent_display(env=None):
    """Return the absolute path of the parent Wayland display socket."""
    env = _env(env)
    display = env.get("WAYLAND_DISPLAY")
    if not display:
        raise CliError(
            "no parent Wayland display for the session (WAYLAND_DISPLAY is unset)",
            code="no_wayland_display", exit_code=2,
            hint="run `playos session` from a Wayland desktop session (GNOME/KDE "
                 "Wayland, Weston or WSLg), or under `weston --backend=headless-backend.so`",
        )
    if display.startswith("/"):
        return display
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return str(Path(runtime) / display)


def _stage_game(project, artifact, data_dir, env=None):
    project = Path(project)
    manifest, errors = read_manifest(project / "manifest.json")
    if errors or not isinstance(manifest, dict):
        raise CliError("manifest validation failed", code="invalid_manifest",
                       exit_code=1, extra={"errors": errors})
    game_id = manifest.get("id")
    exe = manifest.get("executable") or "bin/game"
    if not isinstance(game_id, str) or not game_id or "/" in game_id:
        raise CliError("manifest id is required for staging", code="invalid_manifest",
                       exit_code=1)
    if (not isinstance(exe, str) or exe.startswith("/")
            or ".." in exe.split("/")):
        raise CliError("manifest executable is invalid", code="invalid_manifest",
                       exit_code=1)
    dest = Path(data_dir) / "games" / game_id
    if dest.exists():
        shutil.rmtree(dest)
    (dest / exe).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(artifact), str(dest / exe))
    os.chmod(str(dest / exe), 0o755)
    shutil.copy2(str(project / "manifest.json"), str(dest / "manifest.json"))
    for name in ("assets", "resources", "data"):
        src = project / name
        if src.is_dir() and not src.is_symlink():
            copy_payload_tree(src, dest / name)
    return game_id, dest


def _wait_file(path, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if Path(path).exists():
            return True
        time.sleep(0.05)
    return False


def _wait_log_contains(path, needle, timeout=15.0, proc=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        if needle in text:
            return True
        if proc is not None and proc.poll() is not None:
            return False
        time.sleep(0.1)
    return False


def _plos_request(sock_path, message, timeout=3.0):
    """One request/response over a PLOS SOCK_SEQPACKET socket (returns dict)."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    s.settimeout(timeout)
    try:
        s.connect(str(sock_path))
        body = json.dumps(message).encode()
        s.send(struct.pack("<II", PLOS_MAGIC, len(body)) + body)
        data = s.recv(65536)
        if len(data) < 8:
            return None
        magic, length = struct.unpack("<II", data[:8])
        if magic != PLOS_MAGIC:
            return None
        return json.loads(data[8:8 + length].decode() or "{}")
    except (OSError, ValueError):
        return None
    finally:
        s.close()


def _open_log(data_dir, name):
    logdir = Path(data_dir) / "log"
    logdir.mkdir(parents=True, exist_ok=True)
    return open(str(logdir / name), "ab", buffering=0)


def _tail(path, lines=8):
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


def _read_from(path, offset=0, limit=256 * 1024):
    try:
        with open(path, "rb") as fh:
            fh.seek(offset)
            data = fh.read(limit)
    except OSError:
        return ""
    return data.decode("utf-8", errors="replace")


def _capture_screenshot(procs, data_dir, target, timeout_s, launch):
    """Capture a PNG via the shell SIGUSR1 screencopy path; return metadata."""
    shell = procs.get("shell")
    if shell is None or shell.poll() is not None:
        raise CliError("shell is not running", code="shell_not_ready",
                       exit_code=1, hint="the session shell exited before capture")
    logdir = Path(data_dir) / "log"
    shell_log = logdir / "shell.log"
    session_log = logdir / "session.log"
    comp_log = logdir / "compositor.log"
    deadline = time.monotonic() + max(0.1, float(timeout_s))
    if launch:
        while time.monotonic() < deadline:
            if shell.poll() is not None or procs["session"].poll() is not None:
                raise CliError("session exited before the game started",
                               code="screenshot_failed", exit_code=1)
            if ("async: game started" in _read_from(shell_log)
                    or "GameSurfaceReady" in _read_from(session_log)
                    or "GAME_FOREGROUND" in _read_from(comp_log)):
                break
            time.sleep(0.1)
        else:
            raise CliError("timed out waiting for GameStarted",
                           code="game_start_timeout", exit_code=1,
                           hint="increase --screenshot-timeout or check the game log")
    before = {str(p) for p in Path(data_dir).glob("profiles/*/screenshots/playos-*.png")}
    try:
        log_offset = shell_log.stat().st_size
    except OSError:
        log_offset = 0
    try:
        os.kill(shell.pid, signal.SIGUSR1)
    except OSError as exc:
        raise CliError(f"cannot signal shell for screenshot: {exc}",
                       code="screenshot_failed", exit_code=1)
    while time.monotonic() < deadline:
        if shell.poll() is not None:
            raise CliError("shell exited before the screenshot was written",
                           code="screenshot_failed", exit_code=1)
        logtext = _read_from(shell_log, log_offset)
        if "screenshot -> " in logtext and "(ok=0)" in logtext:
            raise CliError("shell reported screenshot failure (ok=0)",
                           code="screenshot_failed", exit_code=1,
                           hint="see shell.log and compositor.log")
        new = [p for p in Path(data_dir).glob("profiles/*/screenshots/playos-*.png")
               if str(p) not in before]
        if new and "screenshot -> " in logtext and "(ok=1)" in logtext:
            try:
                cand = max(new, key=lambda p: p.stat().st_mtime)
                if cand.stat().st_size > 0:
                    break
            except OSError:
                pass
        time.sleep(0.1)
    else:
        raise CliError("timed out waiting for the screenshot PNG",
                       code="screenshot_timeout", exit_code=1,
                       hint="increase --screenshot-timeout")
    dest = Path(target).expanduser()
    if not dest.is_absolute():
        dest = Path.cwd() / dest
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(cand), str(dest))
        data = dest.read_bytes()
    except OSError as exc:
        raise CliError(f"cannot copy screenshot: {exc}",
                       code="screenshot_failed", exit_code=1)
    if len(data) < 33 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise CliError("captured file is not a valid PNG",
                       code="screenshot_failed", exit_code=1)
    width, height = struct.unpack(">II", data[16:24])
    return {
        "path": str(dest),
        "source_path": str(cand),
        "width": width,
        "height": height,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "captured_by": "shell",
    }


def run_session(project=None, *, build_first=False, variant=None, build_dir=None,
                extra_args=None, sdk_root=None, env=None, timeout=None,
                size=None, no_overlay=False, overlay=None, launch=None,
                json_mode=False, screenshot=None, screenshot_timeout=10.0):
    """Start the session host and optional project; blocks until exit/timeout."""
    env = _env(env)
    sdk_root = Path(resolve_sdk_root(env)[0]) if sdk_root is None else Path(sdk_root)

    parent_display = resolve_parent_display(env)
    bins = session_runtime_bins(sdk_root, env)
    needed = ["session", "compositor", "shell"]
    if not no_overlay:
        needed.append("overlay")
    for key in needed:
        if key == "overlay" and overlay:
            continue
        if not bins[key].is_file() or not os.access(str(bins[key]), os.X_OK):
            raise CliError(
                f"session runtime binary missing: {bins[key]}",
                code="session_runtime_missing", exit_code=1,
                hint="build the host session payload: "
                     "playos-refdistro/scripts/build-host-session.sh (needs /opt/playos-deps)",
            )

    w, h = _parse_size(size)
    root, runtime_dir, data_dir = session_paths(env)
    for d in (root, runtime_dir, data_dir):
        Path(d).mkdir(parents=True, exist_ok=True)

    game_id = None
    install_dir = None
    if project:
        project = Path(project).expanduser().resolve()
        if build_first:
            res = build.run_build(project, "session", variant=variant,
                                  build_dir=build_dir, extra_args=extra_args,
                                  sdk_root=sdk_root, env=env)
            artifact = Path(res["artifact"])
        else:
            _, artifact = build.resolve_artifact(project, "session", build_dir)
        game_id, install_dir = _stage_game(project, artifact, data_dir, env)

    base = dict(env)
    base["PLAYOS_SESSION_ROOT"] = str(root)
    base["PLAYOS_RUNTIME_DIR"] = str(runtime_dir)
    base["PLAYOS_DATA_DIR"] = str(data_dir)
    base["PLAYOS_SESSION"] = "1"

    logs = {}
    procs = {}
    order = ["session", "compositor", "shell"]
    pid_file = None
    shot_meta = None
    try:
        # 1. session host (control.sock + compositor.sock + game/overlay owner)
        logs["session"] = _open_log(data_dir, "session.log")
        session_env = dict(base)
        session_args = [str(bins["session"]),
                        "--session-root", str(root),
                        "--runtime-dir", str(runtime_dir),
                        "--data-dir", str(data_dir)]
        if no_overlay:
            session_args.append("--no-overlay")
        else:
            ov = Path(overlay).expanduser() if overlay else bins["overlay"]
            session_args += ["--overlay", str(ov)]
        procs["session"] = subprocess.Popen(
            session_args, env=session_env,
            stdin=subprocess.DEVNULL, stdout=logs["session"],
            stderr=logs["session"], start_new_session=True,
        )
        pid_file = runtime_dir / "session.pid"
        try:
            pid_file.write_text(f"{procs['session'].pid}\n", encoding="utf-8")
        except OSError:
            pid_file = None
        if not (_wait_file(runtime_dir / "control.sock", 5.0)
                and _wait_file(runtime_dir / "compositor.sock", 5.0)):
            raise CliError("playos-session did not create its sockets",
                           code="session_start_failed", exit_code=1,
                           extra={"log": _tail(Path(data_dir) / "log" / "session.log")})

        # 2. compositor (nested Wayland backend on the parent display)
        logs["compositor"] = _open_log(data_dir, "compositor.log")
        comp_env = dict(base)
        comp_env["XDG_RUNTIME_DIR"] = str(runtime_dir)
        comp_env["WAYLAND_DISPLAY"] = parent_display
        comp_env["PLAYOS_BACKEND"] = "wayland"
        comp_env["WLR_WL_OUTPUTS"] = f"PlayOS:{w}x{h}"
        procs["compositor"] = subprocess.Popen(
            [str(bins["compositor"])], env=comp_env,
            stdin=subprocess.DEVNULL, stdout=logs["compositor"],
            stderr=logs["compositor"], start_new_session=True,
        )
        if not _wait_file(runtime_dir / "compositor-ready", 10.0):
            raise CliError(
                "playos-compositor did not signal readiness on the nested Wayland backend",
                code="compositor_start_failed", exit_code=1,
                extra={"log": _tail(Path(data_dir) / "log" / "compositor.log")})

        # 3. shell (connects to the nested compositor + control.sock)
        logs["shell"] = _open_log(data_dir, "shell.log")
        shell_env = dict(base)
        shell_env["XDG_RUNTIME_DIR"] = str(runtime_dir)
        shell_env["WAYLAND_DISPLAY"] = "playos-0"
        assets = Path(sdk_root) / "session" / "share" / "playos-shell" / "assets"
        shell_cwd = None
        if assets.is_dir():
            # The shell resolves its relative assets/ fallbacks from the CWD.
            shell_env["PLAYOS_SHELL_ASSETS"] = str(assets)
            shell_cwd = str(assets.parent)
        procs["shell"] = subprocess.Popen(
            [str(bins["shell"])], env=shell_env, cwd=shell_cwd,
            stdin=subprocess.DEVNULL, stdout=logs["shell"],
            stderr=logs["shell"], start_new_session=True,
        )
        _wait_log_contains(Path(data_dir) / "log" / "shell.log",
                           "entering main loop", 15.0, procs["shell"])

        launched = False
        if launch and game_id:
            reply = _plos_request(runtime_dir / "control.sock",
                                  {"v": 1, "type": "LaunchGame",
                                   "game_id": game_id, "manifest_path": ""})
            launched = bool(reply and reply.get("type") == "LaunchGameAck")

        if screenshot:
            shot_meta = _capture_screenshot(
                procs, data_dir, screenshot, screenshot_timeout,
                launch=bool(launched))
        else:
            stop_at = (time.time() + float(timeout)) if timeout else None
            stop = [False]

            def _on_stop(signum, frame):
                stop[0] = True

            prev_handlers = {}
            for sig in (signal.SIGTERM, signal.SIGINT):
                try:
                    prev_handlers[sig] = signal.signal(sig, _on_stop)
                except (OSError, ValueError):
                    pass
            try:
                while True:
                    if stop[0]:
                        break
                    if all(p.poll() is not None for p in procs.values()):
                        break
                    if stop_at is not None and time.time() >= stop_at:
                        break
                    time.sleep(0.1)
            finally:
                for sig, handler in prev_handlers.items():
                    try:
                        signal.signal(sig, handler)
                    except (OSError, ValueError):
                        pass
    finally:
        try:
            if pid_file is not None:
                pid_file.unlink()
        except OSError:
            pass

        def _term(name):
            p = procs.get(name)
            if p is None or p.poll() is not None:
                return
            try:
                p.terminate()
            except OSError:
                pass

        def _wait(name, timeout):
            p = procs.get(name)
            if p is None:
                return
            try:
                p.wait(timeout=timeout)
            except Exception:
                try:
                    p.kill()
                except OSError:
                    pass

        # Session owns the game lifecycle: let it reap the game and notify the
        # compositor/shell before those go away.
        _term("session")
        _wait("session", 5.0)
        for name in ("shell", "compositor"):
            _term(name)
        deadline = time.time() + 3.0
        for name in ("shell", "compositor"):
            p = procs.get(name)
            if p is None:
                continue
            try:
                p.wait(timeout=max(0.1, deadline - time.time()))
            except Exception:
                try:
                    p.kill()
                except OSError:
                    pass
        for f in logs.values():
            try:
                f.close()
            except OSError:
                pass

    exit_codes = {name: p.returncode for name, p in procs.items()}
    ok = procs.get("session") is not None and procs["session"].returncode in (
        0, None, -signal.SIGTERM, -signal.SIGINT)
    payload = {
        "ok": bool(ok),
        "command": "session",
        "profile": "session",
        "session_root": str(root),
        "runtime_dir": str(runtime_dir),
        "data_dir": str(data_dir),
        "size": f"{w}x{h}",
        "display": parent_display,
        "game_id": game_id,
        "install_dir": str(install_dir) if install_dir else None,
        "launched": launched,
        "no_overlay": bool(no_overlay),
        "pids": {name: p.pid for name, p in procs.items()},
        "exit_codes": exit_codes,
    }
    if shot_meta is not None:
        payload["screenshot"] = shot_meta
    if not json_mode:
        if not ok:
            print(f"playos session failed: exit codes {exit_codes}", file=sys.stderr)
            log = _tail(Path(data_dir) / "log" / "compositor.log")
            if log:
                print(log, file=sys.stderr)
    return payload
