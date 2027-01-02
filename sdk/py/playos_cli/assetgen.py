# SPDX-License-Identifier: MIT
"""Deterministic procedural asset generators (Sprint 138).

Standard library only. Same kind + seed produces byte-identical output (documented
LCG PRNG, explicit ordering, stored-deflate PNG blocks, 16-bit PCM WAV).
"""

import hashlib
import json
import os
import struct
import zlib
from pathlib import Path

from .errors import CliError

SCHEMA = "playos-asset-generate-v1"
COMMAND = "asset generate"
KINDS = ("palette", "icon", "sprite", "sfx", "music", "level")
SEED_MAX = 0xFFFFFFFF

ICON_SIZE = 128
SPRITE_SIZE = 64
SFX_RATE = 44100
SFX_MS = 250
MUSIC_RATE = 22050
MUSIC_MS = 2000

CANONICAL_ASSETS = {
    "player": "assets/player.png",
    "enemy": "assets/enemy.png",
    "collectible": "assets/collectible.png",
    "hazard": "assets/hazard.png",
    "brick": "assets/brick.png",
    "ball": "assets/ball.png",
    "sfx": "assets/sfx.wav",
}


class Lcg:
    """Documented 32-bit LCG PRNG (no Python random/hash dependence)."""

    def __init__(self, seed):
        self.state = ((int(seed) & 0xFFFFFFFF) ^ 0x9E3779B9) & 0xFFFFFFFF

    def next_u32(self):
        self.state = (1664525 * self.state + 1013904223) & 0xFFFFFFFF
        return self.state

    def next_int(self, limit):
        return self.next_u32() % limit

    def next_float(self):
        return (self.next_u32() >> 8) / float(1 << 24)


def _hsv_hex(h, s, v):
    """Convert HSV (0..360, 0..1, 0..1) to #rrggbb deterministically."""
    c = v * s
    hp = (h % 360) / 60.0
    x = c * (1.0 - abs((hp % 2.0) - 1.0))
    if hp < 1:
        r, g, b = c, x, 0.0
    elif hp < 2:
        r, g, b = x, c, 0.0
    elif hp < 3:
        r, g, b = 0.0, c, x
    elif hp < 4:
        r, g, b = 0.0, x, c
    elif hp < 5:
        r, g, b = x, 0.0, c
    else:
        r, g, b = c, 0.0, x
    m = v - c

    def ch(f):
        return max(0, min(255, int(round((f + m) * 255.0))))

    return "#%02x%02x%02x" % (ch(r), ch(g), ch(b))


def _palette_from_prng(prng):
    h1 = prng.next_int(360)
    h2 = (h1 + 90 + prng.next_int(140)) % 360
    f1 = prng.next_int(100) / 100.0
    bg = _hsv_hex(h1, 0.30 + 0.15 * f1, 0.10)
    fg = _hsv_hex(h1, 0.06, 0.94)
    accent = _hsv_hex(h2, 0.72 + 0.18 * f1, 0.92)
    danger = _hsv_hex((h1 + 180) % 360, 0.78, 0.86)
    return {"bg": bg, "fg": fg, "accent": accent, "danger": danger}


def _hex_rgb(value):
    return (int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16))


# ── PNG ──────────────────────────────────────────────────────────────────────

def _png_chunk(ctype, data):
    crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)


def _zlib_stored(raw):
    """Deterministic zlib stream using stored (uncompressed) deflate blocks."""
    out = bytearray(b"\x78\x01")
    if not raw:
        out.extend(b"\x01\x00\x00\xff\xff")
    else:
        pos = 0
        total = len(raw)
        while pos < total:
            chunk = raw[pos:pos + 65535]
            pos += len(chunk)
            final = 1 if pos >= total else 0
            out.append(final)
            out.extend(struct.pack("<H", len(chunk)))
            out.extend(struct.pack("<H", (~len(chunk)) & 0xFFFF))
            out.extend(chunk)
    out.extend(struct.pack(">I", zlib.adler32(raw) & 0xFFFFFFFF))
    return bytes(out)


