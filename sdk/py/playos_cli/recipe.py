# SPDX-License-Identifier: MIT
"""PlayOS game recipe validation (Sprint 138).

Hand-written validator for the strict ``game-recipe-v1`` data schema
(playos-spec/schemas/game-recipe-v1.json). Standard library only: no JSON-Schema
library, no external tools, bounded file reads.
"""

import hashlib
import json
import re
from pathlib import Path

SCHEMA_NAME = "game-recipe-v1"
SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "game-recipe-v1.json"
SCHEMA_SHA256 = "4b3767a6dc675f235c29d3bb6daa46c8378886166fd3573ab8e851cf5d02dc26"
RECIPE_REL = "data/recipe.json"
MAX_RECIPE_BYTES = 64 * 1024

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
GENRE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,23}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

KINDS = ("enemy", "hazard", "collectible", "brick", "ball")
BEHAVIORS = ("static", "patrol", "drift", "chase", "shoot", "bounce")
MATRIX = {
    "static": {"enemy", "hazard", "collectible", "brick"},
    "patrol": {"enemy", "hazard"},
    "drift": {"enemy", "hazard", "collectible"},
    "chase": {"enemy", "hazard"},
    "shoot": {"enemy"},
    "bounce": {"ball"},
}
PATTERNS = ("top", "sides", "random", "grid")
OBJECTIVES = ("survive", "score", "clear")
AUDIO_KEYS = ("shoot", "hit", "pickup")

TOP_KEYS = {"schema", "id", "title", "genre", "version", "palette", "player",
            "entities", "levels", "rules", "audio"}
PALETTE_KEYS = {"bg", "fg", "accent", "danger"}
PLAYER_KEYS = {"sprite", "movement", "speed", "lives", "fire", "fire_interval_s",
               "size"}
ENTITY_KEYS = {"id", "kind", "behavior", "sprite", "size", "speed", "hits", "score"}
SPAWN_KEYS = {"entity", "pattern", "count", "interval_s", "delay_s", "cols", "rows"}
LEVEL_KEYS = {"id", "spawns"}
RULE_KEYS = {"objective", "duration_s", "target_score"}


def bundled_schema_bytes():
    return SCHEMA_PATH.read_bytes()


def bundled_schema_sha256():
    return hashlib.sha256(bundled_schema_bytes()).hexdigest()


def load_schema():
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_safe_rel(value):
    if not isinstance(value, str) or not value or value.strip() != value:
        return False
    if len(value) > 255 or "\\" in value or value.startswith("/"):
        return False
    if re.match(r"^[A-Za-z]:", value):
        return False
    return all(p not in ("", ".", "..") for p in value.split("/"))


def _has_symlink_component(root, rel):
    cur = Path(root)
    for part in rel.split("/"):
        cur = cur / part
        try:
            if cur.is_symlink():
                return True
        except OSError:
            return True
    return False


