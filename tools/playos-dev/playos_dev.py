#!/usr/bin/env python3
"""
playos-dev — host client for playos-devd (Sprint 30).

Default transport is an SSH tunnel to 127.0.0.1:7788 with the per-boot token
fetched over SSH. No third-party dependencies.

SPDX-License-Identifier: MIT
"""

import argparse
import base64
import struct
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import fcntl
from concurrent.futures import ThreadPoolExecutor, as_completed

PROTOCOL = 1
TARGETS_SCHEMA = 1
DEFAULT_STEP_TIMEOUT_MS = 30000
DEFAULT_TARGET_TIMEOUT_S = 900
REDACT_KEYS = ("token", "secret", "password", "passphrase", "key")

SSH_OPTS = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ConnectTimeout=5"]


class DevError(Exception):
    pass


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _raw_frame(data, offset):
    return struct.pack("<IQ", len(data), offset) + data


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Transport:
    """Owns the socket and (optionally) the ssh tunnel + token."""

    def __init__(self, host, direct=False, port=7788, token=None,
                 token_file=None, ssh_user="root", ssh_known_hosts=None,
                 ssh_options=None, ssh_port=22):
        self.host = host
        self.direct = direct
        self.port = port
        self.ssh_user = ssh_user
        self.ssh_port = int(ssh_port or 22)
        self.token = token
        self.token_file = token_file
        self.proc = None
        self.sock = None
        self.ssh_opts = list(SSH_OPTS)
        if ssh_known_hosts:
            self.ssh_opts += ["-o", f"UserKnownHostsFile={ssh_known_hosts}"]
        for opt in ssh_options or []:
            self.ssh_opts += ["-o", opt]

    def _read_token(self):
        if self.token:
            return self.token.strip()
        if self.token_file:
            with open(self.token_file, "r", encoding="utf-8") as f:
                return f.read().strip()
        if not self.host:
            raise DevError("no host and no token")
        out = subprocess.check_output(
            ["ssh", *self.ssh_opts, "-p", str(self.ssh_port),
             f"{self.ssh_user}@{self.host}",
             "cat /run/playos/devd.token"],
            stderr=subprocess.DEVNULL)
        return out.decode().strip()

    def open(self):
        self.token = self._read_token()
        target_host, target_port = self.host, self.port
        if not self.direct:
            if not self.host:
                raise DevError("--host is required without --direct")
            local = _free_port()
            self.proc = subprocess.Popen(
                ["ssh", *self.ssh_opts, "-p", str(self.ssh_port), "-N", "-L",
                 f"127.0.0.1:{local}:127.0.0.1:{self.port}",
                 f"{self.ssh_user}@{self.host}"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            target_host, target_port = "127.0.0.1", local
            deadline = time.time() + 8
            while time.time() < deadline:
                try:
                    self.sock = socket.create_connection(
                        (target_host, target_port), timeout=1)
                    break
                except OSError:
                    if self.proc.poll() is not None:
                        raise DevError("ssh tunnel exited")
                    time.sleep(0.1)
            if not self.sock:
                raise DevError("ssh tunnel did not open")
        else:
            self.sock = socket.create_connection(
                (target_host, target_port), timeout=5)
        self.sock.settimeout(30)
        return self

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None


class Client:
    def __init__(self, transport):
        self.t = transport
        self.sock = transport.sock
        self.rid = 0
        self.file = self.sock.makefile("rwb")

    def _send(self, obj):
        self.file.write(json.dumps(obj, separators=(",", ":")).encode() + b"\n")
        self.file.flush()

    def _recv(self):
        line = self.file.readline()
        if not line:
            raise DevError("connection closed")
        return json.loads(line.decode())

    def hello(self):
        self.rid += 1
        self._send({"v": 1, "id": self.rid, "op": "hello", "args": {
            "protocol": PROTOCOL, "client": "playos-dev/0.1",
            "token": self.t.token}})
        r = self._recv()
        if not r.get("ok"):
            raise DevError(r.get("error", {}).get("message", "hello failed"))
        return r["result"]

    def request(self, op, args=None):
        self.rid += 1
        rid = self.rid
        self._send({"v": 1, "id": rid, "op": op, "args": args or {}})
        while True:
            r = self._recv()
            if r.get("id") == rid:
                if not r.get("ok"):
                    e = r.get("error", {})
                    raise DevError(f"{e.get('code', 'error')}: {e.get('message', '')}")
                return r.get("result", {})
            # Events on a request stream are printed by the caller.

    def _send_raw(self, data, offset):
        self.file.flush()
        self.sock.sendall(_raw_frame(data, offset))

    def push(self, path, kind, name=None, mode=0o755, raw=False,
             resume_id=None):
        size = os.path.getsize(path)
        sha = _sha256_file(path)
        name = name or os.path.basename(path)
        begin_args = {"kind": kind, "name": name, "size": size, "sha256": sha,
                      "mode": f"{mode:04o}"}
        if raw:
            begin_args["encoding"] = "raw"
        if resume_id:
            begin_args["resume_id"] = resume_id
        begin = self.request("push_begin", begin_args)
        uid = begin["upload_id"]
        off = int(begin.get("received", 0))
        with open(path, "rb") as f:
            f.seek(off)
            while True:
                chunk = f.read(262144 if raw else 65536)
                if not chunk:
                    break
                if raw:
                    self._send_raw(chunk, off)
                    ack = self._recv()
                    if ack.get("ok") is False:
                        raise DevError(ack.get("error", "raw chunk failed"))
                else:
                    self.request("push_chunk", {
                        "upload_id": uid, "offset": off,
                        "data": base64.b64encode(chunk).decode()})
                off += len(chunk)
        if raw:
            self._send_raw(b"", off)
            ack = self._recv()
            if not ack.get("raw_end") or ack.get("ok") is False:
                raise DevError(ack.get("error", "raw finalize failed"))
            return ack.get("result", {})
        return self.request("push_end", {"upload_id": uid})

    def download(self, path, out):
        off = 0
        with open(out, "wb") as f:
            while True:
                r = self.request("download", {
                    "path": path, "offset": off, "length": 65536})
                f.write(base64.b64decode(r["data"]))
                off += len(base64.b64decode(r["data"]))
                if r.get("eof"):
                    break

    def screen_stream(self, seconds=5, fps=2, outdir="."):
        self.rid += 1
        rid = self.rid
        self._send({"v": 1, "id": rid, "op": "screen_stream",
                    "args": {"seconds": seconds, "fps": fps}})
        os.makedirs(outdir, exist_ok=True)
        sid = None
        frames = []
        while True:
            r = self._recv()
            if r.get("id") == rid:
                if not r.get("ok"):
                    e = r.get("error", {})
                    raise DevError(f"{e.get('code','error')}: {e.get('message','')}")
                sid = r["result"].get("stream_id")
            elif r.get("event") == "screen_frame":
                d = r.get("data", {})
                path = os.path.join(outdir, f"frame-{int(d.get('index',0)):03d}.png")
                with open(path, "wb") as f:
                    f.write(base64.b64decode(d.get("image", "")))
                frames.append(path)
            elif r.get("event") == "screen_end":
                return {"stream_id": sid, "frames": frames,
                        "dropped": r.get("data", {}).get("dropped", 0)}

    def logs_follow(self, source, lines=50, level=None, grep=None, since_boot=False):
        self.rid += 1
        rid = self.rid
        args = {"source": source, "mode": "follow", "lines": lines}
        if level:
            args["level"] = level
        if grep:
            args["grep"] = grep
        if since_boot:
            args["since_boot"] = True
        self._send({"v": 1, "id": rid, "op": "logs", "args": args})
        stream_id = None
        try:
            while True:
                r = self._recv()
                if r.get("id") == rid:
                    if not r.get("ok"):
                        e = r.get("error", {})
                        raise DevError(f"{e.get('code', 'error')}: {e.get('message', '')}")
                    stream_id = r["result"].get("stream_id")
                    print(f"# following {source} ({stream_id})", file=sys.stderr)
                elif r.get("event") == "log":
                    print(r["data"].get("line", ""))
                elif r.get("event") == "keepalive":
                    pass
        except KeyboardInterrupt:
            if stream_id:
                self.request("logs_stop", {"stream_id": stream_id})


def _make_ustar(src_dir, out_path):
    with tarfile.open(out_path, "w", format=tarfile.USTAR_FORMAT) as tf:
        for root, dirs, files in os.walk(src_dir):
            dirs.sort()
            relroot = os.path.relpath(root, src_dir)
            if relroot != ".":
                tf.add(root, arcname=relroot, recursive=False)
            for name in sorted(files):
                full = os.path.join(root, name)
                arc = os.path.normpath(os.path.join(relroot, name))
                tf.add(full, arcname=arc, recursive=False)


def _target_client(target, args):
    tr = Transport(target["host"], direct=args.direct,
                   port=target.get("port") or args.port,
                   token=args.token, token_file=args.token_file,
                   ssh_user=target.get("ssh_user") or args.ssh_user,
                   ssh_known_hosts=args.ssh_known_hosts,
                   ssh_options=args.ssh_option,
                   ssh_port=target.get("ssh_port")
                   or getattr(args, "ssh_port", 22)).open()
    cli = Client(tr)
    cli.hello()
    return tr, cli


def _connect(args):
    host = resolve_host(getattr(args, "host", None))
    target = find_target(host) or {
        "host": host, "port": args.port,
        "ssh_user": args.ssh_user, "ssh_port": getattr(args, "ssh_port", 22)}
    return _target_client(target, args)


def default_refdistro():
    return os.path.abspath(os.path.join(
        os.path.dirname(__file__), "..", "..", "..", "playos-refdistro"))


def config_dir():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    path = os.path.join(base, "playos-dev")
    os.makedirs(path, exist_ok=True)
    return path


def targets_path():
    return os.path.join(config_dir(), "targets.json")


def load_targets():
    try:
        with open(targets_path()) as f:
            return json.load(f).get("targets", [])
    except (OSError, ValueError):
        return []


def save_targets(targets):
    with open(targets_path(), "w") as f:
        json.dump({"schema": TARGETS_SCHEMA, "targets": targets}, f, indent=2)
        f.write("\n")


def _slug(text):
    out = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return out or "device"


def target_key(entry):
    return entry.get("id") or "manual-" + entry["host"]


def _auto_labels(entry):
    model = (entry.get("model") or "").lower()
    return ["ally"] if "ally" in model else []


def _norm_caps(caps):
    return {str(k): bool(v) for k, v in (caps or {}).items()}


def upsert_target(entry, source="beacon"):
    """Merge a beacon/explicit target into the cache, preserving user fields."""
    targets = load_targets()
    host = entry["host"]
    eid = entry.get("id") or "manual-" + host
    existing = None
    for t in targets:
        if target_key(t) == eid or t.get("host") == host:
            existing = t
            break
    old = existing or {}
    old_key = target_key(old) if existing else ""
    if existing and old_key and not old_key.startswith("manual-") \
            and not eid.startswith("manual-") and old_key != eid:
        # A reinstall generates a new device id on the same host. Beacon
        # refresh adopts it; an explicit id conflict is still an error.
        if source != "beacon":
            raise DevError(
                f"target id conflict on {host}: {old_key} vs {eid}")
    # An explicit alias adopts the beacon's real identity.
    if eid.startswith("manual-") and old_key and not old_key.startswith("manual-"):
        eid = old_key
    merged = {
        "id": eid,
        "host": host,
        "port": int(entry.get("port", old.get("port", 7788))),
        "ssh_port": int(entry.get("ssh_port", old.get("ssh_port", 22))),
        "ssh_user": entry.get("ssh_user") or old.get("ssh_user", "root"),
        "labels": list(old.get("labels") or entry.get("labels")
                       or _auto_labels(entry)),
        "caps": {**_norm_caps(entry.get("caps")),
                 **_norm_caps(old.get("caps_override"))},
        "caps_override": _norm_caps(old.get("caps_override")),
        "model": entry.get("model", old.get("model", "")),
        "build": entry.get("build", old.get("build", {})),
        "source": source,
        "last_seen": entry.get("last_seen", time.time()),
    }
    targets = [t for t in targets if t is not existing and t.get("host") != host]
    targets.append(merged)
    save_targets(targets)
    return merged


def add_explicit(host, target_id=None, labels=None, ssh_port=22,
                 ssh_user="root"):
    targets = load_targets()
    for t in targets:
        if t.get("host") == host:
            if labels:
                t["labels"] = sorted(set(t.get("labels") or []) | set(labels))
            t["ssh_port"] = int(ssh_port)
            t["ssh_user"] = ssh_user
            save_targets(targets)
            return t
    entry = {
        "id": target_id or "manual-" + host,
        "host": host,
        "port": 7788,
        "ssh_port": int(ssh_port),
        "ssh_user": ssh_user,
        "labels": sorted(set(labels or [])),
        "caps": {},
        "caps_override": {},
        "model": "",
        "build": {},
        "source": "explicit",
        "last_seen": 0,
    }
    return upsert_target(entry, source="explicit")


def update_target(key, labels=None, ssh_port=None, ssh_user=None,
                  caps_override=None):
    targets = load_targets()
    for t in targets:
        if target_key(t) == key or t.get("host") == key:
            if labels:
                t["labels"] = sorted(set(t.get("labels") or []) | set(labels))
            if ssh_port is not None:
                t["ssh_port"] = int(ssh_port)
            if ssh_user:
                t["ssh_user"] = ssh_user
            if caps_override:
                t["caps_override"] = {
                    **(t.get("caps_override") or {}),
                    **_norm_caps(caps_override)}
                t["caps"] = {**(t.get("caps") or {}),
                             **_norm_caps(caps_override)}
            save_targets(targets)
            return t
    raise DevError(f"no such target: {key}")


def remove_target(key):
    targets = load_targets()
    kept = [t for t in targets
            if target_key(t) != key and t.get("host") != key]
    if len(kept) == len(targets):
        raise DevError(f"no such target: {key}")
    save_targets(kept)


def find_target(key):
    for t in load_targets():
        if target_key(t) == key or t.get("host") == key:
            return t
    return None


def select_targets(ids=None, all_targets=False):
    if all_targets:
        return load_targets()
    out = []
    for key in ids or []:
        t = find_target(key)
        if not t:
            raise DevError(f"no such target: {key}")
        out.append(t)
    return out


def resolve_host(host):
    if host and host != "last":
        return host
    targets = load_targets()
    if not targets:
        raise DevError("no discovered target; run 'playos-dev discover'")
    newest = max(targets, key=lambda t: t.get("last_seen", 0))
    return newest["host"]


def discover_targets(timeout=3.0):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", 7789))
        sock.settimeout(0.5)
        found = []
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            try:
                msg = json.loads(data.decode())
            except ValueError:
                continue
            if msg.get("v") != 1 or msg.get("device") != "PlayOS":
                continue
            entry = {
                "id": msg.get("id", ""),
                "host": msg.get("ip") or addr[0],
                "port": int(msg.get("port", 7788)),
                "model": msg.get("model", ""),
                "build": msg.get("build", {}),
                "caps": _norm_caps(msg.get("caps")),
                "ifname": msg.get("ifname", ""),
                "last_seen": time.time(),
            }
            found = [t for t in found if t["host"] != entry["host"]]
            found.append(entry)
    finally:
        sock.close()

    stored = []
    for entry in found:
        stored.append(upsert_target(entry, source="beacon"))
    return stored


class DeviceLock:
    """Exclusive per-device suite lock, released by the kernel on process exit."""

    def __init__(self, device_id, run_id="", host=""):
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", device_id)
        self.path = os.path.join(config_dir(), "locks", safe + ".lock")
        self.device_id = device_id
        self.run_id = run_id
        self.host = host
        self.fd = None

    def _holder(self):
        try:
            with open(self.path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def acquire(self, wait=0.0):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o644)
        deadline = time.time() + max(0.0, float(wait or 0))
        while True:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() >= deadline:
                    holder = self._holder()
                    os.close(self.fd)
                    self.fd = None
                    raise DevError(
                        "device_busy: " + json.dumps(holder, separators=(",", ":")))
                time.sleep(0.5)
        os.ftruncate(self.fd, 0)
        os.write(self.fd, json.dumps({
            "pid": os.getpid(), "run": self.run_id, "host": self.host,
            "started": time.time(),
        }).encode() + b"\n")
        return self

    def release(self):
        if self.fd is not None:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_UN)
            finally:
                os.close(self.fd)
                self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.release()


def resolve_suite(name):
    candidates = []
    if os.path.isfile(name):
        candidates.append(name)
    else:
        base = name if name.endswith(".json") else name + ".json"
        candidates.append(os.path.join("suites", base))
        candidates.append(os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "suites", base))
    for path in candidates:
        if os.path.isfile(path):
            with open(path) as f:
                return json.load(f), path
    raise DevError(f"suite not found: {name}")