def encode_png(width, height, rgba):
    """Encode RGBA 8-bit non-interlaced PNG deterministically."""
    stride = width * 4
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        start = y * stride
        raw.extend(rgba[start:start + stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", _zlib_stored(bytes(raw)))
            + _png_chunk(b"IEND", b""))


def _make_icon(seed):
    prng = Lcg(seed)
    pal = _palette_from_prng(prng)
    bg = _hex_rgb(pal["bg"])
    fg = _hex_rgb(pal["fg"])
    accent = _hex_rgb(pal["accent"])
    size = ICON_SIZE
    buf = bytearray(size * size * 4)
    variant = prng.next_int(3)
    radius = 28 + prng.next_int(14)
    cx = size // 2
    cy = size // 2
    for y in range(size):
        for x in range(size):
            t = (x + y) / float(2 * (size - 1))
            r = int(bg[0] * (0.6 + 0.4 * t))
            g = int(bg[1] * (0.6 + 0.4 * t))
            b = int(bg[2] * (0.6 + 0.4 * t))
            dx = x - cx
            dy = y - cy
            if variant == 0:
                inside = dx * dx + dy * dy <= radius * radius
            elif variant == 1:
                inside = abs(dx) + abs(dy) <= radius
            else:
                m = radius // 3
                inside = (abs(dx) <= radius and abs(dy) <= m) or (abs(dx) <= m and abs(dy) <= radius)
            if inside:
                r, g, b = accent
                if abs(dx * dx + dy * dy - (radius - 5) * (radius - 5)) < radius * 3:
                    r, g, b = fg
            idx = (y * size + x) * 4
            buf[idx:idx + 4] = bytes((r, g, b, 255))
    return encode_png(size, size, bytes(buf)), {
        "width": size, "height": size, "color_type": 6,
        "palette": pal, "variant": variant,
    }


def _make_sprite(seed):
    prng = Lcg(seed)
    pal = _palette_from_prng(prng)
    accent = _hex_rgb(pal["accent"])
    fg = _hex_rgb(pal["fg"])
    danger = _hex_rgb(pal["danger"])
    size = SPRITE_SIZE
    buf = bytearray(size * size * 4)
    shape = prng.next_int(3)
    body = (accent, fg, danger)[prng.next_int(3)]
    outline = fg
    cx = size // 2
    cy = size // 2
    r = 16 + prng.next_int(8)
    for y in range(size):
        for x in range(size):
            dx = x - cx
            dy = y - cy
            if shape == 0:
                dist = dx * dx + dy * dy
                inside = dist <= r * r
                edge = inside and dist >= (r - 3) * (r - 3)
            elif shape == 1:
                inside = abs(dx) <= r and abs(dy) <= r
                edge = inside and (abs(dx) >= r - 3 or abs(dy) >= r - 3)
            else:
                inside = abs(dx) + abs(dy) <= r
                edge = inside and abs(dx) + abs(dy) >= r - 3
            if inside:
                rr, gg, bb = outline if edge else body
                idx = (y * size + x) * 4
                buf[idx:idx + 4] = bytes((rr, gg, bb, 255))
    return encode_png(size, size, bytes(buf)), {
        "width": size, "height": size, "color_type": 6,
        "shape": shape, "palette": pal,
    }


# ── WAV ──────────────────────────────────────────────────────────────────────

def _make_wav(samples, rate):
    data = bytearray()
    for s in samples:
        if s > 32767:
            s = 32767
        elif s < -32768:
            s = -32768
        data.extend(struct.pack("<h", int(s)))
    data_bytes = bytes(data)
    header = b"RIFF" + struct.pack("<I", 36 + len(data_bytes)) + b"WAVE"
    fmt = (b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16))
    return header + fmt + b"data" + struct.pack("<I", len(data_bytes)) + data_bytes


def _tone(prng, rate, ms, *, notes=False):
    total = rate * ms // 1000
    amp = 9000 + prng.next_int(7000)
    base = 110 + prng.next_int(220) if notes else 220 + prng.next_int(440)
    scale = (0, 2, 4, 7, 9, 12)
    samples = []
    seg = total // 8 if notes else total
    note_freq = base
    for i in range(total):
        if notes and i % seg == 0:
            note_freq = base + (base * scale[prng.next_int(len(scale))]) // 12
        phase = (i * note_freq * 2) // rate
        tri = phase % 2 == 0
        env = 1.0 - (i % seg) / float(seg) if notes else 1.0 - i / float(total)
        if env < 0.0:
            env = 0.0
        val = amp * env
        samples.append(val if tri else -val)
    return samples


