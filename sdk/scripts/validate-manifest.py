#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Validate a PlayOS game manifest against the v1 + cloud-fields rules (S112).

Sprint 91: thin compatibility wrapper over playos_cli.manifest (single validator).

Usage: validate-manifest.py <manifest.json> [game-root]
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py"))

from playos_cli.manifest import validate_manifest  # noqa: E402


def fail(msg):
    print(f"manifest invalid: {msg}", file=sys.stderr)
    raise SystemExit(1)


def main():
    if len(sys.argv) not in (2, 3):
        print("usage: validate-manifest.py <manifest.json> [game-root]", file=sys.stderr)
        raise SystemExit(2)
    try:
        with open(sys.argv[1], "rb") as f:
            m = json.load(f)
    except (OSError, ValueError) as e:
        fail(f"cannot read manifest: {e}")
    root = sys.argv[2] if len(sys.argv) == 3 else None
    errors = validate_manifest(m, root=root)
    if errors:
        fail(errors[0]["message"])
    print(f"manifest ok: {sys.argv[1]}")


if __name__ == "__main__":
    main()
