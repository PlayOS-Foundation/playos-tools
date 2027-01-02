# SPDX-License-Identifier: MIT
"""Stdlib MCP stdio server for the PlayOS SDK (Sprint 137).

`playos mcp` speaks line-delimited JSON-RPC 2.0 (MCP protocol 2024-11-05) on
stdin/stdout and exposes project lifecycle tools. Quick tools call the same
Python functions as the CLI in-process; long-running build/test/run/session
tools spawn the `playos ... --json` CLI in a child process group so
`timeout_s` can kill them cleanly. stdout carries only JSON-RPC lines.
"""

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

from . import (__version__, asset, assetgen, check, codes, context, doctor, lock,
               manifest, package, project_agents, sdk_info, templates)
from .errors import CliError

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "playos-sdk"
DEFAULT_BUILD_TIMEOUT = 900.0
DEFAULT_SESSION_TIMEOUT = 30.0
MAX_TIMEOUT = 3600.0
MAX_LOG_LINES = 500


class McpToolError(Exception):
    def __init__(self, message, *, code="error", hint=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def to_dict(self):
        out = {"code": self.code, "message": self.message}
        if self.hint:
            out["hint"] = self.hint
        return out


def _sdk_bin():
    return Path(__file__).resolve().parents[2] / "bin" / "playos"


def _str(default=None, desc=""):
    d = {"type": "string"}
    if default is not None:
        d["default"] = default
    if desc:
        d["description"] = desc
    return d


def _int(desc=""):
    d = {"type": "integer"}
    if desc:
        d["description"] = desc
    return d


def _num(desc=""):
    d = {"type": "number"}
    if desc:
        d["description"] = desc
    return d


def _bool(desc=""):
    d = {"type": "boolean"}
    if desc:
        d["description"] = desc
    return d


def _strlist(desc=""):
    d = {"type": "array", "items": {"type": "string"}}
    if desc:
        d["description"] = desc
    return d


def _schema(props, required):
    return {
        "type": "object",
        "properties": props,
        "required": list(required),
        "additionalProperties": False,
    }


TOOLS = [
    {
        "name": "sdk_context",
        "description": "Return the compact playos-sdk-context-v1 SDK/API/limits map",
        "inputSchema": _schema({
            "format": _str("json", "json|markdown (default json)"),
            "template": _str(None, "scope context to one canonical template id"),
        }, []),
    },
    {
        "name": "sdk_explain",
        "description": "Explain a stable CLI error/check/asset-finding code",
        "inputSchema": _schema({"code": _str(None, "code to explain")}, ["code"]),
    },
    {
        "name": "sdk_templates_list",
        "description": "List canonical SDK project templates",
        "inputSchema": _schema({}, []),
    },
    {
        "name": "sdk_project_new",
        "description": "Create a project from a canonical template (adds lockfile + AGENTS.md)",
        "inputSchema": _schema({
            "template": _str(None, "template id"),
            "dir": _str(None, "target project directory"),
            "id": _str(None, "manifest id (default: directory name)"),
            "name": _str(None, "manifest display name"),
            "version": _str(None, "manifest version"),
            "description": _str(None, "manifest description"),
            "recipe": _str(None, "bundled recipe pack id (raylib-recipe; default arcade-dodge)"),
            "force": _bool("allow non-empty target / overwrite AGENTS.md"),
        }, ["template", "dir"]),
    },
    {
        "name": "sdk_validate",
        "description": "Validate manifest.json and the project lockfile",
        "inputSchema": _schema({"dir": _str(".", "project directory")}, []),
    },
    {
        "name": "sdk_check",
        "description": "Run read-only PlayOS game contract checks",
        "inputSchema": _schema({
            "dir": _str(".", "project directory"),
            "report": _str(None, "optional path to write playos-test-report-v1 JSON"),
        }, []),
    },
    {
        "name": "sdk_asset_check",
        "description": "Validate assets, audio, shaders and locales (playos-asset-check-v1)",
        "inputSchema": _schema({"dir": _str(".", "project directory")}, []),
    },
    {
        "name": "sdk_asset_generate",
        "description": "Generate a deterministic procedural asset (palette|icon|sprite|sfx|music|level)",
        "inputSchema": _schema({
            "kind": _str(None, "palette|icon|sprite|sfx|music|level"),
            "seed": _int("seed integer 0..4294967295"),
            "out": _str(None, "output file path"),
        }, ["kind", "seed", "out"]),
    },
    {
        "name": "sdk_build",
        "description": "Build a project for a profile (device|desktop|emulator|session)",
        "inputSchema": _schema({
            "dir": _str(".", "project directory"),
            "profile": _str(None, "device|desktop|emulator|session"),
            "variant": _str(None, "template variant (es3|gl43|gles3|gl46)"),
            "build_dir": _str(None, "explicit build directory"),
            "timeout_s": _num("timeout seconds (default 900, max 3600)"),
        }, ["profile"]),
    },
    {
        "name": "sdk_run_desktop",
        "description": "Build (optional) and run the desktop-profile binary (bounded by timeout_s)",
        "inputSchema": _schema({
            "dir": _str(".", "project directory"),
            "build": _bool("build before running (default true)"),
            "timeout_s": _num("timeout seconds (default 30, max 3600)"),
        }, []),
    },
    {
        "name": "sdk_session_run",
        "description": "Run the desktop-hosted PlayOS session (bounded by timeout_s)",
        "inputSchema": _schema({
            "dir": _str(None, "optional project directory to stage"),
            "build": _bool("build before stage (default: true when dir given)"),
            "no_build": _bool("use existing session build"),
            "size": _str(None, "output size WxH (default 1280x720)"),
            "no_overlay": _bool("run without the overlay"),
            "launch": _bool("launch the staged game"),
            "screenshot": _str(None, "optional screenshot output path"),
            "timeout_s": _num("session run timeout seconds (default 30, max 3600)"),
        }, []),
    },
    {
        "name": "sdk_session_screenshot",
        "description": "Run a headless-friendly session and capture a screenshot (SIGUSR1 screencopy)",
        "inputSchema": _schema({
            "dir": _str(None, "optional project directory to stage"),
            "launch": _bool("launch the staged game before capture"),
            "size": _str(None, "output size WxH (default 1280x720)"),
            "no_overlay": _bool("run without the overlay"),
            "timeout_s": _num("session timeout seconds (default 30, max 3600)"),
        }, []),
    },
    {
        "name": "sdk_logs_local",
        "description": "Read bounded tails of the session logs (session/compositor/shell)",
        "inputSchema": _schema({
            "session_root": _str(None, "session root (default PLAYOS_SESSION_ROOT/XDG/HOME)"),
            "lines": _int("lines per log (default 50, max 500)"),
        }, []),
    },
    {
        "name": "sdk_test",
        "description": "Run contract checks and build the supported profiles (playos-test-report-v1)",
        "inputSchema": _schema({
            "dir": _str(".", "project directory"),
            "profiles": _strlist("profiles to build (default device+desktop)"),
            "report": _str(None, "optional path to write the JSON report"),
            "runtime": _bool("include the bounded desktop startup probe"),
            "acceptance": _bool("run the acceptance tier (S139)"),
            "acceptance_timeout": _num("acceptance session/screenshot/package timeout seconds (default 60)"),
            "screenshot": _str(None, "acceptance: save the captured screenshot to FILE"),
            "screenshot_dir": _str(None, "acceptance: save screenshots under DIR"),
            "require_session": _bool("acceptance: fail when session/screenshot cannot run"),
            "keep": _bool("acceptance: keep temporary evaluation artifacts"),
            "timeout_s": _num("timeout seconds (default 900, max 3600)"),
        }, []),
    },
    {
        "name": "sdk_doctor",
        "description": "Run read-only SDK and host prerequisite checks",
        "inputSchema": _schema({}, []),
    },
    {
        "name": "sdk_lock_update",
        "description": "Write/refresh playos.lock.json",
        "inputSchema": _schema({"dir": _str(".", "project directory")}, []),
    },
    {
        "name": "sdk_pkg_package",
        "description": "Build a signed .gpk package from a project",
        "inputSchema": _schema({
            "dir": _str(".", "project directory"),
            "out": _str(None, "output .gpk path"),
        }, ["out"]),
    },
    {
        "name": "sdk_pkg_verify",
        "description": "Verify a .gpk package (hashes, signature, layout)",
        "inputSchema": _schema({"file": _str(None, ".gpk file path")}, ["file"]),
    },
]

_TOOLS_BY_NAME = {t["name"]: t for t in TOOLS}


def tool_list():
    return [dict(t) for t in TOOLS]


def _env(env=None):
    return dict(os.environ if env is None else env)


def _sdk_root(env):
    return sdk_info.resolve_sdk_root(env)[0]


def _templates_dir(root, env):
    tdir, searched = sdk_info.resolve_templates_dir(root, env)
    if tdir is None or not Path(tdir).is_dir():
        raise McpToolError(
            "templates directory not found", code="templates_missing",
            hint="export the SDK or set PLAYOS_TEMPLATES_DIR (searched: "
                 + ", ".join(searched) + ")")
    return Path(tdir)


def _max_api(root):
    major, _ = sdk_info.api_version_from_header(root)
    return major if major else 1


def _validate_args(name, arguments):
    if not isinstance(arguments, dict):
        raise McpToolError("arguments must be an object", code="usage")
    tool = _TOOLS_BY_NAME.get(name)
    if tool is None:
        raise McpToolError(f"unknown tool: {name}", code="unknown_tool")
    schema = tool["inputSchema"]
    props = schema["properties"]
    for key in arguments:
        if key not in props:
            raise McpToolError(f"unknown argument for {name}: {key}", code="usage")
    for key in schema["required"]:
        if key not in arguments:
            raise McpToolError(f"missing required argument for {name}: {key}",
                               code="usage")
    for key, value in arguments.items():
        t = props[key].get("type")
        if t == "string" and not isinstance(value, str):
            raise McpToolError(f"{name}:{key} must be a string", code="usage")
        if t == "boolean" and not isinstance(value, bool):
            raise McpToolError(f"{name}:{key} must be a boolean", code="usage")
        if t == "integer" and (not isinstance(value, int) or isinstance(value, bool)):
            raise McpToolError(f"{name}:{key} must be an integer", code="usage")
        if t == "number" and (not isinstance(value, (int, float))
                              or isinstance(value, bool)):
            raise McpToolError(f"{name}:{key} must be a number", code="usage")
        if t == "array" and (not isinstance(value, list)
                             or not all(isinstance(v, str) for v in value)):
            raise McpToolError(f"{name}:{key} must be an array of strings",
                               code="usage")


def _timeout(args, default):
    raw = args.get("timeout_s")
    if raw is None:
        return float(default)
    value = float(raw)
    if value <= 0:
        raise McpToolError("timeout_s must be > 0", code="usage")
    return min(value, MAX_TIMEOUT)


def _run_cli(args, env, timeout_s):
    """Run `playos <args> --json` in a child process group; kill on timeout."""
    cmd = [sys.executable, str(_sdk_bin()), *args, "--json"]
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=_env(env), start_new_session=True,
        )
    except OSError as exc:
        raise McpToolError(f"failed to start playos: {exc}", code="run_failed")
    try:
        out, err = proc.communicate(timeout=timeout_s)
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
        raise McpToolError(
            f"playos {' '.join(args)} timed out after {timeout_s:g}s",
            code="timeout",
            hint="increase timeout_s or narrow the operation",
        )
    payload = None
    for line in reversed([l for l in out.splitlines() if l.strip()]):
        try:
            payload = json.loads(line)
            break
        except ValueError:
            continue
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        err_obj = payload["error"]
        raise McpToolError(
            err_obj.get("message", "command failed"),
            code=err_obj.get("code", "error"),
            hint=err_obj.get("hint"),
        )
    if payload is None:
        tail = (err or out or "").strip().splitlines()[-5:]
        raise McpToolError(
            f"playos exited {proc.returncode} without a JSON result",
            code="child_failed",
            hint=" | ".join(tail)[:400] or None,
        )
    return payload