def _make_sfx(seed):
    prng = Lcg(seed)
    samples = _tone(prng, SFX_RATE, SFX_MS)
    return _make_wav(samples, SFX_RATE), {
        "sample_rate": SFX_RATE, "channels": 1, "bits": 16,
        "duration_ms": SFX_MS, "samples": len(samples),
    }


def _make_music(seed):
    prng = Lcg(seed)
    samples = _tone(prng, MUSIC_RATE, MUSIC_MS, notes=True)
    return _make_wav(samples, MUSIC_RATE), {
        "sample_rate": MUSIC_RATE, "channels": 1, "bits": 16,
        "duration_ms": MUSIC_MS, "samples": len(samples), "loop": True,
    }


# ── JSON kinds ───────────────────────────────────────────────────────────────

def _make_palette(seed):
    prng = Lcg(seed)
    colors = _palette_from_prng(prng)
    obj = {"schema": "playos-palette-v1", "seed": seed, "colors": colors}
    text = json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    return text.encode("utf-8"), {"colors": sorted(colors), "keys": len(colors)}


def _make_level(seed):
    prng = Lcg(seed)
    genre = ("dodge", "shooter", "breaker")[prng.next_int(3)]
    palette = {}
    raw_pal = _palette_from_prng(prng)
    palette["bg"] = raw_pal["bg"]
    palette["fg"] = raw_pal["fg"]
    palette["accent"] = raw_pal["accent"]
    if prng.next_int(2) == 0:
        palette["danger"] = raw_pal["danger"]
    entity_sets = {
        "dodge": [
            {"id": "hazard", "kind": "hazard", "behavior": "drift",
             "sprite": CANONICAL_ASSETS["hazard"], "size": 32, "speed": 120 + prng.next_int(80),
             "score": 0},
            {"id": "star", "kind": "collectible", "behavior": "static",
             "sprite": CANONICAL_ASSETS["collectible"], "size": 24, "speed": 0,
             "score": 5 + prng.next_int(6)},
        ],
        "shooter": [
            {"id": "enemy", "kind": "enemy", "behavior": "patrol",
             "sprite": CANONICAL_ASSETS["enemy"], "size": 32, "speed": 70 + prng.next_int(60),
             "hits": 1 + prng.next_int(2), "score": 10},
            {"id": "star", "kind": "collectible", "behavior": "drift",
             "sprite": CANONICAL_ASSETS["collectible"], "size": 24, "speed": 60 + prng.next_int(40),
             "score": 5},
        ],
        "breaker": [
            {"id": "brick", "kind": "brick", "behavior": "static",
             "sprite": CANONICAL_ASSETS["brick"], "size": 32, "speed": 0,
             "hits": 1 + prng.next_int(2), "score": 10},
            {"id": "ball", "kind": "ball", "behavior": "bounce",
             "sprite": CANONICAL_ASSETS["ball"], "size": 16, "speed": 180 + prng.next_int(50),
             "score": 0},
        ],
    }
    levels = []
    if genre == "dodge":
        levels.append({"id": "level-1", "spawns": [
            {"entity": "hazard", "pattern": "top",
             "count": 4 + prng.next_int(5),
             "interval_s": 0.5 + 0.1 * prng.next_int(5), "delay_s": 0.5},
            {"entity": "star", "pattern": "random",
             "count": 2 + prng.next_int(3), "interval_s": 2.0, "delay_s": 1.0},
        ]})
    elif genre == "shooter":
        count = 1 + prng.next_int(2)
        for i in range(count):
            levels.append({"id": f"level-{i + 1}", "spawns": [
                {"entity": "enemy", "pattern": "top",
                 "count": 4 + prng.next_int(4),
                 "interval_s": 0.6 + 0.1 * prng.next_int(4), "delay_s": 0.5},
                {"entity": "star", "pattern": "random",
                 "count": 1 + prng.next_int(3), "interval_s": 2.0, "delay_s": 1.0},
            ]})
    else:
        count = 1 + prng.next_int(2)
        rows = 3 + prng.next_int(2)
        for i in range(count):
            levels.append({"id": f"level-{i + 1}", "spawns": [
                {"entity": "brick", "pattern": "grid", "count": 8 * rows,
                 "cols": 8, "rows": rows, "interval_s": 1.0, "delay_s": 0.0},
                {"entity": "ball", "pattern": "top", "count": 1,
                 "interval_s": 1.0, "delay_s": 0.5},
            ]})
    if genre == "dodge":
        rules = {"objective": "survive", "duration_s": 20 + prng.next_int(21)}
        player_movement = "free"
        player_fire = "none"
        audio = {"hit": CANONICAL_ASSETS["sfx"], "pickup": CANONICAL_ASSETS["sfx"]}
    elif genre == "shooter":
        rules = {"objective": "score", "target_score": 30 + 10 * prng.next_int(8),
                 "duration_s": 30 + prng.next_int(31)}
        player_movement = "horizontal"
        player_fire = "bullet"
        audio = {"shoot": CANONICAL_ASSETS["sfx"], "hit": CANONICAL_ASSETS["sfx"],
                 "pickup": CANONICAL_ASSETS["sfx"]}
    else:
        rules = {"objective": "clear", "duration_s": 60 + prng.next_int(31)}
        player_movement = "horizontal"
        player_fire = "none"
        audio = {"hit": CANONICAL_ASSETS["sfx"], "pickup": CANONICAL_ASSETS["sfx"]}
    recipe = {
        "schema": "game-recipe-v1",
        "id": f"generated-{seed}",
        "title": f"Generated {seed}",
        "genre": genre,
        "version": "1.0.0",
        "palette": palette,
        "player": {
            "sprite": CANONICAL_ASSETS["player"],
            "movement": player_movement,
            "speed": 180 + prng.next_int(81),
            "lives": 3,
            "fire": player_fire,
            "fire_interval_s": 0.25,
            "size": 32,
        },
        "entities": entity_sets[genre],
        "levels": levels,
        "rules": rules,
        "audio": audio,
    }
    text = json.dumps(recipe, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    return text.encode("utf-8"), {
        "genre": genre, "entities": len(recipe["entities"]),
        "levels": len(recipe["levels"]), "objective": rules["objective"],
    }


# ── public API ───────────────────────────────────────────────────────────────

def _write_atomic(target, data):
    dest = Path(target).expanduser()
    if not dest.is_absolute():
        dest = Path.cwd() / dest
    if dest.exists() and (dest.is_dir() or dest.is_symlink()):
        raise CliError(f"output path is not a regular file: {dest}",
                       code="asset_write_failed", exit_code=1,
                       hint="pass a file path (parent directories are created)")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + f".tmp.{os.getpid()}")
        tmp.write_bytes(data)
        os.replace(str(tmp), str(dest))
    except OSError as exc:
        raise CliError(f"cannot write generated asset {dest}: {exc}",
                       code="asset_write_failed", exit_code=1)
    return str(dest)


