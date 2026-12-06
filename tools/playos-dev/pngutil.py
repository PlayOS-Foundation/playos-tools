"""
pngutil.py — minimal, dependency-free PNG reader/writer for the dev tooling.

Supports 8-bit RGB (colour type 2) and RGBA (colour type 6), non-interlaced
files, which is what the PlayOS shell produces (RGBA8). Decoding returns RGBA8
rows; the writer emits RGBA8. Unsupported files raise PngError with a clear
message.

SPDX-License-Identifier: MIT
"""

import struct
import zlib

PNG_SIG = b"\x89PNG\r\n\x1a\n"


class PngError(Exception):
    pass


def _chunks(data):
    pos = 8
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        if len(body) != length:
            raise PngError("truncated PNG chunk")
        yield ctype, body
        pos += 12 + length
        if ctype == b"IEND":
            return
    raise PngError("missing IEND")


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def read_png(path):
    """Return (width, height, rgba_bytes)."""
    with open(path, "rb") as f:
        data = f.read()
    if not data.startswith(PNG_SIG):
        raise PngError("not a PNG file")

    ihdr = None
    idat = bytearray()
    for ctype, body in _chunks(data):
        if ctype == b"IHDR":
            ihdr = body
        elif ctype == b"IDAT":
            idat += body
        elif ctype == b"IEND":
            break
    if ihdr is None or len(ihdr) < 13:
        raise PngError("missing IHDR")
    w, h, depth, color, comp, filt, interlace = struct.unpack(">IIBBBBB", ihdr[:13])
    if depth != 8:
        raise PngError(f"unsupported bit depth {depth} (need 8)")
    if color not in (2, 6):
        raise PngError(f"unsupported colour type {color} (need RGB/RGBA)")
    if comp != 0 or filt != 0:
        raise PngError("unsupported compression/filter method")
    if interlace != 0:
        raise PngError("interlaced PNG is not supported")

    bpp = 3 if color == 2 else 4
    raw = zlib.decompress(bytes(idat))
    stride = w * bpp
    if len(raw) != (stride + 1) * h:
        raise PngError("unexpected decompressed size")

    rows = []
    prev = bytearray(stride)
    pos = 0
    for _ in range(h):
        ftype = raw[pos]
        pos += 1
        line = bytearray(raw[pos:pos + stride])
        pos += stride
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            x = line[i]
            if ftype == 0:
                v = x
            elif ftype == 1:
                v = x + a
            elif ftype == 2:
                v = x + b
            elif ftype == 3:
                v = x + ((a + b) >> 1)
            elif ftype == 4:
                v = x + _paeth(a, b, c)
            else:
                raise PngError(f"bad filter type {ftype}")
            line[i] = v & 0xFF
        rows.append(bytes(line))
        prev = line

    rgba = bytearray(w * h * 4)
    out = 0
    for line in rows:
        if bpp == 4:
            rgba[out:out + w * 4] = line
            out += w * 4
        else:
            for i in range(0, len(line), 3):
                rgba[out] = line[i]
                rgba[out + 1] = line[i + 1]
                rgba[out + 2] = line[i + 2]
                rgba[out + 3] = 255
                out += 4
    return w, h, bytes(rgba)


def _write_chunk(out, ctype, body):
    out += struct.pack(">I", len(body)) + ctype + body
    out += struct.pack(">I", zlib.crc32(ctype + body) & 0xFFFFFFFF)


def write_png(path, w, h, rgba):
    if len(rgba) != w * h * 4:
        raise PngError("pixel buffer size does not match dimensions")
    raw = bytearray()
    stride = w * 4
    for y in range(h):
        raw.append(0)  # filter none
        raw += rgba[y * stride:(y + 1) * stride]
    out = bytearray(PNG_SIG)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    _write_chunk(out, b"IHDR", ihdr)
    _write_chunk(out, b"IDAT", zlib.compress(bytes(raw), 6))
    _write_chunk(out, b"IEND", b"")
    with open(path, "wb") as f:
        f.write(out)


def crop(rgba, w, h, box):
    """Crop to (x, y, cw, ch); clamps the box to the image."""
    x, y, cw, ch = box
    if cw <= 0 or ch <= 0:
        raise PngError("crop width/height must be positive")
    x = max(0, min(x, w))
    y = max(0, min(y, h))
    cw = min(cw, w - x)
    ch = min(ch, h - y)
    if cw <= 0 or ch <= 0:
        raise PngError("crop box is outside the image")
    out = bytearray(cw * ch * 4)
    for row in range(ch):
        src = ((y + row) * w + x) * 4
        dst = row * cw * 4
        out[dst:dst + cw * 4] = rgba[src:src + cw * 4]
    return cw, ch, bytes(out)


def diff(a, b, tolerance=0):
    """Return (changed_pixels, diff_rgba). Sizes must match."""
    if len(a) != len(b):
        raise PngError("images differ in size")
    out = bytearray(len(a))
    changed = 0
    for i in range(0, len(a), 4):
        d = max(abs(a[i] - b[i]), abs(a[i + 1] - b[i + 1]),
                abs(a[i + 2] - b[i + 2]))
        if d > tolerance:
            out[i:i + 4] = b"\xff\x00\x00\xff"
            changed += 1
        else:
            g = (a[i] + a[i + 1] + a[i + 2]) // 3
            out[i:i + 4] = bytes((g, g, g, 255))
    return changed, bytes(out)
