#!/usr/bin/env python3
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
                        build_update_bundle, deploy_all, discover_targets,
                        execute_tests, find_target, load_targets,
                        resolve_suite, run_suite, select_targets, target_key)

TOOLS = [
    ("dev_doctor", "Run the device doctor checks (includes the active local profile)", {}),
    ("dev_status", "Device, active profile, service and network status", {}),
    ("dev_deploy", "Push a shell binary (and optional assets) then hot-swap",
     {"binary": "path", "assets": "directory (optional)", "restart": "bool"}),
    ("dev_hotswap", "Mount previously pushed staging paths",
     {"binary": "staging path", "assets": "staging path (optional)", "restart": "bool"}),
    ("dev_screenshot", "Trigger a screenshot (profile-aware) and return its metadata", {}),
    ("dev_logs", "Return the last N log lines (filters optional)",
     {"source": "shell|compositor|init|devd|boot", "lines": "int",
      "level": "string", "grep": "string", "since_boot": "bool"}),
    ("dev_restart", "Restart the shell or overlay", {"service": "shell|overlay"}),
    ("dev_rollback", "Remove a service's bind mount and restart it",
     {"service": "shell|compositor|overlay"}),
    ("dev_bench", "Sample shell FPS/frame time", {"duration_ms": "int"}),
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
    ("dev_games", "List, launch or terminate games",
     {"action": "list|launch|terminate", "id": "string"}),
    ("dev_slots", "Read A/B slots or request rollback",
     {"action": "show|rollback"}),
    ("dev_discover", "Listen for devd discovery beacons", {}),
    ("dev_targets", "List the target registry, optionally refreshing from beacons",
     {"refresh": "bool"}),
    ("dev_deploy_all", "Deploy compositor+shell+overlay from the Buildroot output",
     {"from": "directory (optional)", "restart": "bool"}),
    ("dev_input", "Inject a virtual gamepad/keyboard event",
     {"action": "attach|destroy|button|axis|key", "code": "string",
      "value": "int", "hold_ms": "int", "kind": "gamepad|keyboard"}),
    ("dev_test", "Run a suite on one, several or all registered targets",
     {"suite": "name or path", "report": "path (optional)", "target": "id (repeatable)",
      "all": "bool", "jobs": "int", "fail_fast": "bool", "wait_lock": "int"}),
    ("dev_crashes", "Crash triage: dmesg, coredumps, log context", {}),
    ("dev_perf", "Frame percentiles, service CPU/RSS and GPU data", {}),
    ("dev_stream", "Capture a short screen stream to PNG frames",
     {"seconds": "int", "fps": "int", "out": "directory"}),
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
            else:
                schema["properties"][key] = {"type": "string"}
        out.append({"name": name, "description": desc, "inputSchema": schema})
    return out


def _connect(args):
    tr = Transport(args.host, direct=args.direct, port=args.port,
                   token=args.token, token_file=args.token_file,
                   ssh_user=args.ssh_user,
                   ssh_known_hosts=args.ssh_known_hosts,
                   ssh_options=args.ssh_option).open()
    cli = Client(tr)
    cli.hello()
    return tr, cli


def _call(args, name, arguments):
    # Registry and multi-target suites are host-only: no single bound transport.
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
            from playos_dev import resolve_host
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
            wait_lock=float(arguments.get("wait_lock", 0) or 0))
        code, report = execute_tests(ns, suite, targets,
                                     arguments.get("report"))
        return {"ok": code == 0, "exit_code": code, "report": report}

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
            args = {"source": arguments.get("source", "shell"),
                    "mode": "tail", "lines": arguments.get("lines", 50)}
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
            return cli.request("crashes", {})
        if name == "dev_perf":
            return cli.request("perf", {})
        if name == "dev_stream":
            return cli.screen_stream(arguments.get("seconds", 5),
                                     arguments.get("fps", 2),
                                     arguments.get("out", "output/tests/stream"))
        if name == "dev_bench":
            return cli.request("bench", {
                "duration_ms": arguments.get("duration_ms", 2000)})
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