def redact(value):
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if str(k).lower() in REDACT_KEYS:
                out[k] = "<redacted>"
            else:
                out[k] = redact(v)
        return out
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str) and "/run/playos/devd.token" in value:
        return "<redacted>"
    return value


def _timeout_call(cli, timeout_ms, fn):
    sock = getattr(cli, "sock", None)
    if sock is None:
        return fn()
    old = sock.gettimeout()
    sock.settimeout(max(0.001, timeout_ms / 1000.0))
    try:
        return fn()
    finally:
        sock.settimeout(old)


def _elf_interp(path):
    with open(path, "rb") as f:
        ident = f.read(64)
    if len(ident) < 64 or ident[:4] != b"\x7fELF":
        raise DevError(f"not an ELF binary: {path}")
    if ident[4] != 2 or ident[5] != 1:
        raise DevError(f"not a little-endian ELF64 binary: {path}")
    e_phoff = int.from_bytes(ident[32:40], "little")
    e_phentsize = int.from_bytes(ident[54:56], "little")
    e_phnum = int.from_bytes(ident[56:58], "little")
    with open(path, "rb") as f:
        f.seek(e_phoff)
        for _ in range(e_phnum):
            ph = f.read(e_phentsize)
            if len(ph) < 56:
                break
            p_type = int.from_bytes(ph[0:4], "little")
            if p_type == 3:  # PT_INTERP
                p_offset = int.from_bytes(ph[8:16], "little")
                p_filesz = int.from_bytes(ph[32:40], "little")
                f.seek(p_offset)
                return f.read(p_filesz).rstrip(b"\x00").decode(errors="replace")
    return ""


