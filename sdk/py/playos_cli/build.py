# SPDX-License-Identifier: MIT
"""Build delegation for `playos build` / `playos test` / run builds."""

import os
import struct
import subprocess
import sys
from collections import deque
from pathlib import Path

from . import host, lock
from .errors import CliError
from .manifest import read_manifest, validate_manifest
from .sdk_info import api_version_from_header, resolve_sdk_root

PROFILES = ("device", "desktop", "emulator", "session")
VARIANT_MAP = {
    "es3": ("raylib", "PLAYOS_RAYLIB_VARIANT"),
    "gl43": ("raylib", "PLAYOS_RAYLIB_VARIANT"),
    "gles3": ("gl", "PLAYOS_GL_API"),
    "gl46": ("gl", "PLAYOS_GL_API"),
}


def detect_build_system(project):
    project = Path(project)
    if (project / "CMakeLists.txt").is_file():
        return "cmake"
    if (project / "meson.build").is_file():
        return "meson"
    if (project / "Cargo.toml").is_file():
        raise CliError(
            "Rust/Cargo projects use the external Cargo toolchain, not playos build",
            code="unsupported_build_system", exit_code=2,
            hint="see the rust-game README and sdk/scripts/check-ffi-starters.sh",
        )
    if (project / "build.zig").is_file():
        raise CliError(
            "Zig projects use the external Zig toolchain, not playos build",
            code="unsupported_build_system", exit_code=2,
            hint="see the zig-game README and sdk/scripts/check-ffi-starters.sh",
        )
    raise CliError(
        f"no CMakeLists.txt or meson.build in project: {project}",
        code="build_system_missing", exit_code=1,
        hint="point at a PlayOS SDK project directory",
    )


def _validate_variant(project, build_system, variant):
    if variant is None:
        return []
    if variant not in VARIANT_MAP:
        raise CliError(
            f"unknown variant: {variant}",
            code="invalid_variant", exit_code=2,
            hint="supported variants: " + ", ".join(sorted(VARIANT_MAP)),
        )
    _, var_name = VARIANT_MAP[variant]
    if build_system != "cmake":
        raise CliError(
            f"variant {variant!r} is not supported for Meson projects (e.g. sdl3-game)",
            code="unsupported_variant", exit_code=2,
            hint="omit --variant for sdl3-game",
        )
    cmakelists = (Path(project) / "CMakeLists.txt").read_text(encoding="utf-8",
                                                            errors="replace")
    if var_name not in cmakelists:
        raise CliError(
            f"project does not support variant {variant!r} (no {var_name} in CMakeLists.txt)",
            code="unsupported_variant", exit_code=2,
            hint="variant is template-specific: es3/gl43 raylib-game/raylib-2d-starter, gles3/gl46 gl-wsi",
        )
    return [f"-D{var_name}={variant}"]


def plan_build(project, profile, *, variant=None, build_dir=None, extra_args=None,
               sdk_root=None, env=None):
    """Return the delegation plan without executing it."""
    project = Path(project).expanduser().resolve()
    if not project.is_dir():
        raise CliError(f"project directory not found: {project}",
                       code="project_missing", exit_code=1)
    host.require_supported(env=env)
    if profile not in PROFILES:
        raise CliError(f"unknown profile: {profile}", code="invalid_profile",
                       exit_code=2,
                       hint="profiles: device, desktop, emulator, session")

    if profile == "session" and (
            (project / "Cargo.toml").is_file()
            or (project / "build.zig").is_file()):
        raise CliError(
            "the session profile is not available for Rust/Zig projects "
            "(external Cargo/Zig toolchains)",
            code="unsupported_profile", exit_code=2,
            hint="use --profile desktop or --profile device; see "
                 "sdk/scripts/check-ffi-starters.sh",
        )

    build_system = detect_build_system(project)

    sdk_root = resolve_sdk_root(env)[0] if sdk_root is None else Path(sdk_root)
    if profile == "desktop":
        script = sdk_root / "scripts" / "build-desktop.sh"
    elif profile == "session":
        script = sdk_root / "scripts" / "build-session.sh"
    else:
        script = sdk_root / "scripts" / "build-device.sh"
    if not script.is_file():
        raise CliError(
            f"SDK build script missing: {script}",
            code="sdk_script_missing", exit_code=1,
            hint="run playos-refdistro/scripts/export-sdk.sh first",
        )

    variant_args = _validate_variant(project, build_system, variant)

    if build_dir:
        bdir = Path(build_dir).expanduser()
        if not bdir.is_absolute():
            bdir = project / bdir
    else:
        bdir = project / f"build-{profile}"
    bdir = bdir.resolve()

    cmd = ["sh", str(script), str(project), str(bdir)] + variant_args
    if extra_args:
        cmd += list(extra_args)
    return {
        "project": str(project),
        "profile": profile,
        "build_system": build_system,
        "variant": variant,
        "variant_args": variant_args,
        "build_dir": str(bdir),
        "script": str(script),
        "cmd": cmd,
    }


