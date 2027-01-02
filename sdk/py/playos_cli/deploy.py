# SPDX-License-Identifier: MIT
"""Device deploy, run and log loop for the `playos` CLI (Sprint 94).

Dev-image only: talks to playos-devd through the stdlib client in device.py.
Project payloads are staged from the device build; `.gpk` packages are verified
with the S93 verifier and extracted before deployment.
"""

import os
import shutil
import stat
import sys
import tarfile
import tempfile
from pathlib import Path

from . import build, device, package, run
from .errors import CliError
from .manifest import read_manifest, validate_manifest
from .sdk_info import api_version_from_header, resolve_sdk_root


def _load_manifest(project, sdk_root):
    manifest, errors = read_manifest(Path(project) / "manifest.json")
    if errors:
        raise CliError("manifest validation failed", code="invalid_manifest",
                       exit_code=1, extra={"errors": errors})
    max_api, _ = api_version_from_header(sdk_root)
    errors = validate_manifest(manifest, root=project,
                               max_api_version=max_api if max_api else 1)
    if errors:
        raise CliError("manifest validation failed", code="invalid_manifest",
                       exit_code=1, extra={"errors": errors})
    return manifest


def make_ustar(src_dir, out_path):
    """Deterministic uncompressed ustar of a payload tree (modes 0644/0755)."""
    src = os.path.abspath(str(src_dir))
    entries = []
    for root, dirs, files in os.walk(src):
        dirs.sort()
        files.sort()
        relroot = os.path.relpath(root, src)
        for name in dirs:
            arc = name if relroot == "." else f"{relroot}/{name}"
            entries.append((arc, os.path.join(root, name), True))
        for name in files:
            arc = name if relroot == "." else f"{relroot}/{name}"
            entries.append((arc, os.path.join(root, name), False))
    entries.sort(key=lambda item: item[0].encode("utf-8"))
    for arc, _full, _is_dir in entries:
        if len(arc.encode("utf-8")) > 255:
            raise CliError(f"payload path too long for devd ustar: {arc}",
                           code="unsafe_path", exit_code=1)
    with tarfile.open(str(out_path), "w", format=tarfile.USTAR_FORMAT) as tf:
        for arc, full, is_dir in entries:
            st = os.lstat(full)
            if stat.S_ISLNK(st.st_mode) or not (
                    stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                raise CliError(f"unsupported file type in payload: {arc}",
                               code="unsafe_path", exit_code=1)
            ti = tarfile.TarInfo(arc)
            ti.mtime = 0
            ti.uid = 0
            ti.gid = 0
            ti.uname = ""
            ti.gname = ""
            if is_dir:
                ti.type = tarfile.DIRTYPE
                ti.mode = 0o755
                ti.size = 0
                tf.addfile(ti)
            else:
                ti.type = tarfile.REGTYPE
                ti.mode = 0o755 if (st.st_mode & 0o111) else 0o644
                ti.size = st.st_size
                with open(full, "rb") as f:
                    tf.addfile(ti, f)
    return out_path


def prepare_project(project, *, build_first=True, variant=None, build_dir=None,
                    sdk_root=None, env=None, workdir=None):
    env = dict(os.environ if env is None else env)
    sdk_root = resolve_sdk_root(env)[0] if sdk_root is None else Path(sdk_root)
    project_p = Path(project).expanduser().resolve()
    if not project_p.is_dir():
        raise CliError(f"project directory not found: {project_p}",
                       code="usage", exit_code=2)
    manifest = _load_manifest(project_p, sdk_root)
    game_id = manifest.get("id")
    if not isinstance(game_id, str) or not game_id:
        raise CliError("manifest has no id", code="invalid_manifest", exit_code=1)
    built = False
    if build_first:
        res = build.run_build(project_p, "device", variant=variant,
                              build_dir=build_dir, sdk_root=sdk_root, env=env)
        artifact = Path(res["artifact"])
        bdir = Path(res["build_dir"])
        built = True
    else:
        bdir, artifact = build.resolve_artifact(project_p, "device", build_dir)
    payload = run.stage_payload(project_p, bdir, artifact)
    work = Path(tempfile.mkdtemp(prefix="playos-deploy-", dir=workdir))
    tar_path = work / "game.tar"
    try:
        make_ustar(payload, tar_path)
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise
    return {
        "kind": "project",
        "input": str(project_p),
        "manifest": manifest,
        "game_id": game_id,
        "version": manifest.get("version", ""),
        "tar": tar_path,
        "workdir": work,
        "artifact": str(artifact),
        "built": built,
    }


def prepare_gpk(gpk_path, *, key=None, sdk_root=None, env=None, workdir=None):
    env = dict(os.environ if env is None else env)
    gpk = Path(gpk_path).expanduser().resolve()
    if not gpk.is_file():
        raise CliError(f"package not found: {gpk}", code="invalid_manifest",
                       exit_code=1)
    work = Path(tempfile.mkdtemp(prefix="playos-gpk-", dir=workdir))
    dest = work / "payload"
    tar_path = work / "game.tar"
    try:
        info = package.extract_package(gpk, dest, key=key, sdk_root=sdk_root,
                                       env=env)
        make_ustar(dest, tar_path)
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise
    manifest = info["installed_manifest"]
    return {
        "kind": "gpk",
        "input": str(gpk),
        "manifest": manifest,
        "game_id": info["app_id"],
        "version": info["version"],
        "tar": tar_path,
        "workdir": work,
        "gpk_sha256": info["sha256"],
    }


def _check_device_compat(manifest, devinfo):
    arch = devinfo.get("architecture")
    m_arch = manifest.get("architecture")
    if isinstance(arch, str) and arch and isinstance(m_arch, str) and m_arch != arch:
        raise CliError(
            f"manifest architecture {m_arch!r} does not match device {arch!r}",
            code="arch_mismatch", exit_code=1)
    api = devinfo.get("api_version")
    m_api = manifest.get("api_version")
    if isinstance(api, int) and isinstance(m_api, int) and m_api > api:
        raise CliError(
            f"manifest api_version {m_api} is newer than device API {api}",
            code="api_too_new", exit_code=1)


def deploy_with_client(client, prep, *, replace_running=False):
    client.require("games_deploy")
    status = client.request("status")
    devinfo = status.get("device") if isinstance(status.get("device"), dict) else {}
    _check_device_compat(prep["manifest"], devinfo)
    uploaded = client.push(str(prep["tar"]), "game_tar", name="game.tar")
    res = client.request("games_deploy", {
        "id": prep["game_id"],
        "path": uploaded.get("path"),
        "replace_running": bool(replace_running),
    })
    out = {
        "ok": True,
        "input": prep["input"],
        "kind": prep["kind"],
        "id": res.get("id", prep["game_id"]),
        "name": res.get("name"),
        "version": res.get("version", prep.get("version")),
        "path": res.get("path"),
        "files": res.get("files"),
        "bytes": res.get("bytes"),
        "replaced": bool(res.get("replaced")),
        "previous_version": res.get("previous_version"),
        "archive_sha256": uploaded.get("sha256"),
        "device": devinfo,
    }
    if prep.get("built"):
        out["built"] = True
    if prep.get("gpk_sha256"):
        out["gpk_sha256"] = prep["gpk_sha256"]
    return out


def _prepare(input_path, *, build_first=True, variant=None, build_dir=None,
             key=None, sdk_root=None, env=None, workdir=None):
    path = Path(input_path).expanduser()
    if path.is_dir():
        return prepare_project(str(path), build_first=build_first,
                               variant=variant, build_dir=build_dir,
                               sdk_root=sdk_root, env=env, workdir=workdir)
    if path.is_file() and path.suffix == ".gpk":
        return prepare_gpk(str(path), key=key, sdk_root=sdk_root, env=env,
                           workdir=workdir)
    raise CliError(
        "input must be a project directory or a .gpk package",
        code="usage", exit_code=2,
        hint="pass a project directory (built for device) or file.gpk")


def deploy(input_path, *, replace_running=False, build_first=True, variant=None,
           build_dir=None, key=None, sdk_root=None, env=None, workdir=None,
           device_kwargs):
    env = dict(os.environ if env is None else env)
    workroot = tempfile.mkdtemp(prefix="playos-deploy-work-")
    tr = cli = None
    try:
        prep = _prepare(input_path, build_first=build_first, variant=variant,
                        build_dir=build_dir, key=key, sdk_root=sdk_root,
                        env=env, workdir=workroot)
        tr, cli = device.connect(env=env, **device_kwargs)
        return deploy_with_client(cli, prep, replace_running=replace_running)
    finally:
        device.close(tr, cli)
        shutil.rmtree(workroot, ignore_errors=True)


def run_device(project, *, timeout=10.0, lines=50, build_first=True,
               variant=None, build_dir=None, replace_running=False,
               sdk_root=None, env=None, workdir=None, json_mode=False,
               device_kwargs):
    env = dict(os.environ if env is None else env)
    workroot = tempfile.mkdtemp(prefix="playos-deploy-work-")
    tr = cli = None
    try:
        prep = prepare_project(project, build_first=build_first, variant=variant,
                               build_dir=build_dir, sdk_root=sdk_root, env=env,
                               workdir=workroot)
        tr, cli = device.connect(env=env, **device_kwargs)
        deployed = deploy_with_client(cli, prep, replace_running=replace_running)
        try:
            launch = cli.request("games_launch", {"id": prep["game_id"]})
        except CliError as exc:
            raise CliError(f"device launch failed: {exc.message}",
                           code="run_failed", exit_code=1,
                           extra={"deployed": deployed,
                                  "devd_error": exc.extra.get("devd_error")})
        log_tail = []
        timed_out = False
        if timeout and timeout > 0:
            def on_line(line):
                print(line, file=sys.stderr if json_mode else sys.stdout,
                      flush=True)
            log_tail = cli.logs_follow(
                prep["game_id"], lines=lines, duration=float(timeout),
                on_line=on_line, max_lines=lines)
            timed_out = True
        return {
            "ok": True,
            "profile": "device",
            "id": prep["game_id"],
            "deployed": deployed,
            "launch": launch,
            "log_tail": log_tail,
            "timed_out": timed_out,
        }
    finally:
        device.close(tr, cli)
        shutil.rmtree(workroot, ignore_errors=True)


def logs(game_id, *, follow=False, lines=50, level=None, grep=None,
         since_boot=False, json_mode=False, env=None, device_kwargs):
    env = dict(os.environ if env is None else env)
    tr = cli = None
    try:
        tr, cli = device.connect(env=env, **device_kwargs)
        if follow:
            def on_line(line):
                if not json_mode:
                    print(line, flush=True)
            collected = cli.logs_follow(game_id, lines=lines, level=level,
                                        grep=grep, since_boot=since_boot,
                                        on_line=on_line)
            return {"ok": True, "game_id": game_id, "followed": True,
                    "lines": collected}
        return cli.logs_tail(game_id, lines=lines, level=level, grep=grep,
                             since_boot=since_boot)
    finally:
        device.close(tr, cli)