def check_musl(path):
    interp = _elf_interp(path)
    if "ld-musl" not in interp:
        raise DevError(f"{path}: interpreter {interp!r} is not musl")
    return interp


def deploy_all(cli, from_dir=None, restart=True, assets=None, refdistro=None):
    refdistro = refdistro or default_refdistro()
    from_dir = from_dir or os.path.join(
        refdistro, "output", "ally", "target", "usr", "bin")
    services = [
        ("compositor", os.path.join(from_dir, "playos-compositor")),
        ("shell", os.path.join(from_dir, "playos-shell")),
        ("overlay", os.path.join(from_dir, "playos-overlay")),
    ]
    for _svc, path in services:
        if not os.path.isfile(path):
            raise DevError(f"missing binary: {path}")
        check_musl(path)

    results = []
    for svc, path in services:
        pushed = cli.push(path, "binary", name=os.path.basename(path))
        args = {"service": svc, "binary": pushed["path"], "restart": restart}
        if svc == "shell" and assets:
            args["assets"] = assets
        results.append({"service": svc,
                        "result": cli.request("hotswap", args)})
    return {"services": results}


def _caps_has(target, name):
    target = target or {}
    return bool((target.get("caps") or {}).get(name)) or \
        name in (target.get("labels") or [])


def _step_name(op, step):
    if op == "screenshot":
        return "screenshot:" + str(step.get("name") or "")
    if op in ("expect_game", "expect_display", "expect_log"):
        return op + ":" + str(step.get("id") or step.get("mode") or step.get("grep", ""))
    return op


