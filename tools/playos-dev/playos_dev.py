#!/usr/bin/env python3
"""
playos-dev — host client for playos-devd (Sprint 30).

Default transport is an SSH tunnel to 127.0.0.1:7788 with the per-boot token
fetched over SSH. No third-party dependencies.

SPDX-License-Identifier: MIT
"""

import argparse
import base64
import hashlib
import json
import os
import socket
import subprocess
import sys
import tarfile
import tempfile
import time

PROTOCOL = 1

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
                 ssh_options=None):
        self.host = host
        self.direct = direct
        self.port = port
        self.ssh_user = ssh_user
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
            ["ssh", *self.ssh_opts, f"{self.ssh_user}@{self.host}",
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
                ["ssh", *self.ssh_opts, "-N", "-L",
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

    def push(self, path, kind, name=None, mode=0o755):
        size = os.path.getsize(path)
        sha = _sha256_file(path)
        name = name or os.path.basename(path)
        begin = self.request("push_begin", {
            "kind": kind, "name": name, "size": size, "sha256": sha,
            "mode": f"{mode:04o}"})
        uid = begin["upload_id"]
        with open(path, "rb") as f:
            off = 0
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                self.request("push_chunk", {
                    "upload_id": uid, "offset": off,
                    "data": base64.b64encode(chunk).decode()})
                off += len(chunk)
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


def _connect(args):
    tr = Transport(args.host, direct=args.direct, port=args.port,
                   token=args.token, token_file=args.token_file,
                   ssh_user=args.ssh_user,
                   ssh_known_hosts=args.ssh_known_hosts,
                   ssh_options=args.ssh_option).open()
    cli = Client(tr)
    cli.hello()
    return tr, cli


def default_refdistro():
    return os.path.abspath(os.path.join(
        os.path.dirname(__file__), "..", "..", "..", "playos-refdistro"))


def build_update_bundle(squashfs, version=None, refdistro=None, out=None):
    """Build a dev-signed .playosb with the refdistro script."""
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
    os.makedirs(os.path.dirname(out), exist_ok=True)
    subprocess.run(["bash", script, squashfs, version, out], check=True)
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
    p.add_argument("--ssh-known-hosts", help="known_hosts file for the tunnel/token")
    p.add_argument("--ssh-option", action="append", default=[],
                   help="extra -o option for ssh (repeatable)")
    p.add_argument("--token", help="devd token (otherwise fetched over SSH)")
    p.add_argument("--token-file")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor")
    sub.add_parser("status")

    pp = sub.add_parser("push")
    pp.add_argument("file")
    pp.add_argument("--kind", choices=["binary", "assets_tar", "update_bundle"],
                    default="binary")
    pp.add_argument("--name")

    ph = sub.add_parser("hotswap")
    ph.add_argument("--binary", required=True)
    ph.add_argument("--assets")
    ph.add_argument("--no-restart", action="store_true")

    pd = sub.add_parser("deploy")
    pd.add_argument("binary")
    pd.add_argument("--assets")
    pd.add_argument("--no-restart", action="store_true")

    ps = sub.add_parser("shot")
    ps.add_argument("--out", required=True)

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

    sub.add_parser("rollback")
    pb = sub.add_parser("bench")
    pb.add_argument("seconds", type=float, default=2.0, nargs="?")

    pu = sub.add_parser("update")
    pu.add_argument("bundle", nargs="?")
    pu.add_argument("--from-squashfs", nargs="?", const="__default__")
    pu.add_argument("--version")
    pu.add_argument("--refdistro")
    pu.add_argument("--out")
    pu.add_argument("--dry-run", action="store_true")
    pu.add_argument("--reboot", action="store_true")

    sub.add_parser("mcp")

    args = p.parse_args(argv)

    if args.cmd == "mcp":
        from playos_dev_mcp import serve
        return serve(args)

    # Dry-run is host-only: build/print without opening a transport.
    if args.cmd == "update" and args.dry_run:
        bundle = args.bundle
        version = args.version
        if args.from_squashfs is not None:
            squashfs = None if args.from_squashfs == "__default__" else args.from_squashfs
            bundle, version = build_update_bundle(
                squashfs, version, args.refdistro, args.out)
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
            r = cli.push(args.file, args.kind, args.name)
        elif args.cmd == "hotswap":
            r = cli.request("hotswap", {
                "binary": args.binary, "assets": args.assets,
                "restart": not args.no_restart})
        elif args.cmd == "deploy":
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
            r = cli.request("screenshot", {})
            if args.out:
                cli.download(r["path"], args.out)
                r["saved_to"] = args.out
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
            r = cli.request("rollback", {"restart": True})
        elif args.cmd == "bench":
            r = cli.request("bench", {"duration_ms": int(args.seconds * 1000)})
        elif args.cmd == "update":
            bundle = args.bundle
            version = args.version
            if args.from_squashfs is not None:
                squashfs = None if args.from_squashfs == "__default__" else args.from_squashfs
                bundle, version = build_update_bundle(
                    squashfs, version, args.refdistro, args.out)
            if not bundle:
                raise DevError("update needs a bundle or --from-squashfs")
            if not os.path.isfile(bundle):
                raise DevError(f"bundle not found: {bundle}")
            if args.dry_run:
                r = {"bundle": bundle, "version": version, "dry_run": True,
                     "size": os.path.getsize(bundle)}
            else:
                up = cli.push(bundle, "update_bundle")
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
