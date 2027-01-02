# SPDX-License-Identifier: MIT
"""Stdlib-only devd transport for device deploy/run/log (Sprint 94).

Mirrors the wire protocol implemented by playos-devd (dev images only) and the
transport used by playos-dev. Runs from the standalone SDK bundle, which does
not ship tools/playos-dev.
"""

import base64
import hashlib
import json
import os
import select
import socket
import subprocess
import time

from .errors import CliError

PROTOCOL = 1
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ConnectTimeout=5"]
DEVICE_EXIT = 1


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _unreachable(message, hint=None):
    return CliError(message, code="device_unreachable", exit_code=DEVICE_EXIT,
                    hint=hint)


class Transport:
    """Owns the devd socket and optionally the SSH tunnel + token."""

    def __init__(self, host=None, *, direct=False, port=7788, token=None,
                 token_file=None, ssh_user="root", ssh_port=22,
                 ssh_known_hosts=None, ssh_options=None, env=None):
        self.host = host
        self.direct = bool(direct)
        self.port = int(port or 7788)
        self.ssh_user = ssh_user or "root"
        self.ssh_port = int(ssh_port or 22)
        self.token = token
        self.token_file = token_file
        self.env = env if env is not None else os.environ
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
            try:
                with open(self.token_file, "r", encoding="utf-8") as f:
                    return f.read().strip()
            except OSError as exc:
                raise _unreachable(f"cannot read token file: {exc}")
        env_token = self.env.get("PLAYOS_DEV_TOKEN")
        if env_token:
            return env_token.strip()
        if not self.host:
            raise _unreachable("--host is required (or pass --token/--direct)")
        try:
            out = subprocess.check_output(
                ["ssh", *self.ssh_opts, "-p", str(self.ssh_port),
                 f"{self.ssh_user}@{self.host}",
                 "cat /run/playos/devd.token"],
                stderr=subprocess.DEVNULL)
        except (OSError, subprocess.CalledProcessError) as exc:
            raise _unreachable(
                f"cannot fetch devd token from {self.host}: {exc}",
                hint="check SSH reachability and that the device runs a dev image",
            )
        token = out.decode().strip()
        if not token:
            raise _unreachable(f"empty devd token from {self.host}")
        return token

    def open(self):
        self.token = self._read_token()
        target_host, target_port = self.host, self.port
        if not self.direct:
            if not self.host:
                raise _unreachable("--host is required without --direct")
            local = _free_port()
            try:
                self.proc = subprocess.Popen(
                    ["ssh", *self.ssh_opts, "-p", str(self.ssh_port), "-N", "-L",
                     f"127.0.0.1:{local}:127.0.0.1:{self.port}",
                     f"{self.ssh_user}@{self.host}"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError as exc:
                raise _unreachable(f"cannot start ssh tunnel: {exc}")
            target_host, target_port = "127.0.0.1", local
            deadline = time.time() + 8
            while time.time() < deadline:
                try:
                    self.sock = socket.create_connection(
                        (target_host, target_port), timeout=1)
                    break
                except OSError:
                    if self.proc.poll() is not None:
                        raise _unreachable("ssh tunnel exited")
                    time.sleep(0.1)
            if not self.sock:
                raise _unreachable("ssh tunnel did not open")
        else:
            host = target_host or "127.0.0.1"
            try:
                self.sock = socket.create_connection((host, target_port),
                                                     timeout=5)
            except OSError as exc:
                raise _unreachable(f"cannot connect to devd at {host}:{target_port}: {exc}")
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
        self.capabilities = []
        self._buf = b""
        self._closed = False

    def close(self):
        self._closed = True

    def _send(self, obj):
        data = json.dumps(obj, separators=(",", ":")).encode() + b"\n"
        try:
            self.sock.sendall(data)
        except OSError as exc:
            raise _unreachable(f"devd connection failed: {exc}")

    def _recv_line(self, timeout=30.0):
        deadline = time.time() + timeout if timeout else None
        while b"\n" not in self._buf:
            if deadline is not None:
                remaining = deadline - time.time()
                if remaining <= 0:
                    raise socket.timeout("devd response timed out")
                try:
                    ready, _, _ = select.select([self.sock], [], [], remaining)
                except (OSError, ValueError) as exc:
                    raise _unreachable(f"devd connection failed: {exc}")
                if not ready:
                    raise socket.timeout("devd response timed out")
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                raise
            except OSError as exc:
                raise _unreachable(f"devd connection failed: {exc}")
            if not chunk:
                raise _unreachable("devd connection closed")
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        return line

    def _recv(self, timeout=30.0):
        line = self._recv_line(timeout)
        try:
            return json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise CliError(f"invalid devd response: {exc}", code="device_protocol",
                           exit_code=DEVICE_EXIT)

    def hello(self):
        self.rid += 1
        self._send({"v": 1, "id": self.rid, "op": "hello", "args": {
            "protocol": PROTOCOL, "client": "playos-cli/0.1",
            "token": self.t.token}})
        r = self._recv()
        if not r.get("ok"):
            e = r.get("error", {})
            code = e.get("code", "error")
            if code == "unauthorized":
                raise CliError(e.get("message", "unauthorized"),
                               code="device_unauthorized", exit_code=DEVICE_EXIT,
                               hint="the devd token is per-boot; re-run without --token")
            raise CliError(e.get("message", "hello failed"),
                           code="device_unreachable", exit_code=DEVICE_EXIT)
        result = r.get("result", {})
        self.capabilities = list(result.get("capabilities") or [])
        return result

    def require(self, capability):
        if capability not in self.capabilities:
            raise CliError(
                f"device devd does not support {capability} (too old?)",
                code="not_a_dev_device", exit_code=DEVICE_EXIT,
                hint=f"update the dev image so playos-devd advertises {capability}",
            )

    def request(self, op, args=None, timeout=30.0):
        self.rid += 1
        rid = self.rid
        self._send({"v": 1, "id": rid, "op": op, "args": args or {}})
        while True:
            r = self._recv(timeout=timeout)
            if r.get("id") == rid:
                if not r.get("ok"):
                    e = r.get("error", {})
                    raise CliError(e.get("message", f"{op} failed"),
                                   code=e.get("code", "deploy_failed"),
                                   exit_code=DEVICE_EXIT,
                                   extra={"devd_error": e})
                return r.get("result", {})

    def download(self, path, out):
        off = 0
        with open(out, "wb") as f:
            while True:
                r = self.request("download", {
                    "path": path, "offset": off, "length": 65536})
                data = base64.b64decode(r.get("data", ""))
                f.write(data)
                off += len(data)
                if r.get("eof") or not data:
                    break

    def push(self, path, kind, name=None, mode=0o644):
        size = os.path.getsize(path)
        sha = _sha256_file(path)
        name = name or os.path.basename(path)
        begin = self.request("push_begin", {
            "kind": kind, "name": name, "size": size, "sha256": sha,
            "mode": f"{mode:04o}"})
        uid = begin["upload_id"]
        off = 0
        with open(path, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                self.request("push_chunk", {
                    "upload_id": uid, "offset": off,
                    "data": base64.b64encode(chunk).decode("ascii")})
                off += len(chunk)
        return self.request("push_end", {"upload_id": uid})

    def logs_tail(self, game_id, lines=50, level=None, grep=None,
                  since_boot=False):
        args = {"source": "game", "game_id": game_id, "mode": "tail",
                "lines": int(lines)}
        if level:
            args["level"] = level
        if grep:
            args["grep"] = grep
        if since_boot:
            args["since_boot"] = True
        return self.request("logs", args)

    def logs_follow(self, game_id, lines=50, level=None, grep=None,
                    since_boot=False, duration=None, on_line=None,
                    max_lines=None):
        """Follow game logs; stops after `duration` seconds or Ctrl-C.

        Returns the collected lines (bounded by max_lines when set).
        """
        self.rid += 1
        rid = self.rid
        args = {"source": "game", "game_id": game_id, "mode": "follow",
                "lines": int(lines)}
        if level:
            args["level"] = level
        if grep:
            args["grep"] = grep
        if since_boot:
            args["since_boot"] = True
        self._send({"v": 1, "id": rid, "op": "logs", "args": args})
        stream_id = None
        collected = []
        deadline = time.time() + duration if duration else None
        try:
            while True:
                try:
                    if deadline is not None:
                        remaining = deadline - time.time()
                        if remaining <= 0:
                            break
                        r = self._recv(timeout=min(remaining, 1.0))
                    else:
                        r = self._recv(timeout=None)
                except socket.timeout:
                    continue
                if r.get("id") == rid:
                    if not r.get("ok"):
                        e = r.get("error", {})
                        raise CliError(e.get("message", "logs failed"),
                                       code=e.get("code", "logs_failed"),
                                       exit_code=DEVICE_EXIT)
                    stream_id = r.get("result", {}).get("stream_id")
                elif r.get("event") == "log":
                    line = r.get("data", {}).get("line", "")
                    collected.append(line)
                    if max_lines is not None and len(collected) > max_lines:
                        del collected[0:len(collected) - max_lines]
                    if on_line:
                        on_line(line)
                elif r.get("event") == "keepalive":
                    pass
        except (KeyboardInterrupt, socket.timeout):
            pass
        finally:
            if stream_id:
                try:
                    self.request("logs_stop", {"stream_id": stream_id})
                except CliError:
                    pass
        return collected


def connect(*, host=None, direct=False, port=7788, token=None,
            token_file=None, ssh_user="root", ssh_port=22,
            ssh_known_hosts=None, ssh_options=None, env=None):
    """Open a transport, complete hello and return (transport, client)."""
    tr = Transport(host, direct=direct, port=port, token=token,
                   token_file=token_file, ssh_user=ssh_user,
                   ssh_port=ssh_port, ssh_known_hosts=ssh_known_hosts,
                   ssh_options=ssh_options, env=env)
    try:
        tr.open()
        cli = Client(tr)
        cli.hello()
    except Exception:
        tr.close()
        raise
    return tr, cli


def close(transport, client):
    if client:
        try:
            client.close()
        except OSError:
            pass
    if transport:
        transport.close()
