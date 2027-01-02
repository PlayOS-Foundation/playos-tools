# SPDX-License-Identifier: MIT
"""Host support matrix helpers (Sprint 128)."""

import os
import platform as _platform
import sys

from .errors import CliError

SUPPORTED_PLATFORM = "linux-x86_64"
SUPPORTED_MACHINES = ("x86_64", "amd64")
MIN_PYTHON = (3, 8)


def _is_wsl(env):
    if env.get("WSL_DISTRO_NAME") or env.get("WSL_INTEROP"):
        return True
    try:
        with open("/proc/version", "r", encoding="utf-8", errors="replace") as f:
            text = f.read().lower()
        return "microsoft" in text or "wsl" in text
    except OSError:
        return False


def detect(platform_name=None, machine=None, env=None):
    """Return host support information; deterministic for fixture tests."""
    env = os.environ if env is None else env
    system = (platform_name or sys.platform or "").lower()
    arch = (machine or _platform.machine() or "").lower()
    py_version = tuple(sys.version_info[:3])
    python_ok = py_version >= MIN_PYTHON
    linux = system.startswith("linux")
    x86 = arch in SUPPORTED_MACHINES
    ok = linux and x86 and python_ok
    wsl = bool(linux and _is_wsl(env))
    if linux and x86:
        name = "linux-x86_64"
        detail = ("Linux x86_64" + (" (WSL2)" if wsl else "")
                  + f", Python {'.'.join(map(str, py_version))}")
        guidance = ""
    elif system.startswith("win"):
        name = "windows-" + (arch or "unknown")
        detail = "native Windows is not a supported PlayOS SDK host"
        guidance = "use WSL2 Ubuntu x86_64 (or a Linux x86_64 VM); see docs/sdk.md"
    elif system == "darwin":
        name = "macos-" + (arch or "unknown")
        detail = "native macOS is not a supported PlayOS SDK host"
        guidance = "use a Linux x86_64 host or VM; see docs/sdk.md and ADR-0026"
    elif not linux:
        name = system + "-" + (arch or "unknown")
        detail = f"unsupported host platform: {system}/{arch or 'unknown'}"
        guidance = "use Linux x86_64 or WSL2 Ubuntu x86_64; see ADR-0026"
    elif not x86:
        name = "linux-" + (arch or "unknown")
        detail = f"unsupported host architecture: {arch or 'unknown'}"
        guidance = "use Linux x86_64 or WSL2 Ubuntu x86_64; see ADR-0026"
    else:
        name = "linux-x86_64"
        detail = f"unsupported Python {'.'.join(map(str, py_version))} (need >= 3.8)"
        guidance = "install Python 3.8 or newer"
    return {
        "ok": bool(ok),
        "name": name,
        "platform": system,
        "architecture": arch,
        "wsl": wsl,
        "python": ".".join(map(str, py_version)),
        "python_ok": bool(python_ok),
        "detail": detail,
        "guidance": guidance,
    }


def require_supported(platform_name=None, machine=None, env=None):
    info = detect(platform_name=platform_name, machine=machine, env=env)
    if not info["ok"]:
        raise CliError(
            info["detail"], code="unsupported_host", exit_code=1,
            hint=info["guidance"] or "use Linux x86_64 or WSL2 Ubuntu x86_64",
        )
    return info