def _do_step(cli, step, outdir, state):
    """One attempt of one suite step; returns (name, passed, detail, artifact)."""
    op = step.get("op")
    artifact = None
    if op == "attach":
        r = cli.request("input_attach")
        return ("attach", bool(r.get("gamepad") or r.get("keyboard")), r, None)
    if op == "destroy":
        cli.request("input_destroy")
        return ("destroy", True, None, None)
    if op == "restart_shell":
        r = cli.request("restart", {"service": "shell"})
        time.sleep(step.get("settle_ms", 1500) / 1000.0)
        return ("restart_shell", r.get("new_pid", 0) > 0, r, None)
    if op == "seq":
        r = cli.request("input_seq", {"steps": step.get("steps", [])})
        time.sleep(step.get("settle_ms", 300) / 1000.0)
        return ("seq", bool(r.get("ok")), r, None)
    if op == "wait":
        time.sleep(step.get("ms", 0) / 1000.0)
        return ("wait", True, None, None)
    if op == "launch":
        r = cli.request("games_launch", {"id": step["id"]})
        return ("launch", bool(r.get("launched")), r, None)
    if op == "terminate":
        r = cli.request("games_terminate")
        return ("terminate", bool(r.get("terminated")), r, None)
    if op == "expect_game":
        r = cli.request("games")
        game = next((g for g in r.get("games", [])
                     if g.get("id") == step.get("id")), None)
        passed = game is not None and \
            game.get("running") == step.get("running", True)
        return (f"expect_game:{step.get('id')}", passed, game, None)
    if op == "expect_display":
        r = cli.request("display")
        return (f"expect_display:{step.get('mode')}",
                r.get("mode") == step.get("mode"), r, None)
    if op == "expect_log":
        r = cli.request("logs", {
            "source": step.get("source", "shell"), "mode": "tail",
            "lines": step.get("lines", 200),
            "grep": step.get("grep", ""),
            "level": step.get("level", "")})
        return (f"expect_log:{step.get('grep', '')}", bool(r.get("lines")), r, None)
    if op == "screenshot":
        state["shot"] += 1
        name = step.get("name") or f"shot-{state['shot']}"
        r = cli.request("screenshot", {"timeout_ms": 5000})
        dest = os.path.join(outdir, "screenshots", name + ".png")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        cli.download(r["path"], dest)
        rel = os.path.relpath(dest, outdir)
        return (f"screenshot:{name}", True, {"path": rel}, rel)
    if op == "bench":
        r = cli.request("bench", {"duration_ms": int(step.get("ms", 2000))})
        passed = r.get("fps_avg", 0) >= step.get("min_fps", 0)
        return ("bench", passed, r, None)
    return (f"unknown:{op}", False, {"error": "unknown step"}, None)


def run_suite(cli, suite, report_path=None, target=None, target_dir=None):
    """Run a JSON suite on one connected device; returns (ok, report)."""
    target = target or {"id": getattr(cli.t, "host", "device"),
                        "host": getattr(cli.t, "host", "device")}
    target_id = target.get("id") or target.get("host", "device")
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    outdir = target_dir or os.path.join("output", "tests", stamp, target_id)
    os.makedirs(outdir, exist_ok=True)
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    results = []
    artifacts = []
    ok = True
    state = {"shot": 0}

    for step in suite.get("steps", []):
        op = step.get("op")
        name = _step_name(op, step)
        missing = [r for r in (step.get("requires") or [])
                   if not _caps_has(target, r)]
        if missing:
            results.append({"name": name, "ok": True, "status": "skipped",
                            "reason": "missing_cap:" + missing[0],
                            "attempts": 0, "ms": 0, "detail": {}})
            continue

        retries = int(step.get("retries", 0) or 0)
        timeout_ms = int(step.get("timeout_ms", DEFAULT_STEP_TIMEOUT_MS))
        attempts = 0
        passed = False
        detail = None
        artifact = None
        reason = None
        fatal = False
        t0 = time.time()
        while attempts <= retries:
            attempts += 1
            try:
                name, passed, detail, artifact = _timeout_call(
                    cli, timeout_ms, lambda: _do_step(cli, step, outdir, state))
            except socket.timeout:
                passed, detail, reason, fatal = False, {"error": "timeout"}, "timeout", True
            except OSError as e:
                passed, detail, reason, fatal = False, {"error": str(e)}, str(e), True
            except DevError as e:
                passed, detail, reason = False, {"error": str(e)}, str(e)
            if passed or fatal:
                break
            if attempts <= retries:
                time.sleep(0.25 * attempts)
        ms = int((time.time() - t0) * 1000)
        entry = {
            "name": name,
            "ok": passed,
            "status": "passed" if passed else "failed",
            "attempts": attempts,
            "ms": ms,
            "detail": redact(detail) if detail is not None else {},
        }
        if reason and not passed:
            entry["reason"] = reason
        if step.get("optional") and not passed:
            entry["optional"] = True
        elif not passed:
            ok = False
        results.append(entry)
        if artifact:
            artifacts.append(artifact)
        if fatal:
            break

    if not ok:
        try:
            cli.request("input_destroy")
        except DevError:
            pass

    finished = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    report = {
        "suite": suite.get("name", "suite"),
        "target": target_id,
        "id": target_id,
        "host": target.get("host", ""),
        "build": target.get("build", {}),
        "labels": target.get("labels", []),
        "caps": target.get("caps", {}),
        "started": started,
        "finished": finished,
        "ok": ok,
        "status": "passed" if ok else "failed",
        "steps": results,
        "artifacts": artifacts,
    }
    path = report_path or os.path.join(outdir, "report.json")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w") as f:
        json.dump(report, f, indent=2)
        f.write("\n")
    report["report"] = path
    return ok, report


