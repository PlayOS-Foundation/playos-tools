#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
playos-dev MCP stdio wrapper (Sprint 30).

Exposes the same typed operations as the CLI. No hidden shell execution.
"""

import json
import os
import sys
import tempfile
import time
import types

from playos_dev import (Client, DevError, Transport, _make_ustar,
                        build_update_bundle, compare_reports, deploy_all,
                        discover_targets, execute_tests, find_target,
                        games_deploy,
                        load_baseline, load_targets, request_profile,
                        resolve_host, resolve_suite, run_suite, select_targets,
                        target_key)

TOOLS = [
    ("dev_doctor", "Run the device doctor checks (includes the active local profile)", {}),
    ("dev_status", "Device, active profile, service and network status", {}),
    ("dev_deploy", "Push a shell binary (and optional assets) then hot-swap",
     {"binary": "path", "assets": "directory (optional)", "restart": "bool"}),
    ("dev_hotswap", "Mount previously pushed staging paths",
     {"binary": "staging path", "assets": "staging path (optional)", "restart": "bool"}),
    ("dev_screenshot", "Trigger a screenshot (profile-aware) and return its metadata", {}),
    ("dev_logs", "Return the last N log lines (filters optional; game:<id> supported)",
     {"source": "shell|compositor|init|devd|boot|game:<id>", "game_id": "string",
      "lines": "int", "level": "string", "grep": "string", "since_boot": "bool"}),
    ("dev_restart", "Restart the shell or overlay", {"service": "shell|overlay"}),
    ("dev_rollback", "Remove a service's bind mount and restart it",
     {"service": "shell|compositor|overlay"}),
    ("dev_bench", "Measure real FPS/frame stats for a target (no fabricated fields)",
     {"duration_ms": "int", "target": "shell|compositor|overlay|game[:id]"}),
    ("dev_update", "Upload and apply a dev-signed rootfs (and optional boot) bundle",
     {"bundle": "path (optional)", "from_squashfs": "path (optional)",
      "version": "string", "refdistro": "path", "boot": "path (optional)",
      "reboot": "bool"}),
    ("dev_reboot", "Request an orderly reboot through init", {}),
    ("dev_display", "List outputs or set mirror/external",
     {"mode": "mirror|external (optional)"}),
    ("dev_wifi", "Wi-Fi link status, stored networks, or forget one",
     {"action": "status|saved|forget", "ssid": "string (forget)"}),
    ("dev_time", "Read the device clock status, force a sync, or set it",
     {"action": "status|sync|set", "epoch": "int (seconds since 1970)"}),
    ("dev_config", "Read or set a validated shell setting for the active profile (hdmi_mode is system-wide)",
     {"action": "get|set", "key": "string", "value": "string"}),
    ("dev_games", "List, launch, terminate or deploy games (deploy takes a payload dir or ustar .tar)",
     {"action": "list|launch|terminate|deploy", "id": "string",
      "path": "payload directory or ustar tar (deploy)",
      "game_id": "string (deploy override; optional)",
      "replace_running": "bool (deploy; optional)"}),
    ("dev_slots", "Read A/B slots or request rollback",
     {"action": "show|rollback"}),
    ("dev_discover", "Listen for devd discovery beacons", {}),
    ("dev_select", "Select the dev target used by subsequent MCP calls (id, host or last)",
     {"target": "id, host or last (optional; default last)"}),
    ("dev_targets", "List the target registry, optionally refreshing from beacons",
     {"refresh": "bool"}),
    ("dev_deploy_all", "Deploy compositor+shell+overlay from the Buildroot output",
     {"from": "directory (optional)", "restart": "bool"}),
    ("dev_input", "Inject a virtual gamepad/keyboard event",
     {"action": "attach|destroy|button|axis|key", "code": "string",
      "value": "int", "hold_ms": "int", "kind": "gamepad|keyboard"}),
    ("dev_test", "Run a suite on one, several or all registered targets",
     {"suite": "name or path", "report": "path (optional)", "target": "id (repeatable)",
      "all": "bool", "jobs": "int", "fail_fast": "bool", "wait_lock": "int",
      "baseline": "path (optional)", "update_baseline": "path (optional)",
      "baseline_target_class": "string (optional)",
      "tolerance_pct": "number (optional)", "tolerance_temp": "number (optional)"}),
    ("dev_crashes", "Crash triage: dmesg, coredumps, log context",
     {"lines": "int"}),
    ("dev_perf", "Frame percentiles, service CPU/RSS and GPU data", {}),
    ("dev_stream", "Capture a short screen stream to PNG frames",
     {"seconds": "int", "fps": "int", "out": "directory"}),
    ("dev_profile", "Capture a cross-role performance report and return it",
     {"seconds": "int (optional)", "label": "string (optional)",
      "target": "shell|game|overlay (optional)"}),
    ("dev_monitor", "Poll perf a few times and return the samples",
     {"seconds": "int (optional)", "interval": "number (optional)"}),
    ("dev_compare", "Compare a saved report against a baseline (host-only)",
     {"run": "report path", "baseline": "baseline path",
      "tolerance_pct": "number (optional)", "tolerance_temp": "number (optional)"}),
]


def _tool_list():
    out = []
    for name, desc, props in TOOLS:
        schema = {"type": "object", "properties": {}, "additionalProperties": False}
        for key, typ in props.items():
            if typ == "bool":
                schema["properties"][key] = {"type": "boolean"}
            elif typ == "int":
                schema["properties"][key] = {"type": "integer"}
            elif typ.startswith("number"):
                schema["properties"][key] = {"type": "number"}
            else:
                schema["properties"][key] = {"type": "string"}
        out.append({"name": name, "description": desc, "inputSchema": schema})
    return out


_SELECTED_TARGET = None


def _connection_params(args):
    host = getattr(args, "host", None)
    port = getattr(args, "port", 7788)
    ssh_user = getattr(args, "ssh_user", "root")
    ssh_port = getattr(args, "ssh_port", 22)
    selected = _SELECTED_TARGET
    if selected and (not host or host == "last"):
        host = selected.get("host", host)
        port = selected.get("port", port)
        ssh_user = selected.get("ssh_user", ssh_user)
        ssh_port = selected.get("ssh_port", ssh_port)
    elif not host or host == "last":
        host = resolve_host(host)
    return {
        "host": host,
        "direct": bool(getattr(args, "direct", False)),
        "port": port,
        "token": getattr(args, "token", None),
        "token_file": getattr(args, "token_file", None),
        "ssh_user": ssh_user,
        "ssh_known_hosts": getattr(args, "ssh_known_hosts", None),
        "ssh_option": getattr(args, "ssh_option", []),
        "ssh_port": ssh_port,
    }


def _connect(args):
    params = _connection_params(args)
    tr = Transport(params["host"], direct=params["direct"],
                   port=params["port"], token=params["token"],
                   token_file=params["token_file"], ssh_user=params["ssh_user"],
                   ssh_known_hosts=params["ssh_known_hosts"],
                   ssh_options=params["ssh_option"],
                   ssh_port=params["ssh_port"]).open()
    cli = Client(tr)
    cli.hello()
    return tr, cli


def _request_timeout(cli, op, args, timeout):
    sock = getattr(cli, "sock", None)
    old = sock.gettimeout() if sock else None
    if sock:
        sock.settimeout(timeout)
    try:
        return cli.request(op, args)
    finally:
        if sock and old is not None:
            sock.settimeout(old)


def _call(args, name, arguments):
    # Registry and multi-target suites are host-only: no single bound transport.
    global _SELECTED_TARGET
    if name == "dev_select":
        target = arguments.get("target")
        if not target or target == "last":
            host = resolve_host(None)
            entry = find_target(host) or {
                "id": "manual-" + host, "host": host,
                "port": getattr(args, "port", 7788),
                "ssh_port": getattr(args, "ssh_port", 22),
                "ssh_user": getattr(args, "ssh_user", "root")}
        else:
            entry = find_target(str(target))
            if not entry:
                text = str(target)
                if not text or any(ch.isspace() for ch in text) or "://" in text:
                    raise DevError(f"invalid target: {target}")
                entry = {"id": "manual-" + text, "host": text,
                         "port": getattr(args, "port", 7788),
                         "ssh_port": getattr(args, "ssh_port", 22),
                         "ssh_user": getattr(args, "ssh_user", "root")}
        _SELECTED_TARGET = dict(entry)
        return {"ok": True, "command": "select", "target": dict(entry)}
    if name == "dev_targets":
        if arguments.get("refresh"):
            discover_targets()
        return {"schema": 1, "targets": load_targets()}
    if name == "dev_discover":
        return {"targets": discover_targets()}
    if name == "dev_test":
        suite, _ = resolve_suite(arguments["suite"])
        ids = arguments.get("target")
        if isinstance(ids, str):
            ids = [ids]
        if arguments.get("all"):
            targets = select_targets(all_targets=True)
        elif ids:
            targets = select_targets(ids)
        else:
            host = resolve_host(args.host)
            targets = [find_target(host) or {
                "id": "manual-" + host, "host": host, "port": args.port,
                "ssh_user": args.ssh_user,
                "ssh_port": getattr(args, "ssh_port", 22),
                "labels": [], "caps": {}, "build": {}}]
        if not targets:
            raise DevError("no targets registered")
        ns = types.SimpleNamespace(
            host=args.host, direct=args.direct, port=args.port,
            ssh_user=args.ssh_user, ssh_port=getattr(args, "ssh_port", 22),
            ssh_known_hosts=args.ssh_known_hosts, ssh_option=args.ssh_option,
            token=args.token, token_file=args.token_file,
            jobs=int(arguments.get("jobs", 0) or 0),
            fail_fast=bool(arguments.get("fail_fast")),
            wait_lock=float(arguments.get("wait_lock", 0) or 0),
            baseline=arguments.get("baseline"),
            update_baseline=arguments.get("update_baseline"),
            tolerance_pct=arguments.get("tolerance_pct",
                                        getattr(args, "tolerance_pct", 10.0)),
            tolerance_temp=arguments.get("tolerance_temp",
                                         getattr(args, "tolerance_temp", 5.0)),
            baseline_target_class=arguments.get("baseline_target_class", ""))
        code, report = execute_tests(ns, suite, targets,
                                     arguments.get("report"))
        return {"ok": code == 0, "exit_code": code, "report": report}
    if name == "dev_compare":
        import json as _json
        try:
            with open(arguments["run"]) as f:
                run_report = _json.load(f)
            baseline = load_baseline(arguments["baseline"])
        except (OSError, ValueError) as e:
            raise DevError(str(e))
        return compare_reports(
            run_report, baseline,
            float(arguments.get("tolerance_pct", 10.0)),
            float(arguments.get("tolerance_temp", 5.0)))

    tr = cli = None
    try:
        tr, cli = _connect(args)
        if name == "dev_doctor":
            return cli.request("doctor")
        if name == "dev_status":
            return cli.request("status")
        if name == "dev_deploy":
            b = cli.push(arguments["binary"], "binary")
            a = None
            assets = arguments.get("assets")
            if assets:
                with tempfile.NamedTemporaryFile(suffix=".tar", delete=False) as tmp:
                    tar_path = tmp.name
                try:
                    _make_ustar(assets, tar_path)
                    a = cli.push(tar_path, "assets_tar", name="assets.tar")
                finally:
                    os.unlink(tar_path)
            return cli.request("hotswap", {
                "binary": b["path"], "assets": a["path"] if a else None,
                "restart": arguments.get("restart", True)})
        if name == "dev_hotswap":
            return cli.request("hotswap", {
                "binary": arguments["binary"],
                "assets": arguments.get("assets"),
                "restart": arguments.get("restart", True)})
        if name == "dev_screenshot":
            return cli.request("screenshot", {})
        if name == "dev_logs":
            source = arguments.get("source", "shell")
            game_id = arguments.get("game_id")
            if isinstance(source, str) and source.startswith("game:"):
                game_id = source[5:]
                source = "game"
            args = {"source": source, "mode": "tail",
                    "lines": arguments.get("lines", 50)}
            if game_id:
                args["game_id"] = game_id
            for key in ("level", "grep"):
                if arguments.get(key):
                    args[key] = arguments[key]
            if arguments.get("since_boot"):
                args["since_boot"] = True
            return cli.request("logs", args)
        if name == "dev_restart":
            return cli.request("restart", {"service": arguments["service"]})
        if name == "dev_rollback":
            return cli.request("rollback", {
                "service": arguments.get("service", "shell"),
                "restart": True})
        if name == "dev_deploy_all":
            return deploy_all(cli, arguments.get("from"),
                              arguments.get("restart", True))
        if name == "dev_input":
            action = arguments.get("action", "attach")
            if action == "attach":
                return cli.request("input_attach")
            if action == "destroy":
                return cli.request("input_destroy")
            return cli.request("input", {
                "kind": ("keyboard" if action == "key"
                         else arguments.get("kind", "gamepad")),
                "event": ("axis" if action == "axis"
                          else ("key" if action == "key" else "button")),
                "code": arguments.get("code", ""),
                "value": arguments.get("value", 1),
                "hold_ms": arguments.get("hold_ms", 0)})
        if name == "dev_crashes":
            lines = max(10, min(int(arguments.get("lines", 200) or 200), 500))
            r = dict(cli.request("crashes", {"lines": lines}))
            r["ok"] = True
            r["command"] = "crash"
            return r
        if name == "dev_perf":
            return cli.request("perf", {})
        if name == "dev_stream":
            return cli.screen_stream(arguments.get("seconds", 5),
                                     arguments.get("fps", 2),
                                     arguments.get("out", "output/tests/stream"))
        if name == "dev_profile":
            target = arguments.get("target")
            targets = None
            if target:
                if target in ("shell", "game", "overlay"):
                    targets = [target]
                elif str(target).startswith("game:"):
                    targets = ["game"]
                else:
                    raise DevError("invalid profile target")
            r = dict(request_profile(cli, arguments.get("seconds", 10), targets,
                                     arguments.get("label")))
            import json as _json
            if r.get("path"):
                with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
                    tmp_path = tmp.name
                try:
                    cli.download(r["path"], tmp_path)
                    with open(tmp_path) as f:
                        r["report"] = _json.load(f)
                finally:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
            r["ok"] = True
            r["command"] = "profile"
            return r
        if name == "dev_monitor":
            seconds = max(1, min(int(arguments.get("seconds", 3) or 3), 30))
            interval = max(0.2, float(arguments.get("interval", 1.0) or 1.0))
            samples = []
            deadline = time.time() + seconds
            try:
                while True:
                    samples.append(cli.request("perf", {}))
                    if time.time() >= deadline:
                        break
                    time.sleep(interval)
            except KeyboardInterrupt:
                pass
            return {"samples": samples}
        if name == "dev_bench":
            duration = max(100, min(int(arguments.get("duration_ms", 2000) or 2000),
                                    300000))
            req = {"duration_ms": duration}
            if arguments.get("target"):
                req["target"] = arguments["target"]
            r = dict(_request_timeout(
                cli, "bench", req, max(30.0, duration / 1000.0 + 20.0)))
            r["ok"] = True
            r["command"] = "bench"
            return r
        if name == "dev_update":
            bundle = arguments.get("bundle")
            if arguments.get("from_squashfs") or not bundle:
                bundle, _ = build_update_bundle(
                    arguments.get("from_squashfs"),
                    arguments.get("version"),
                    arguments.get("refdistro"),
                    boot=arguments.get("boot"))
            up = cli.push(bundle, "update_bundle")
            r = cli.request("update", {"path": up["path"]})
            r["uploaded"] = up
            if arguments.get("reboot") and r.get("accepted"):
                try:
                    cli.request("reboot")
                except DevError:
                    pass
                r["reboot"] = {"reboot": "requested"}
            return r
        if name == "dev_reboot":
            return cli.request("reboot")
        if name == "dev_display":
            mode = arguments.get("mode")
            return (cli.request("display_set", {"mode": mode}) if mode
                    else cli.request("display"))
        if name == "dev_wifi":
            return cli.request("wifi", {
                "action": arguments.get("action", "status"),
                "ssid": arguments.get("ssid", "")})
        if name == "dev_time":
            action = arguments.get("action", "status")
            if action == "sync":
                r = cli.request("time_sync", {})
                deadline = time.time() + 12.0
                while r.get("pending") and time.time() < deadline:
                    time.sleep(0.5)
                    r = cli.request("time", {})
                return r
            if action == "set":
                return cli.request("time_set",
                                   {"epoch": int(arguments.get("epoch", 0))})
            return cli.request("time", {})
        if name == "dev_config":
            if arguments.get("action", "get") == "set":
                return cli.request("config_set", {
                    "key": arguments.get("key", ""),
                    "value": arguments.get("value", "")})
            return cli.request("config")
        if name == "dev_games":
            action = arguments.get("action", "list")
            if action == "deploy":
                path = arguments.get("path") or arguments.get("id")
                if not path:
                    raise DevError("dev_games deploy needs a payload path")
                r = dict(games_deploy(cli, path, arguments.get("game_id"),
                                      bool(arguments.get("replace_running", False))))
                r["ok"] = True
                r["command"] = "deploy"
                return r
            if action == "launch":
                return cli.request("games_launch", {"id": arguments.get("id", "")})
            if action == "terminate":
                return cli.request("games_terminate")
            return cli.request("games")
        if name == "dev_slots":
            return cli.request("slots_rollback"
                               if arguments.get("action") == "rollback"
                               else "slots")
        raise DevError(f"unknown tool {name}")
    finally:
        if cli:
            try:
                cli.file.close()
            except OSError:
                pass
        if tr:
            tr.close()


def _send(obj):
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def serve(args):
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            _send({"jsonrpc": "2.0", "id": None,
                   "error": {"code": -32700, "message": "parse error"}})
            continue
        mid = req.get("id")
        method = req.get("method")
        if method == "initialize":
            _send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "playos-dev", "version": "0.1"}}})
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            _send({"jsonrpc": "2.0", "id": mid,
                   "result": {"tools": _tool_list()}})
        elif method == "tools/call":
            params = req.get("params", {})
            name = params.get("name")
            arguments = params.get("arguments") or {}
            try:
                result = _call(args, name, arguments)
                _send({"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text",
                                 "text": json.dumps(result, indent=2)}],
                    "isError": False}})
            except Exception as e:  # noqa: BLE001 — tool errors are data
                _send({"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": str(e)}],
                    "isError": True}})
        else:
            _send({"jsonrpc": "2.0", "id": mid,
                   "error": {"code": -32601, "message": "method not found"}})
    return 0