def _validate_payload(directory, env, root):
    payload = manifest.validate_project(
        directory, installed=False, max_api_version=_max_api(root))
    try:
        lock_res = lock.check_project(directory, sdk_root=root, env=env)
    except CliError as exc:
        if exc.code == "project_missing":
            lock_res = None
        else:
            raise
    if lock_res is not None:
        payload["warnings"] = list(lock_res.get("warnings") or [])
        payload["lock"] = {
            "path": lock_res.get("lock_path"),
            "status": lock_res.get("status"),
            "present": bool(lock_res.get("lock")),
        }
        if lock_res.get("errors"):
            payload["errors"] = list(payload.get("errors") or []) + lock_res["errors"]
            payload["ok"] = False
    else:
        payload.setdefault("warnings", [])
    return payload


def _logs_local(args, env):
    from . import session as session_mod
    root = (Path(args["session_root"]).expanduser() if args.get("session_root")
            else session_mod.session_root(env))
    lines = int(args.get("lines", 50))
    lines = max(1, min(lines, MAX_LOG_LINES))
    out = {"ok": True, "session_root": str(root), "logs": {}}
    logdir = root / "data" / "log"
    for name in ("session", "compositor", "shell"):
        path = logdir / f"{name}.log"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            out["logs"][name] = text.splitlines()[-lines:]
        except OSError:
            out["logs"][name] = []
    return out