def _iso_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _error_report(target, suite, status, reason):
    tid = target.get("id") or "manual-" + target.get("host", "device")
    return {
        "id": tid, "target": tid, "host": target.get("host", ""),
        "suite": suite.get("name", "suite"),
        "build": target.get("build", {}),
        "labels": target.get("labels", []),
        "caps": target.get("caps", {}),
        "started": _iso_now(), "finished": _iso_now(),
        "ok": False, "status": status, "reason": reason,
        "steps": [], "artifacts": [], "report": None,
    }


def _run_target(target, suite, run_id, root, args):
    tid = target.get("id") or "manual-" + target.get("host", "device")
    tdir = os.path.join(root, "targets", tid)
    lock = DeviceLock(tid, run_id, target.get("host", ""))
    try:
        lock.acquire(getattr(args, "wait_lock", 0) or 0)
    except DevError as e:
        return _error_report(target, suite, "busy", str(e))

    tr = cli = None
    try:
        tr, cli = _target_client(target, args)
        ok, report = run_suite(cli, suite, target=target, target_dir=tdir)
        report["status"] = "passed" if ok else "failed"
        return report
    except (DevError, OSError, subprocess.CalledProcessError) as e:
        return _error_report(target, suite, "error", str(e))
    finally:
        if cli:
            try:
                cli.file.close()
            except OSError:
                pass
        if tr:
            tr.close()
        lock.release()


def execute_tests(args, suite, targets, report_path=None, quiet=False):
    """Run a suite across targets; returns (exit_code, aggregate_report)."""
    run_id = time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + \
        os.urandom(2).hex()
    root = os.path.join("output", "tests", run_id)
    os.makedirs(root, exist_ok=True)
    started = _iso_now()
    jobs = int(getattr(args, "jobs", 0) or 0) or min(4, max(1, len(targets)))
    results = {}

    if len(targets) == 1:
        r = _run_target(targets[0], suite, run_id, root, args)
        results[r["id"]] = r
    else:
        with ThreadPoolExecutor(max_workers=jobs) as ex:
            futures = {ex.submit(_run_target, t, suite, run_id, root, args): t
                       for t in targets}
            for f in as_completed(futures):
                r = f.result()
                results[r["id"]] = r
                if getattr(args, "fail_fast", False) and not r["ok"]:
                    for g in futures:
                        g.cancel()
        for t in targets:
            tid = t.get("id") or "manual-" + t.get("host", "device")
            if tid not in results:
                results[tid] = _error_report(t, suite, "skipped", "fail_fast")

    ordered = {tid: results[tid] for tid in sorted(results)}
    ok = bool(ordered) and all(
        r.get("ok") or r.get("status") == "skipped" for r in ordered.values())
    aggregate = {
        "schema": 1,
        "run": run_id,
        "started": started,
        "finished": _iso_now(),
        "ok": ok,
        "jobs": jobs,
        "targets": ordered,
    }
    root_report = os.path.join(root, "report.json")
    with open(root_report, "w") as f:
        json.dump(aggregate, f, indent=2)
        f.write("\n")
    if report_path:
        os.makedirs(os.path.dirname(os.path.abspath(report_path)), exist_ok=True)
        with open(report_path, "w") as f:
            json.dump(aggregate, f, indent=2)
            f.write("\n")
    aggregate["report"] = root_report
    return (0 if ok else 1), aggregate


def cmd_test(args):
    suite, _path = resolve_suite(args.suite)
    if args.all:
        targets = select_targets(all_targets=True)
    elif args.target:
        targets = select_targets(args.target)
    else:
        host = resolve_host(args.host)
        target = find_target(host)
        if not target:
            target = {
                "id": "manual-" + host, "host": host, "port": args.port,
                "ssh_port": getattr(args, "ssh_port", 22),
                "ssh_user": args.ssh_user, "labels": [], "caps": {},
                "build": {}, "source": "explicit",
            }
        targets = [target]

    if not targets:
        print("playos-dev: no targets registered; run 'playos-dev targets --refresh'",
              file=sys.stderr)
        return 2
    code, report = execute_tests(args, suite, targets, args.report)
    print(json.dumps(report, indent=2))
    return code


def _fmt_last_seen(ts):
    if not ts:
        return "-"
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(ts)))
    except (TypeError, ValueError, OverflowError):
        return "-"


def cmd_targets(args):
    sub = getattr(args, "targets_cmd", None)
    if sub == "add":
        add_explicit(args.host, args.id, args.label,
                     args.ssh_port, args.ssh_user)
    elif sub == "remove":
        remove_target(args.key)
    elif sub == "set":
        caps = {}
        for item in args.cap or []:
            if "=" not in item:
                raise DevError("--cap needs name=0|1")
            k, v = item.split("=", 1)
            caps[k] = v not in ("0", "false", "no")
        update_target(args.key, args.label, args.ssh_port, args.ssh_user, caps)

    if args.refresh or sub == "add":
        discover_targets()

    targets = load_targets()
    if args.json:
        print(json.dumps({"schema": TARGETS_SCHEMA, "targets": targets},
                         indent=2))
        return 0
    if not targets:
        print("playos-dev: no targets; run 'playos-dev targets --refresh'",
              file=sys.stderr)
        return 1
    print(f"{'ID':22} {'HOST':16} {'MODEL':20} {'LABELS':18} CAPS")
    for t in sorted(targets, key=lambda x: target_key(x)):
        caps = ",".join(sorted(k for k, v in (t.get("caps") or {}).items() if v))
        labels = ",".join(t.get("labels") or [])
        print(f"{target_key(t):22} {t.get('host', ''):16} "
              f"{(t.get('model') or '-')[:20]:20} {labels[:18]:18} {caps}")
    return 0


