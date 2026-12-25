#!/usr/bin/env python3
"""Validate a PlayOS game manifest against the v1 + cloud-fields rules (S112).

Usage: validate-manifest.py <manifest.json> [game-root]
"""
import json
import os
import re
import sys

SLUG = re.compile(r"^[a-z0-9._-]{1,64}$")
REQUIRED = ("id", "name", "version", "executable", "api_version", "architecture")
SCORE_TYPES = {"integer", "decimal", "duration_ms"}
ORDERS = {"higher", "lower"}
VISIBILITY = {"public", "private"}


def fail(msg):
    print(f"manifest invalid: {msg}", file=sys.stderr)
    raise SystemExit(1)


def check_slug(v, what):
    if not isinstance(v, str) or not SLUG.match(v):
        fail(f"{what}: expected slug [a-z0-9._-]{{1,64}}, got {v!r}")


def validate(m, root=None):
    if not isinstance(m, dict):
        fail("manifest must be a JSON object")
    for k in REQUIRED:
        if k not in m:
            fail(f"missing key: {k}")
    if m["api_version"] != 1:
        fail("api_version must be 1")
    if root is not None:
        if "icon" in m and not os.path.isfile(os.path.join(root, m["icon"])):
            fail(f"icon not found: {m['icon']}")

    boards = m.get("leaderboards")
    if boards is not None:
        if not isinstance(boards, list):
            fail("leaderboards must be an array")
        if len(boards) > 32:
            fail("leaderboards: at most 32 boards")
        seen = set()
        for b in boards:
            if not isinstance(b, dict):
                fail("leaderboards: each entry must be an object")
            check_slug(b.get("id"), "leaderboard id")
            if b["id"] in seen:
                fail(f"duplicate leaderboard id: {b['id']}")
            seen.add(b["id"])
            if not isinstance(b.get("name"), str) or not b["name"]:
                fail(f"leaderboard {b['id']}: name required")
            if b.get("score_type") not in SCORE_TYPES:
                fail(f"leaderboard {b['id']}: score_type must be one of {sorted(SCORE_TYPES)}")
            if b.get("order") not in ORDERS:
                fail(f"leaderboard {b['id']}: order must be higher or lower")
            if "visibility" in b and b["visibility"] not in VISIBILITY:
                fail(f"leaderboard {b['id']}: visibility must be public or private")
            for k in ("min", "max"):
                if k in b and not isinstance(b[k], (int, float)):
                    fail(f"leaderboard {b['id']}: {k} must be a number")
            if "min" in b and "max" in b and b["min"] > b["max"]:
                fail(f"leaderboard {b['id']}: min must be <= max")

    achs = m.get("achievements")
    if achs is not None:
        if not isinstance(achs, list):
            fail("achievements must be an array")
        if len(achs) > 128:
            fail("achievements: at most 128 entries")
        seen = set()
        for a in achs:
            if not isinstance(a, dict):
                fail("achievements: each entry must be an object")
            check_slug(a.get("id"), "achievement id")
            if a["id"] in seen:
                fail(f"duplicate achievement id: {a['id']}")
            seen.add(a["id"])
            if not isinstance(a.get("name"), str) or not a["name"]:
                fail(f"achievement {a['id']}: name required")
            if not isinstance(a.get("description"), str):
                fail(f"achievement {a['id']}: description required")
            if "hidden" in a and not isinstance(a["hidden"], bool):
                fail(f"achievement {a['id']}: hidden must be a boolean")
            if "points" in a:
                p = a["points"]
                if not isinstance(p, int) or isinstance(p, bool) or p < 0 or p > 1000:
                    fail(f"achievement {a['id']}: points must be an integer 0..1000")
            if "target" in a:
                t = a["target"]
                if not isinstance(t, (int, float)) or isinstance(t, bool) or t <= 0:
                    fail(f"achievement {a['id']}: target must be > 0")


def main():
    if len(sys.argv) not in (2, 3):
        print("usage: validate-manifest.py <manifest.json> [game-root]", file=sys.stderr)
        raise SystemExit(2)
    try:
        with open(sys.argv[1], "rb") as f:
            m = json.load(f)
    except (OSError, ValueError) as e:
        fail(f"cannot read manifest: {e}")
    validate(m, sys.argv[2] if len(sys.argv) == 3 else None)
    print(f"manifest ok: {sys.argv[1]}")


if __name__ == "__main__":
    main()