def call_tool(name, arguments, env=None):
    """Execute one MCP tool and return the JSON-serializable payload."""
    env = _env(env)
    arguments = arguments or {}
    _validate_args(name, arguments)
    args = arguments

    if name == "sdk_context":
        fmt = args.get("format", "json")
        if fmt not in ("json", "markdown"):
            raise McpToolError("format must be json or markdown", code="usage")
        payload = context.build_context(env, template=args.get("template"))
        if fmt == "markdown":
            return {"ok": True, "format": "markdown",
                    "markdown": context.render_markdown(payload), "context": payload}
        return payload

    if name == "sdk_explain":
        out = codes.explain(args["code"])
        if out is None:
            raise McpToolError(f"unknown code: {args['code']}", code="unknown_code",
                               hint="run `playos context --json` to list codes")
        return out

    if name == "sdk_templates_list":
        root = _sdk_root(env)
        tdir = _templates_dir(root, env)
        return {"ok": True, "templates_dir": str(tdir),
                "templates": templates.list_templates(tdir)}

    if name == "sdk_project_new":
        root = _sdk_root(env)
        tdir = _templates_dir(root, env)
        return project_agents.create_project(
            args["template"], args["dir"], project_id=args.get("id"),
            name=args.get("name"), version=args.get("version"),
            description=args.get("description"), force=bool(args.get("force", False)),
            recipe=args.get("recipe"),
            templates_dir=tdir, sdk_root=root, env=env,
            max_api_version=_max_api(root))

    if name == "sdk_validate":
        root = _sdk_root(env)
        return _validate_payload(args.get("dir", "."), env, root)

    if name == "sdk_check":
        report = check.run_check(args.get("dir", "."), env=env)
        if args.get("report") and args["report"] != "-":
            check.write_report(args["report"], report)
        return report

    if name == "sdk_asset_check":
        return asset.run_asset_check(args.get("dir", "."), env=env)

    if name == "sdk_asset_generate":
        return assetgen.generate_asset(args["kind"], args["seed"], args["out"], env=env)

    if name == "sdk_build":
        timeout = _timeout(args, DEFAULT_BUILD_TIMEOUT)
        cli_args = ["build", args.get("dir", "."), "--profile", args["profile"]]
        if args.get("variant"):
            cli_args += ["--variant", args["variant"]]
        if args.get("build_dir"):
            cli_args += ["--build-dir", args["build_dir"]]
        return _run_cli(cli_args, env, timeout)

    if name == "sdk_run_desktop":
        timeout = _timeout(args, DEFAULT_SESSION_TIMEOUT)
        cli_args = ["run", args.get("dir", "."), "--profile", "desktop"]
        if args.get("build") is False:
            cli_args.append("--no-build")
        return _run_cli(cli_args, env, timeout)

    if name == "sdk_session_run":
        timeout = _timeout(args, DEFAULT_SESSION_TIMEOUT)
        cli_args = ["session"]
        if args.get("dir"):
            cli_args.append(args["dir"])
        if args.get("no_build"):
            cli_args.append("--no-build")
        elif args.get("build") is True:
            cli_args.append("--build")
        if args.get("size"):
            cli_args += ["--size", args["size"]]
        if args.get("no_overlay"):
            cli_args.append("--no-overlay")
        if args.get("launch"):
            cli_args.append("--launch")
        if args.get("screenshot"):
            cli_args += ["--screenshot", args["screenshot"]]
        cli_args += ["--timeout", f"{timeout:g}"]
        return _run_cli(cli_args, env, timeout + 30.0)

    if name == "sdk_session_screenshot":
        from . import session as session_mod
        timeout = _timeout(args, DEFAULT_SESSION_TIMEOUT)
        root = session_mod.session_root(env)
        shot = root / "data" / "screenshots" / "mcp-screenshot.png"
        shot.parent.mkdir(parents=True, exist_ok=True)
        cli_args = ["session"]
        if args.get("dir"):
            cli_args.append(args["dir"])
        if args.get("size"):
            cli_args += ["--size", args["size"]]
        if args.get("no_overlay"):
            cli_args.append("--no-overlay")
        if args.get("launch"):
            cli_args.append("--launch")
        cli_args += ["--screenshot", str(shot),
                     "--screenshot-timeout", f"{timeout:g}"]
        return _run_cli(cli_args, env, timeout + 30.0)

    if name == "sdk_logs_local":
        return _logs_local(args, env)

    if name == "sdk_test":
        timeout = _timeout(args, DEFAULT_BUILD_TIMEOUT)
        cli_args = ["test", args.get("dir", ".")]
        for prof in args.get("profiles") or []:
            cli_args += ["--profile", prof]
        if args.get("report"):
            cli_args += ["--report", args["report"]]
        if args.get("runtime"):
            cli_args.append("--runtime")
        if args.get("acceptance"):
            cli_args.append("--acceptance")
        if args.get("acceptance_timeout") is not None:
            at = args["acceptance_timeout"]
            if isinstance(at, bool) or not isinstance(at, (int, float)) or at <= 0:
                raise McpToolError("acceptance_timeout must be a positive number",
                                   code="usage")
            cli_args += ["--acceptance-timeout", f"{float(at):g}"]
        if args.get("screenshot"):
            cli_args += ["--screenshot", args["screenshot"]]
        if args.get("screenshot_dir"):
            cli_args += ["--screenshot-dir", args["screenshot_dir"]]
        if args.get("require_session"):
            cli_args.append("--require-session")
        if args.get("keep"):
            cli_args.append("--keep")
        return _run_cli(cli_args, env, timeout)

    if name == "sdk_doctor":
        return doctor.run(env=env)

    if name == "sdk_lock_update":
        root = _sdk_root(env)
        return lock.write_lock(args.get("dir", "."), sdk_root=root, env=env)

    if name == "sdk_pkg_package":
        return package.package_project(args.get("dir", "."), args["out"], env=env)

    if name == "sdk_pkg_verify":
        return package.verify_package(args["file"], env=env)

    raise McpToolError(f"unknown tool: {name}", code="unknown_tool")