def _pairs_no_dupes(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate key: {key}")
        out[key] = value
    return out


def read_recipe(path):
    """Read bounded recipe JSON. Returns (obj, errors)."""
    p = Path(path)
    try:
        st = p.stat()
    except OSError as exc:
        return None, [{"code": "unreadable", "field": None,
                       "message": f"cannot read recipe: {exc}"}]
    if st.st_size > MAX_RECIPE_BYTES:
        return None, [{"code": "file_too_large", "field": None,
                       "message": f"recipe exceeds {MAX_RECIPE_BYTES} bytes"}]
    try:
        raw = p.read_bytes()
    except OSError as exc:
        return None, [{"code": "unreadable", "field": None,
                       "message": f"cannot read recipe: {exc}"}]
    if len(raw) > MAX_RECIPE_BYTES:
        return None, [{"code": "file_too_large", "field": None,
                       "message": f"recipe exceeds {MAX_RECIPE_BYTES} bytes"}]
    try:
        text = raw.decode("utf-8")
        obj = json.loads(text, object_pairs_hook=_pairs_no_dupes)
    except (UnicodeDecodeError, ValueError) as exc:
        return None, [{"code": "invalid_json", "field": None,
                       "message": f"invalid recipe JSON: {exc}"}]
    return obj, []


def validate_recipe(obj, *, root=None):
    """Return a list of {code, field, message}; empty means valid."""
    errors = []

    def err(code, field, message):
        errors.append({"code": code, "field": field, "message": message})

    def strict_keys(value, field, allowed):
        if not isinstance(value, dict):
            err("invalid_type", field, "must be an object")
            return False
        extra = sorted(set(value) - allowed)
        for key in extra:
            err("additional_property", f"{field}.{key}" if field else key,
                f"unknown property: {key}")
        return True

    def require(value, fields, field):
        for key in fields:
            if key not in value:
                err("missing_field", f"{field}.{key}" if field else key,
                    f"missing required field: {key}")

    def need_str(value, field, *, min_len=1, max_len=255):
        if not isinstance(value, str):
            err("invalid_type", field, "must be a string")
            return False
        if len(value) < min_len or len(value) > max_len:
            err("out_of_range", field,
                f"length must be {min_len}..{max_len} (got {len(value)})")
            return False
        return True

    def need_num(value, field, lo, hi):
        if not _is_num(value):
            err("invalid_type", field, "must be a number")
            return False
        if value < lo or value > hi:
            err("out_of_range", field, f"must be {lo}..{hi} (got {value!r})")
            return False
        return True

    def need_int(value, field, lo, hi):
        if not _is_int(value):
            err("invalid_type", field, "must be an integer")
            return False
        if value < lo or value > hi:
            err("out_of_range", field, f"must be {lo}..{hi} (got {value!r})")
            return False
        return True

    def check_asset(value, field, ext):
        if not need_str(value, field, max_len=255):
            return
        if not _is_safe_rel(value):
            err("invalid_path", field,
                f"must be a safe project-relative path: {value!r}")
            return
        if not value.endswith(ext):
            err("invalid_path", field, f"must reference a {ext} file: {value!r}")
            return
        if root is None:
            return
        rootp = Path(root)
        if _has_symlink_component(rootp, value):
            err("symlink_path", field, f"symlinks are not allowed: {value}")
            return
        if not (rootp / value).is_file():
            err("missing_asset", field, f"file not found: {value}")

    if not isinstance(obj, dict):
        err("invalid_recipe_type", None, "recipe must be a JSON object")
        return errors
    strict_keys(obj, "", TOP_KEYS)
    require(obj, ("schema", "id", "title", "genre", "version", "palette", "player",
                  "entities", "levels", "rules"), "")
    if "schema" in obj and obj["schema"] != SCHEMA_NAME:
        err("invalid_field", "schema", f"schema must be {SCHEMA_NAME!r}")

    if "id" in obj and isinstance(obj["id"], str) and not SLUG_RE.match(obj["id"]):
        err("invalid_field", "id", f"id must match [a-z0-9][a-z0-9-]{{0,31}}: {obj['id']!r}")
    if "title" in obj:
        need_str(obj["title"], "title", max_len=80)
    if "genre" in obj:
        if isinstance(obj["genre"], str) and not GENRE_RE.match(obj["genre"]):
            err("invalid_field", "genre",
                f"genre must match [a-z0-9][a-z0-9-]{{0,23}}: {obj['genre']!r}")
        elif not isinstance(obj["genre"], str):
            err("invalid_type", "genre", "must be a string")
    if "version" in obj:
        if not isinstance(obj["version"], str) or not VERSION_RE.match(obj["version"]):
            err("invalid_field", "version", "version must match N.N.N")

    if "palette" in obj and strict_keys(obj["palette"], "palette", PALETTE_KEYS):
        pal = obj["palette"]
        require(pal, ("bg", "fg", "accent"), "palette")
        for key in PALETTE_KEYS:
            if key in pal:
                val = pal[key]
                if not isinstance(val, str) or not COLOR_RE.match(val):
                    err("invalid_field", f"palette.{key}",
                        f"color must be #RRGGBB: {val!r}")

    if "player" in obj and strict_keys(obj["player"], "player", PLAYER_KEYS):
        pl = obj["player"]
        require(pl, ("sprite", "movement", "speed", "lives", "fire"), "player")
        if "sprite" in pl:
            check_asset(pl["sprite"], "player.sprite", ".png")
        if "movement" in pl and pl["movement"] not in ("free", "horizontal"):
            err("invalid_enum", "player.movement", "must be free or horizontal")
        if "speed" in pl:
            need_num(pl["speed"], "player.speed", 40, 400)
        if "lives" in pl:
            need_int(pl["lives"], "player.lives", 1, 9)
        if "fire" in pl and pl["fire"] not in ("none", "bullet"):
            err("invalid_enum", "player.fire", "must be none or bullet")
        if "fire_interval_s" in pl:
            need_num(pl["fire_interval_s"], "player.fire_interval_s", 0.05, 3.0)
        if "size" in pl:
            need_num(pl["size"], "player.size", 8, 128)

    entity_ids = set()
    if "entities" in obj:
        ents = obj["entities"]
        if not isinstance(ents, list):
            err("invalid_type", "entities", "must be an array")
        elif not (1 <= len(ents) <= 32):
            err("out_of_range", "entities", "must contain 1..32 entities")
        else:
            for i, ent in enumerate(ents):
                field = f"entities[{i}]"
                if not strict_keys(ent, field, ENTITY_KEYS):
                    continue
                require(ent, ("id", "kind", "behavior", "sprite", "size", "speed"),
                        field)
                eid = ent.get("id")
                if "id" in ent:
                    if not isinstance(eid, str) or not SLUG_RE.match(eid):
                        err("invalid_field", f"{field}.id",
                            f"id must match [a-z0-9][a-z0-9-]{{0,31}}: {eid!r}")
                    elif eid in entity_ids:
                        err("duplicate_id", f"{field}.id", f"duplicate entity id: {eid}")
                    else:
                        entity_ids.add(eid)
                kind = ent.get("kind")
                behavior = ent.get("behavior")
                if "kind" in ent and kind not in KINDS:
                    err("invalid_enum", f"{field}.kind",
                        f"kind must be one of {', '.join(KINDS)}")
                if "behavior" in ent and behavior not in BEHAVIORS:
                    err("invalid_enum", f"{field}.behavior",
                        f"behavior must be one of {', '.join(BEHAVIORS)}")
                if kind in KINDS and behavior in BEHAVIORS:
                    if kind not in MATRIX[behavior]:
                        err("invalid_pair", f"{field}.behavior",
                            f"behavior {behavior!r} is not allowed for kind {kind!r}")
                if "sprite" in ent:
                    check_asset(ent["sprite"], f"{field}.sprite", ".png")
                if "size" in ent:
                    need_num(ent["size"], f"{field}.size", 8, 128)
                if "speed" in ent:
                    need_num(ent["speed"], f"{field}.speed", 0, 600)
                if "hits" in ent:
                    need_int(ent["hits"], f"{field}.hits", 1, 10)
                if "score" in ent:
                    need_int(ent["score"], f"{field}.score", 0, 10000)

    if "levels" in obj:
        levels = obj["levels"]
        if not isinstance(levels, list):
            err("invalid_type", "levels", "must be an array")
        elif not (1 <= len(levels) <= 8):
            err("out_of_range", "levels", "must contain 1..8 levels")
        else:
            level_ids = set()
            for i, lvl in enumerate(levels):
                field = f"levels[{i}]"
                if not strict_keys(lvl, field, LEVEL_KEYS):
                    continue
                require(lvl, ("id", "spawns"), field)
                lid = lvl.get("id")
                if "id" in lvl:
                    if not isinstance(lid, str) or not SLUG_RE.match(lid):
                        err("invalid_field", f"{field}.id",
                            f"id must match [a-z0-9][a-z0-9-]{{0,31}}: {lid!r}")
                    elif lid in level_ids:
                        err("duplicate_id", f"{field}.id", f"duplicate level id: {lid}")
                    else:
                        level_ids.add(lid)
                spawns = lvl.get("spawns")
                if "spawns" in lvl:
                    if not isinstance(spawns, list):
                        err("invalid_type", f"{field}.spawns", "must be an array")
                    elif len(spawns) > 32:
                        err("out_of_range", f"{field}.spawns",
                            "must contain at most 32 spawns")
                    else:
                        for j, sp in enumerate(spawns):
                            sfield = f"{field}.spawns[{j}]"
                            if not strict_keys(sp, sfield, SPAWN_KEYS):
                                continue
                            require(sp, ("entity", "pattern", "count"), sfield)
                            ent_ref = sp.get("entity")
                            if "entity" in sp:
                                if not isinstance(ent_ref, str):
                                    err("invalid_type", f"{sfield}.entity",
                                        "entity must be a string")
                                elif ent_ref not in entity_ids:
                                    err("unknown_ref", f"{sfield}.entity",
                                        f"unknown entity id: {ent_ref!r}")
                            pattern = sp.get("pattern")
                            if "pattern" in sp and pattern not in PATTERNS:
                                err("invalid_enum", f"{sfield}.pattern",
                                    f"pattern must be one of {', '.join(PATTERNS)}")
                            count_ok = False
                            if "count" in sp:
                                count_ok = need_int(sp["count"], f"{sfield}.count", 1, 64)
                            if "interval_s" in sp:
                                need_num(sp["interval_s"], f"{sfield}.interval_s", 0.1, 10.0)
                            if "delay_s" in sp:
                                need_num(sp["delay_s"], f"{sfield}.delay_s", 0, 300)
                            if pattern == "grid":
                                cols_ok = ("cols" in sp
                                           and need_int(sp.get("cols"), f"{sfield}.cols", 1, 16))
                                rows_ok = ("rows" in sp
                                           and need_int(sp.get("rows"), f"{sfield}.rows", 1, 8))
                                if not ("cols" in sp):
                                    err("missing_field", f"{sfield}.cols",
                                        "grid pattern requires cols")
                                if not ("rows" in sp):
                                    err("missing_field", f"{sfield}.rows",
                                        "grid pattern requires rows")
                                if cols_ok and rows_ok and count_ok:
                                    if sp["cols"] * sp["rows"] != sp["count"]:
                                        err("invalid_field", f"{sfield}.count",
                                            "count must equal cols*rows for grid")
                            elif pattern in PATTERNS:
                                if "cols" in sp:
                                    err("additional_property", f"{sfield}.cols",
                                        "cols is only allowed for grid pattern")
                                if "rows" in sp:
                                    err("additional_property", f"{sfield}.rows",
                                        "rows is only allowed for grid pattern")

    if "rules" in obj and strict_keys(obj["rules"], "rules", RULE_KEYS):
        rules = obj["rules"]
        require(rules, ("objective",), "rules")
        objective = rules.get("objective")
        if "objective" in rules and objective not in OBJECTIVES:
            err("invalid_enum", "rules.objective",
                f"objective must be one of {', '.join(OBJECTIVES)}")
        if "duration_s" in rules:
            need_num(rules["duration_s"], "rules.duration_s", 5, 600)
        if objective == "survive" and "duration_s" not in rules:
            err("missing_field", "rules.duration_s",
                "duration_s is required for survive objective")
        if objective == "score" and "target_score" not in rules:
            err("missing_field", "rules.target_score",
                "target_score is required for score objective")
        if "target_score" in rules:
            need_int(rules["target_score"], "rules.target_score", 1, 1000000)
            if objective in OBJECTIVES and objective != "score":
                err("additional_property", "rules.target_score",
                    "target_score is only allowed for score objective")

    if "audio" in obj and strict_keys(obj["audio"], "audio", set(AUDIO_KEYS)):
        aud = obj["audio"]
        for key in AUDIO_KEYS:
            if key in aud:
                check_asset(aud[key], f"audio.{key}", ".wav")

    return errors


def load_project_recipe(project):
    """Read and validate <project>/data/recipe.json. Returns (obj, errors)."""
    path = Path(project) / RECIPE_REL
    if path.is_symlink():
        return None, [{"code": "symlink_path", "field": None,
                       "message": "recipe path must not be a symlink"}]
    if not path.is_file():
        return None, [{"code": "unreadable", "field": None,
                       "message": f"recipe not found: {RECIPE_REL}"}]
    obj, errors = read_recipe(path)
    if errors:
        return None, errors
    return obj, validate_recipe(obj, root=Path(project))
