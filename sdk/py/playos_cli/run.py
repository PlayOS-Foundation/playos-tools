# SPDX-License-Identifier: MIT
"""Run delegation for `playos run` (desktop/emulator; device is S94)."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import build, emulator
from .errors import CliError
from .manifest import read_manifest, validate_manifest
from .sdk_info import api_version_from_header, resolve_sdk_root

MAX_STAGE_FILES = 4000
MAX_STAGE_BYTES = 256 * 1024 * 1024
PAYLOAD_DIRS = ("assets", "resources", "data")


def copy_payload_tree(src, dst):
    """Copy a payload directory safely: regular files only, sorted, bounded."""
    src = Path(src)
    dst = Path(dst)
    state = {"files": 0, "bytes": 0}

    def walk(sdir, ddir):
        try:
            entries = sorted(os.scandir(sdir), key=lambda e: e.name.encode("utf-8"))
        except OSError as exc:
            raise CliError(f"cannot stage payload directory {sdir}: {exc}",
                           code="packaging_error", exit_code=1)
        ddir.mkdir(parents=True, exist_ok=True)
        for entry in entries:
            if entry.name.startswith("."):
                continue
            if entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                walk(Path(entry.path), ddir / entry.name)
                continue
            if not entry.is_file(follow_symlinks=False):
                continue
            st = entry.stat(follow_symlinks=False)
            state["files"] += 1
            state["bytes"] += st.st_size
            if state["files"] > MAX_STAGE_FILES or state["bytes"] > MAX_STAGE_BYTES:
                raise CliError("payload directory exceeds staging limits",
                               code="packaging_error", exit_code=1)
            shutil.copy2(entry.path, ddir / entry.name)

    walk(src, dst)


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


def stage_payload(project, build_dir, artifact):
    """Create <build_dir>/game-payload with the executable, manifest and assets."""
    project = Path(project)
    build_dir = Path(build_dir)
    manifest, errors = read_manifest(project / "manifest.json")
    exe = None
    if not errors and isinstance(manifest, dict):
        candidate = manifest.get("executable")
        if isinstance(candidate, str) and candidate and not candidate.startswith("/")                 and ".." not in candidate.split("/"):
            exe = candidate
    if not exe:
        exe = "bin/game"
    payload = build_dir / "game-payload"
    if payload.exists():
        shutil.rmtree(payload)
    exe_path = payload / exe
    exe_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(artifact), str(exe_path))
    shutil.copy2(str(project / "manifest.json"), str(payload / "manifest.json"))
    for name in PAYLOAD_DIRS:
        src = project / name
        if src.is_dir() and not src.is_symlink():
            copy_payload_tree(src, payload / name)
    os.chmod(str(exe_path), 0o755)
    return payload


def run_desktop(project, *, build_first=True, variant=None, build_dir=None,
                extra_args=None, sdk_root=None, env=None, json_mode=False):
    env = dict(os.environ if env is None else env)
    sdk_root = resolve_sdk_root(env)[0] if sdk_root is None else Path(sdk_root)
    project = Path(project).expanduser().resolve()
    built = False
    if build_first:
        res = build.run_build(project, "desktop", variant=variant,
                              build_dir=build_dir, extra_args=extra_args,
                              sdk_root=sdk_root, env=env)
        artifact = Path(res["artifact"])
        bdir = Path(res["build_dir"])
        built = True
    else:
        bdir, artifact = build.resolve_artifact(project, "desktop", build_dir)
    if not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY"):
        raise CliError(
            "no display available for the desktop profile",
            code="no_display", exit_code=1,
            hint="run inside a graphical session, or use build-only / --profile emulator",
        )
    child_env = dict(env)
    child_env["PLAYOS_SDK"] = str(sdk_root)
    try:
        if json_mode:
            proc = subprocess.run([str(artifact)], cwd=str(project), env=child_env,
                                  stdout=sys.stderr)
        else:
            proc = subprocess.run([str(artifact)], cwd=str(project), env=child_env)
    except OSError as exc:
        raise CliError(f"failed to run desktop binary: {exc}",
                       code="run_failed", exit_code=1)
    if proc.returncode != 0:
        raise CliError(f"desktop binary exited with {proc.returncode}",
                       code="run_failed", exit_code=1,
                       extra={"exit_code": proc.returncode})
    return {
        "ok": True,
        "profile": "desktop",
        "project": str(project),
        "artifact": str(artifact),
        "build_dir": str(bdir),
        "built": built,
        "exit_code": proc.returncode,
    }


def run_emulator(project, *, build_first=True, variant=None, build_dir=None,
                 runner_args=None, sdk_root=None, env=None, json_mode=False):
    env = dict(os.environ if env is None else env)
    sdk_root = resolve_sdk_root(env)[0] if sdk_root is None else Path(sdk_root)
    project = Path(project).expanduser().resolve()
    built = False
    if build_first:
        res = build.run_build(project, "emulator", variant=variant,
                              build_dir=build_dir, sdk_root=sdk_root, env=env)
        artifact = Path(res["artifact"])
        bdir = Path(res["build_dir"])
        built = True
    else:
        bdir, artifact = build.resolve_artifact(project, "emulator", build_dir)
    manifest = _load_manifest(project, sdk_root)
    game_id = manifest.get("id")
    if not game_id:
        raise CliError("manifest has no id", code="invalid_manifest", exit_code=1)

    payload = stage_payload(project, bdir, artifact)

    refdistro = emulator.resolve_emulator_root(sdk_root, env)
    if refdistro is None:
        raise CliError(
            "emulator runner not found (playos-refdistro checkout or cached payload)",
            code="emulator_runner_missing", exit_code=1,
            hint="run 'playos sdk fetch-emulator URL --sha256 HEX', or set "
                 "PLAYOS_EMULATOR_IMAGE/PLAYOS_REFDISTRO",
        )
    runner = refdistro / "scripts" / "emulator-run.sh"
    if not runner.is_file():
        raise CliError(f"emulator runner missing: {runner}",
                       code="emulator_runner_missing", exit_code=1)
    cmd = ["bash", str(runner), "--game-dir", str(payload),
           "--game-id", str(game_id)] + list(runner_args or [])
    child_env = dict(env)
    child_env["PLAYOS_REFDISTRO"] = str(refdistro)
    child_env["PLAYOS_SDK"] = str(sdk_root)

    tail = []
    if json_mode:
        try:
            proc = subprocess.run(cmd, env=child_env, text=True,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT)
        except OSError as exc:
            raise CliError(f"failed to start emulator runner: {exc}",
                           code="emulator_failed", exit_code=1)
        tail = (proc.stdout or "").splitlines()[-30:]
        for line in (proc.stdout or "").splitlines():
            print(line, file=sys.stderr)
        rc = proc.returncode
    else:
        try:
            rc = subprocess.call(cmd, env=child_env)
        except OSError as exc:
            raise CliError(f"failed to start emulator runner: {exc}",
                           code="emulator_failed", exit_code=1)
    if rc != 0:
        raise CliError(f"emulator runner exited with {rc}",
                       code="emulator_failed", exit_code=1,
                       extra={"exit_code": rc, "log_tail": tail})
    return {
        "ok": True,
        "profile": "emulator",
        "project": str(project),
        "artifact": str(artifact),
        "payload": str(payload),
        "build_dir": str(bdir),
        "emulator_root": str(refdistro),
        "runner": str(runner),
        "built": built,
        "exit_code": rc,
    }