def build_update_bundle(squashfs, version=None, refdistro=None, out=None,
                        boot=None, with_boot=True):
    """Build a dev-signed .playosb with the refdistro script.

    With a boot payload the bundle is v2 (rootfs + boot); otherwise v1.
    When `boot` is None and `with_boot`, the installed-path kernel beside the
    squashfs (`bzImage.install`) is used automatically.
    """
    refdistro = refdistro or default_refdistro()
    version = version or time.strftime("dev-%Y%m%d-%H%M", time.gmtime())
    squashfs = squashfs or os.path.join(
        refdistro, "output", "ally", "images", "rootfs.squashfs")
    script = os.path.join(refdistro, "scripts", "create-update-bundle.sh")
    out = out or os.path.join(refdistro, "output", "images",
                              f"playos-{version}.playosb")
    if not os.path.isfile(script):
        raise DevError(f"bundle script not found: {script}")
    if not os.path.isfile(squashfs):
        raise DevError(f"squashfs not found: {squashfs} (build the image first)")
    if boot is None and with_boot:
        candidate = os.path.join(os.path.dirname(squashfs), "bzImage.install")
        if os.path.isfile(candidate):
            boot = candidate
    os.makedirs(os.path.dirname(out), exist_ok=True)
    cmd = ["bash", script, squashfs, version, out]
    if boot:
        cmd.append(boot)
    subprocess.run(cmd, check=True)
    return out, version