def elf_abi(path):
    """Classify a binary by its ELF interpreter: musl, glibc or unknown."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return "unknown"
    if len(data) < 64 or data[:4] != b"\x7fELF":
        return "unknown"
    if data[4] != 2 or data[5] != 1:  # ELFCLASS64 + little-endian
        return "unknown"
    e_phoff = struct.unpack_from("<Q", data, 32)[0]
    e_phentsize = struct.unpack_from("<H", data, 54)[0]
    e_phnum = struct.unpack_from("<H", data, 56)[0]
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        if off + 40 > len(data):
            break
        p_type = struct.unpack_from("<I", data, off)[0]
        if p_type == 3:  # PT_INTERP
            p_offset = struct.unpack_from("<Q", data, off + 8)[0]
            p_filesz = struct.unpack_from("<Q", data, off + 32)[0]
            interp = data[p_offset:p_offset + p_filesz].split(b"\x00", 1)[0]
            interp = interp.decode("utf-8", errors="replace")
            if "musl" in interp:
                return "musl"
            if "ld-linux" in interp:
                return "glibc"
            return "unknown"
    return "unknown"


def find_artifact(build_dir):
    build_dir = Path(build_dir)
    for cand in (build_dir / "bin" / "game", build_dir / "game"):
        if cand.is_file():
            return cand
    return None


def resolve_artifact(project, profile, build_dir=None):
    project = Path(project).expanduser().resolve()
    if build_dir:
        bdir = Path(build_dir).expanduser()
        if not bdir.is_absolute():
            bdir = project / bdir
    else:
        bdir = project / f"build-{profile}"
    bdir = bdir.resolve()
    artifact = find_artifact(bdir)
    if artifact is None:
        raise CliError(
            f"no built game binary found under {bdir}",
            code="artifact_missing", exit_code=1,
            hint=f"build it first: playos build {project} --profile {profile}",
        )
    return bdir, artifact


def _load_and_validate(project, sdk_root):
    project = Path(project)
    manifest_path = project / "manifest.json"
    manifest, errors = read_manifest(manifest_path)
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


def run_build(project, profile, *, variant=None, build_dir=None, extra_args=None,
              sdk_root=None, env=None, log_stream=None):
    env = dict(os.environ if env is None else env)
    sdk_root = resolve_sdk_root(env)[0] if sdk_root is None else Path(sdk_root)
    project = Path(project).expanduser().resolve()
    manifest = _load_and_validate(project, sdk_root)
    lock_res = lock.require_compatible(project, sdk_root=sdk_root, env=env)
    sdk_snapshot = lock.sdk_snapshot(sdk_root, env)
    plan = plan_build(project, profile, variant=variant, build_dir=build_dir,
                      extra_args=extra_args, sdk_root=sdk_root, env=env)
    log = sys.stderr if log_stream is None else log_stream
    child_env = dict(env)
    child_env["PLAYOS_SDK"] = str(sdk_root)

    warnings = list(lock_res.get("warnings") or [])
    tail = deque(maxlen=40)
    try:
        proc = subprocess.Popen(
            plan["cmd"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, env=child_env, cwd=str(project),
        )
    except OSError as exc:
        raise CliError(f"failed to start build script: {exc}",
                       code="build_start_failed", exit_code=1)
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip("\n")
        tail.append(line)
        if "warning:" in line.lower() and len(warnings) < 20:
            warnings.append(line)
        print(line, file=log)
    rc = proc.wait()
    tail_list = list(tail)
    if rc != 0:
        raise CliError(
            f"{Path(plan['script']).name} failed (exit {rc})",
            code="build_failed", exit_code=1,
            extra={"profile": profile, "build_dir": plan["build_dir"],
                   "exit_code": rc, "log_tail": tail_list[-20:]},
        )

    artifact = find_artifact(plan["build_dir"])
    if artifact is None:
        raise CliError(
            "build succeeded but no game binary was produced",
            code="artifact_missing", exit_code=1,
            hint="project must emit bin/game or game in the build directory",
            extra={"build_dir": plan["build_dir"], "log_tail": tail_list[-20:]},
        )
    if not os.access(str(artifact), os.X_OK):
        raise CliError(f"built artifact is not executable: {artifact}",
                       code="artifact_not_executable", exit_code=1)
    return {
        "ok": True,
        "profile": profile,
        "build_system": plan["build_system"],
        "variant": variant,
        "project": str(project),
        "manifest_id": manifest.get("id"),
        "build_dir": plan["build_dir"],
        "artifact": str(artifact),
        "abi": elf_abi(artifact),
        "warnings": warnings,
        "command": plan["cmd"],
        "log_tail": tail_list[-20:],
        "sdk": sdk_snapshot,
        "lock": {
            "path": lock_res.get("lock_path"),
            "status": lock_res.get("status"),
            "present": bool(lock_res.get("lock")),
        },
    }