def _send(obj):
    sys.stdout.write(json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n")
    sys.stdout.flush()


def serve(env=None):
    """Serve line-delimited JSON-RPC 2.0 MCP requests on stdin/stdout."""
    env = _env(env)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            _send({"jsonrpc": "2.0", "id": None,
                   "error": {"code": -32700, "message": "parse error"}})
            continue
        if not isinstance(req, dict):
            _send({"jsonrpc": "2.0", "id": None,
                   "error": {"code": -32600, "message": "invalid request"}})
            continue
        mid = req.get("id")
        method = req.get("method")
        if method == "initialize":
            _send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": __version__},
            }})
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            _send({"jsonrpc": "2.0", "id": mid,
                   "result": {"tools": tool_list()}})
        elif method == "tools/call":
            params = req.get("params") or {}
            name = params.get("name")
            arguments = params.get("arguments") or {}
            try:
                result = call_tool(name, arguments, env=env)
                _send({"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text",
                                 "text": json.dumps(result, ensure_ascii=False)}],
                    "isError": False,
                }})
            except CliError as exc:
                _send({"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text",
                                 "text": json.dumps({"error": exc.to_dict()},
                                                    ensure_ascii=False)}],
                    "isError": True,
                }})
            except McpToolError as exc:
                _send({"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text",
                                 "text": json.dumps({"error": exc.to_dict()},
                                                    ensure_ascii=False)}],
                    "isError": True,
                }})
            except Exception as exc:  # noqa: BLE001 — tool errors are data
                _send({"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text",
                                 "text": json.dumps(
                                     {"error": {"code": "error",
                                                "message": str(exc)}},
                                     ensure_ascii=False)}],
                    "isError": True,
                }})
        else:
            _send({"jsonrpc": "2.0", "id": mid,
                   "error": {"code": -32601, "message": "method not found"}})
    return 0