def wait_for_reboot(args, timeout=180.0):
    """Poll doctor until the device answers again after a reboot."""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        time.sleep(3)
        tr = cli = None
        try:
            tr, cli = _connect(args)
            return cli.request("doctor")
        except Exception as e:  # noqa: BLE001 - transport errors are expected
            last = e
        finally:
            if cli:
                try:
                    cli.file.close()
                except OSError:
                    pass
            if tr:
                tr.close()
    raise DevError(f"device did not come back within {timeout:.0f}s: {last}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="playos-dev")
    p.add_argument("--host", help="Ally IP (default: SSH tunnel target)")
    p.add_argument("--direct", action="store_true", help="connect to host:port directly")
    p.add_argument("--port", type=int, default=7788)
    p.add_argument("--ssh-user", default="root")
    p.add_argument("--ssh-port", type=int, default=22)
    p.add_argument("--ssh-known-hosts", help="known_hosts file for the tunnel/token")
    p.add_argument("--ssh-option", action="append", default=[],
                   help="extra -o option for ssh (repeatable)")
    p.add_argument("--token", help="devd token (otherwise fetched over SSH)")
    p.add_argument("--token-file")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor")
    sub.add_parser("status")

    ptg = sub.add_parser("targets")
    ptg.add_argument("--refresh", action="store_true")
    ptg.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    tsub = ptg.add_subparsers(dest="targets_cmd")
    tadd = tsub.add_parser("add")
    tadd.add_argument("--host", required=True)
    tadd.add_argument("--id")
    tadd.add_argument("--label", action="append", default=[])
    tadd.add_argument("--ssh-port", type=int, default=22)
    tadd.add_argument("--ssh-user", default="root")
    trem = tsub.add_parser("remove")
    trem.add_argument("key")
    tset = tsub.add_parser("set")
    tset.add_argument("key")
    tset.add_argument("--label", action="append", default=[])
    tset.add_argument("--ssh-port", type=int)
    tset.add_argument("--ssh-user")
    tset.add_argument("--cap", action="append", default=[])

    pp = sub.add_parser("push")
    pp.add_argument("file")
    pp.add_argument("--kind", choices=["binary", "assets_tar", "update_bundle"],
                    default="binary")
    pp.add_argument("--name")
    pp.add_argument("--raw", action="store_true")
    pp.add_argument("--resume-id")

    ph = sub.add_parser("hotswap")
    ph.add_argument("--binary", required=True)
    ph.add_argument("--assets")
    ph.add_argument("--no-restart", action="store_true")

    pd = sub.add_parser("deploy")
    pd.add_argument("binary", nargs="?")
    pd.add_argument("--all", action="store_true")
    pd.add_argument("--from", dest="from_dir")
    pd.add_argument("--assets")
    pd.add_argument("--no-restart", action="store_true")

    ps = sub.add_parser("shot")
    ps.add_argument("--out")
    ps.add_argument("--burst", type=int, default=1)
    ps.add_argument("--interval", type=int, default=0)
    ps.add_argument("--region", help="x,y,w,h")
    ps.add_argument("--baseline")
    ps.add_argument("--diff", action="store_true")
    ps.add_argument("--tolerance", type=int, default=0)

    pl = sub.add_parser("logs")
    pl.add_argument("source", choices=["shell", "compositor", "init", "devd", "boot"])
    pl.add_argument("-f", "--follow", action="store_true")
    pl.add_argument("--lines", type=int, default=50)
    pl.add_argument("--level")
    pl.add_argument("--grep")
    pl.add_argument("--since-boot", action="store_true")

    pr = sub.add_parser("restart")
    pr.add_argument("service", choices=["shell", "overlay"])

    pdisp = sub.add_parser("display")
    pdisp.add_argument("mode", nargs="?", choices=["mirror", "external"])

    pwifi = sub.add_parser("wifi")
    pwifi.add_argument("action", nargs="?", choices=["status", "saved", "forget"],
                       default="status")
    pwifi.add_argument("ssid", nargs="?")

    ptime = sub.add_parser("time")
    ptime.add_argument("action", nargs="?", choices=["status", "sync", "set"],
                       default="status")
    ptime.add_argument("epoch", nargs="?", type=int)

    pcfg = sub.add_parser("config")
    pcfg.add_argument("action", nargs="?", choices=["get", "set"], default="get")
    pcfg.add_argument("key", nargs="?")
    pcfg.add_argument("value", nargs="?")

    pg = sub.add_parser("games")
    pg.add_argument("action", nargs="?",
                    choices=["list", "launch", "terminate"], default="list")
    pg.add_argument("id", nargs="?")

    psl = sub.add_parser("slots")
    psl.add_argument("action", nargs="?", choices=["show", "rollback"],
                     default="show")

    prb = sub.add_parser("rollback")
    prb.add_argument("--service", choices=["shell", "compositor", "overlay"],
                     default="shell")
    sub.add_parser("discover")
    sub.add_parser("crashes")
    sub.add_parser("perf")

    pst = sub.add_parser("stream")
    pst.add_argument("--seconds", type=int, default=5)
    pst.add_argument("--fps", type=int, default=2)
    pst.add_argument("--out", default="output/tests/stream")

    pin = sub.add_parser("input")
    pin.add_argument("action", choices=["attach", "destroy", "button", "axis", "key"])
    pin.add_argument("code", nargs="?")
    pin.add_argument("value", nargs="?", type=int)
    pin.add_argument("--hold-ms", type=int, default=0)
    pin.add_argument("--kind", choices=["gamepad", "keyboard"], default="gamepad")

    pseq = sub.add_parser("seq")
    pseq.add_argument("file")

    pt = sub.add_parser("test")
    pt.add_argument("--suite", required=True)
    pt.add_argument("--report")
    pt.add_argument("--target", action="append")
    pt.add_argument("--all", action="store_true")
    pt.add_argument("--jobs", type=int, default=0)
    pt.add_argument("--fail-fast", action="store_true")
    pt.add_argument("--wait-lock", type=float, default=0)
    pb = sub.add_parser("bench")
    pb.add_argument("seconds", type=float, default=2.0, nargs="?")

    pu = sub.add_parser("update")
    pu.add_argument("bundle", nargs="?")
    pu.add_argument("--from-squashfs", nargs="?", const="__default__")
    pu.add_argument("--version")
    pu.add_argument("--refdistro")
    pu.add_argument("--out")
    pu.add_argument("--boot", help="installed-path kernel payload (v2)")
    pu.add_argument("--no-boot", action="store_true",
                    help="force a v1 rootfs-only bundle")
    pu.add_argument("--raw", action="store_true")
    pu.add_argument("--resume-id")
    pu.add_argument("--dry-run", action="store_true")
    pu.add_argument("--reboot", action="store_true")

    sub.add_parser("mcp")

    args = p.parse_args(argv)

    if args.cmd == "mcp":
        from playos_dev_mcp import serve
        return serve(args)

    # Registry and suite runs are host-only: no single bound transport.
    if args.cmd == "targets":
        return cmd_targets(args)
    if args.cmd == "test":
        return cmd_test(args)

    # Discovery is host-only: listen for beacons, then cache.
    if args.cmd == "discover":
        targets = discover_targets()
        if args.json:
            print(json.dumps({"targets": targets}, indent=2))
        elif not targets:
            print("playos-dev: no beacons heard", file=sys.stderr)
            return 1
        else:
            for t in targets:
                print(f"{target_key(t)}  {t['host']}:{t['port']}  "
                      f"{t['model']}  {t['build'].get('version', '')}")
        return 0

    # Dry-run is host-only: build/print without opening a transport.
    if args.cmd == "update" and args.dry_run:
        bundle = args.bundle
        version = args.version
        if args.from_squashfs is not None:
            squashfs = None if args.from_squashfs == "__default__" else args.from_squashfs
            bundle, version = build_update_bundle(
                squashfs, version, args.refdistro, args.out,
                boot=args.boot, with_boot=not args.no_boot)
        if not bundle:
            print("playos-dev: update needs a bundle or --from-squashfs", file=sys.stderr)
            return 1
        r = {"bundle": bundle, "version": version, "dry_run": True,
             "size": os.path.getsize(bundle) if os.path.isfile(bundle) else 0}
        if args.json:
            print(json.dumps(r, indent=2))
        else:
            print(f"would upload {r['bundle']} ({r['size']} bytes)")
        return 0

    tr = cli = None
    try:
        tr, cli = _connect(args)
        if args.cmd == "doctor":
            r = cli.request("doctor")
        elif args.cmd == "status":
            r = cli.request("status")
        elif args.cmd == "push":
            r = cli.push(args.file, args.kind, args.name, raw=args.raw,
                         resume_id=args.resume_id)
        elif args.cmd == "hotswap":
            r = cli.request("hotswap", {
                "binary": args.binary, "assets": args.assets,
                "restart": not args.no_restart})
        elif args.cmd == "deploy" and args.all:
            r = deploy_all(cli, args.from_dir, not args.no_restart,
                           args.assets)
        elif args.cmd == "deploy":
            if not args.binary:
                raise DevError("deploy needs a binary or --all")
            b = cli.push(args.binary, "binary")
            a = None
            if args.assets:
                with tempfile.NamedTemporaryFile(suffix=".tar", delete=False) as tmp:
                    tar_path = tmp.name
                try:
                    _make_ustar(args.assets, tar_path)
                    a = cli.push(tar_path, "assets_tar", name="assets.tar")
                finally:
                    os.unlink(tar_path)
            r = cli.request("hotswap", {
                "binary": b["path"], "assets": a["path"] if a else None,
                "restart": not args.no_restart})
        elif args.cmd == "shot":
            burst = max(1, min(args.burst, 20))
            req = {"burst": burst, "interval_ms": max(0, args.interval)}
            r = cli.request("screenshot", req)
            shots = r.get("shots") or [r]
            base_out = args.out
            stamp = int(time.time())
            saved = []
            for i, shot in enumerate(shots):
                if base_out and burst == 1:
                    dest = base_out
                elif base_out:
                    dest = f"{base_out}-{i + 1}.png"
                else:
                    dest = f"/tmp/playos-shot-{stamp}-{i + 1}.png"
                tmp = dest + ".full.png"
                cli.download(shot["path"], tmp)
                if args.region:
                    import pngutil
                    box = tuple(int(v) for v in args.region.split(","))
                    if len(box) != 4:
                        raise DevError("--region needs x,y,w,h")
                    w, h, px = pngutil.read_png(tmp)
                    cw, ch, cp = pngutil.crop(px, w, h, box)
                    pngutil.write_png(dest, cw, ch, cp)
                    os.unlink(tmp)
                else:
                    os.replace(tmp, dest)
                entry = {"path": dest, "size": os.path.getsize(dest),
                         "sha256": _sha256_file(dest)}
                if args.region:
                    entry["region"] = args.region
                if args.baseline:
                    import pngutil
                    base_dir = os.path.join(config_dir(), "baselines")
                    os.makedirs(base_dir, exist_ok=True)
                    base_path = os.path.join(base_dir, args.baseline + ".png")
                    if not os.path.isfile(base_path):
                        import shutil
                        shutil.copyfile(dest, base_path)
                        entry["baseline"] = "created"
                    else:
                        if entry["sha256"] == _sha256_file(base_path):
                            entry["baseline"] = "equal"
                        else:
                            bw, bh, bpx = pngutil.read_png(base_path)
                            dw, dh, dpx = pngutil.read_png(dest)
                            if (bw, bh) != (dw, dh):
                                entry["baseline"] = "different-size"
                            else:
                                changed, diffpx = pngutil.diff(
                                    bpx, dpx, args.tolerance)
                                entry["baseline"] = "different"
                                entry["changed_pixels"] = changed
                                if args.diff:
                                    diff_path = dest + ".diff.png"
                                    pngutil.write_png(diff_path, dw, dh, diffpx)
                                    entry["diff"] = diff_path
                saved.append(entry)
            r = {"shots": saved}
            if burst == 1:
                r.update(saved[0])
            r["saved_to"] = saved[0]["path"] if saved else None
        elif args.cmd == "logs":
            if args.follow:
                cli.logs_follow(args.source, args.lines, args.level, args.grep,
                                args.since_boot)
                return 0
            largs = {"source": args.source, "mode": "tail", "lines": args.lines}
            if args.level:
                largs["level"] = args.level
            if args.grep:
                largs["grep"] = args.grep
            if args.since_boot:
                largs["since_boot"] = True
            r = cli.request("logs", largs)
        elif args.cmd == "display":
            r = (cli.request("display_set", {"mode": args.mode})
                 if args.mode else cli.request("display"))
        elif args.cmd == "config":
            if args.action == "set":
                if not args.key or args.value is None:
                    raise DevError("config set needs key and value")
                r = cli.request("config_set",
                                {"key": args.key, "value": args.value})
            else:
                r = cli.request("config")
        elif args.cmd == "games":
            if args.action == "launch":
                if not args.id:
                    raise DevError("games launch needs an id")
                r = cli.request("games_launch", {"id": args.id})
            elif args.action == "terminate":
                r = cli.request("games_terminate")
            else:
                r = cli.request("games")
        elif args.cmd == "slots":
            r = cli.request("slots_rollback" if args.action == "rollback"
                            else "slots")
        elif args.cmd == "restart":
            r = cli.request("restart", {"service": args.service})
        elif args.cmd == "rollback":
            r = cli.request("rollback", {"service": args.service,
                                         "restart": True})
        elif args.cmd == "discover":
            r = {"targets": discover_targets()}
        elif args.cmd == "crashes":
            r = cli.request("crashes", {})
        elif args.cmd == "wifi":
            if args.action == "forget":
                if not args.ssid:
                    raise DevError("wifi forget needs an SSID")
                r = cli.request("wifi", {"action": "forget", "ssid": args.ssid})
            elif args.action == "saved":
                r = cli.request("wifi", {"action": "saved"})
            else:
                r = cli.request("wifi", {"action": "status"})
        elif args.cmd == "time":
            if args.action == "sync":
                # Arming is instant; the exchange takes a few seconds. Poll the
                # status until the round finishes instead of printing the state
                # from before it started.
                r = cli.request("time_sync", {})
                deadline = time.time() + 12.0
                while r.get("pending") and time.time() < deadline:
                    time.sleep(0.5)
                    r = cli.request("time", {})
            elif args.action == "set":
                if not args.epoch:
                    raise DevError("time set needs an epoch (seconds since 1970)")
                r = cli.request("time_set", {"epoch": args.epoch})
            else:
                r = cli.request("time", {})
        elif args.cmd == "perf":
            r = cli.request("perf", {})
        elif args.cmd == "stream":
            r = cli.screen_stream(args.seconds, args.fps, args.out)
        elif args.cmd == "input":
            if args.action == "attach":
                r = cli.request("input_attach")
            elif args.action == "destroy":
                r = cli.request("input_destroy")
            else:
                if not args.code:
                    raise DevError("input needs a code")
                event = "axis" if args.action == "axis" else (
                    "key" if args.action == "key" else "button")
                kind = "keyboard" if args.action == "key" else args.kind
                r = cli.request("input", {
                    "kind": kind, "event": event, "code": args.code,
                    "value": args.value if args.value is not None else 1,
                    "hold_ms": args.hold_ms})
        elif args.cmd == "seq":
            with open(args.file) as f:
                seq = json.load(f)
            r = cli.request("input_seq", {"steps": seq.get("steps", seq)})
        elif args.cmd == "bench":
            r = cli.request("bench", {"duration_ms": int(args.seconds * 1000)})
        elif args.cmd == "update":
            bundle = args.bundle
            version = args.version
            if args.from_squashfs is not None:
                squashfs = None if args.from_squashfs == "__default__" else args.from_squashfs
                bundle, version = build_update_bundle(
                    squashfs, version, args.refdistro, args.out,
                    boot=args.boot, with_boot=not args.no_boot)
            if not bundle:
                raise DevError("update needs a bundle or --from-squashfs")
            if not os.path.isfile(bundle):
                raise DevError(f"bundle not found: {bundle}")
            if args.dry_run:
                r = {"bundle": bundle, "version": version, "dry_run": True,
                     "size": os.path.getsize(bundle)}
            else:
                up = cli.push(bundle, "update_bundle", raw=args.raw,
                              resume_id=args.resume_id)
                r = cli.request("update", {"path": up["path"]})
                r["uploaded"] = up
                if args.reboot and r.get("accepted"):
                    try:
                        r["reboot"] = cli.request("reboot")
                    except DevError:
                        r["reboot"] = {"reboot": "requested"}
                    # The socket is gone; the finally block closes it safely.
                    r["doctor"] = wait_for_reboot(args)
        else:
            raise DevError("unknown command")

        if args.json:
            print(json.dumps(r, indent=2))
        else:
            if args.cmd == "logs":
                for line in r.get("lines", []):
                    print(line)
            elif args.cmd == "update" and not args.json:
                if r.get("dry_run"):
                    print(f"would upload {r['bundle']} ({r['size']} bytes)")
                else:
                    print(f"update applied: active_slot={r.get('active_slot')} "
                          f"version={r.get('version')} health={r.get('health')}")
                    if r.get("doctor"):
                        print("device back online")
            else:
                print(json.dumps(r, indent=2))
        return 0
    except (DevError, OSError, subprocess.CalledProcessError) as e:
        print(f"playos-dev: {e}", file=sys.stderr)
        return 1
    finally:
        if cli:
            try:
                cli.file.close()
            except OSError:
                pass
        if tr:
            tr.close()


if __name__ == "__main__":
    sys.exit(main())