def generate_asset(kind, seed, out_path, *, env=None):
    """Generate one deterministic asset; returns the playos-asset-generate-v1 dict."""
    del env
    if kind not in KINDS:
        raise CliError(f"unknown asset kind: {kind}",
                       code="unknown_asset_kind", exit_code=2,
                       hint="available kinds: " + ", ".join(KINDS))
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise CliError("seed must be an integer", code="usage", exit_code=2)
    if seed < 0 or seed > SEED_MAX:
        raise CliError(f"seed must be 0..{SEED_MAX}", code="usage", exit_code=2)
    if kind == "palette":
        data, details = _make_palette(seed)
        fmt = "json"
    elif kind == "icon":
        data, details = _make_icon(seed)
        fmt = "png"
    elif kind == "sprite":
        data, details = _make_sprite(seed)
        fmt = "png"
    elif kind == "sfx":
        data, details = _make_sfx(seed)
        fmt = "wav"
    elif kind == "music":
        data, details = _make_music(seed)
        fmt = "wav"
    else:
        data, details = _make_level(seed)
        fmt = "json"
    path = _write_atomic(out_path, data)
    return {
        "schema": SCHEMA,
        "ok": True,
        "command": COMMAND,
        "kind": kind,
        "seed": seed,
        "path": path,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "format": fmt,
        "details": details,
    }
