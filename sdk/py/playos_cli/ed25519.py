# SPDX-License-Identifier: MIT
"""Pure-Python RFC 8032 Ed25519 (stdlib hashlib only) with streaming helpers.

Used by the PlayOS package/store tooling so signing/verification works without
third-party Python packages (CI is stdlib-only). Ed25519 signing is deterministic.
"""

import hashlib

P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = (-121665 * pow(121666, P - 2, P)) % P
I = pow(2, (P - 1) // 4, P)

_BX = 15112221349535400772501151409588531511454012693041857206046113283949847762202
_BY = 46316835694926478169428394003475163141307993866256225615783033603165251855960
B = (_BX, _BY, 1, (_BX * _BY) % P)
IDENTITY = (0, 1, 1, 0)


def _inv(x):
    return pow(x, P - 2, P)


def _point_add(p1, p2):
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = ((y1 - x1) * (y2 - x2)) % P
    b = ((y1 + x1) * (y2 + x2)) % P
    c = (2 * t1 * t2 * D) % P
    d = (2 * z1 * z2) % P
    e = (b - a) % P
    f = (d - c) % P
    g = (d + c) % P
    h = (b + a) % P
    return ((e * f) % P, (g * h) % P, (f * g) % P, (e * h) % P)


def _point_mul(scalar, point):
    result = IDENTITY
    addend = point
    k = scalar
    while k > 0:
        if k & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        k >>= 1
    return result


def _point_compress(pt):
    x, y, z, _ = pt
    zi = _inv(z)
    x = (x * zi) % P
    y = (y * zi) % P
    out = bytearray(y.to_bytes(32, "little"))
    if x & 1:
        out[31] |= 0x80
    return bytes(out)


def _point_decompress(data):
    if not isinstance(data, (bytes, bytearray)) or len(data) != 32:
        return None
    y_bytes = bytearray(data)
    sign = y_bytes[31] >> 7
    y_bytes[31] &= 0x7F
    y = int.from_bytes(y_bytes, "little")
    if y >= P:
        return None
    y2 = (y * y) % P
    u = (y2 - 1) % P
    v = (D * y2 + 1) % P
    x2 = (u * _inv(v)) % P
    x = pow(x2, (P + 3) // 8, P)
    if (x * x) % P != x2:
        x = (x * I) % P
    if (x * x) % P != x2:
        return None
    if (x & 1) != sign:
        x = (-x) % P
    return (x, y, 1, (x * y) % P)


def _clamp(h32):
    ba = bytearray(h32)
    ba[0] &= 248
    ba[31] &= 127
    ba[31] |= 64
    return int.from_bytes(ba, "little")


def _check_seed(seed):
    if not isinstance(seed, (bytes, bytearray)) or len(seed) != 32:
        raise ValueError("Ed25519 seed must be 32 bytes")


def public_key(seed):
    """Derive the 32-byte Ed25519 public key from a 32-byte seed."""
    _check_seed(seed)
    h = hashlib.sha512(bytes(seed)).digest()
    a = _clamp(h[:32])
    return _point_compress(_point_mul(a, B))


def sign(seed, message):
    """Sign a bytes message; return the raw 64-byte signature."""
    _check_seed(seed)
    message = bytes(message)
    h = hashlib.sha512(bytes(seed)).digest()
    a = _clamp(h[:32])
    prefix = h[32:]
    pub = _point_compress(_point_mul(a, B))
    r = int.from_bytes(hashlib.sha512(prefix + message).digest(), "little") % L
    r_point = _point_compress(_point_mul(r, B))
    k = int.from_bytes(hashlib.sha512(r_point + pub + message).digest(),
                       "little") % L
    s = (r + k * a) % L
    return r_point + s.to_bytes(32, "little")


def verify(public, signature, message):
    """Verify a raw 64-byte Ed25519 signature over a bytes message."""
    if not isinstance(signature, (bytes, bytearray)) or len(signature) != 64:
        return False
    if not isinstance(public, (bytes, bytearray)) or len(public) != 32:
        return False
    message = bytes(message)
    r_bytes = bytes(signature[:32])
    s = int.from_bytes(signature[32:], "little")
    if s >= L:
        return False
    a_pt = _point_decompress(public)
    r_pt = _point_decompress(r_bytes)
    if a_pt is None or r_pt is None:
        return False
    k = int.from_bytes(
        hashlib.sha512(r_bytes + bytes(public) + message).digest(), "little") % L
    left = _point_mul(s, B)
    right = _point_add(r_pt, _point_mul(k, a_pt))
    return _point_compress(left) == _point_compress(right)


def _check_chunks_factory(chunks_factory):
    if not callable(chunks_factory):
        raise ValueError("chunks_factory must be callable returning an iterable of bytes")


def sign_stream(seed, chunks_factory):
    """Sign a streamed message.

    `chunks_factory` is called twice (Ed25519 needs two message hashes) and must
    return a fresh iterable of byte chunks each time.
    """
    _check_seed(seed)
    _check_chunks_factory(chunks_factory)
    h = hashlib.sha512(bytes(seed)).digest()
    a = _clamp(h[:32])
    prefix = h[32:]
    pub = _point_compress(_point_mul(a, B))

    hasher = hashlib.sha512()
    hasher.update(prefix)
    for chunk in chunks_factory():
        if chunk:
            hasher.update(chunk)
    r = int.from_bytes(hasher.digest(), "little") % L
    r_point = _point_compress(_point_mul(r, B))

    hasher = hashlib.sha512()
    hasher.update(r_point)
    hasher.update(pub)
    for chunk in chunks_factory():
        if chunk:
            hasher.update(chunk)
    k = int.from_bytes(hasher.digest(), "little") % L
    s = (r + k * a) % L
    return r_point + s.to_bytes(32, "little")


def verify_stream(public, signature, chunks_factory):
    """Verify a raw 64-byte Ed25519 signature over a streamed message."""
    if not isinstance(signature, (bytes, bytearray)) or len(signature) != 64:
        return False
    if not isinstance(public, (bytes, bytearray)) or len(public) != 32:
        return False
    _check_chunks_factory(chunks_factory)
    r_bytes = bytes(signature[:32])
    s = int.from_bytes(signature[32:], "little")
    if s >= L:
        return False
    a_pt = _point_decompress(public)
    r_pt = _point_decompress(r_bytes)
    if a_pt is None or r_pt is None:
        return False
    hasher = hashlib.sha512()
    hasher.update(r_bytes)
    hasher.update(bytes(public))
    for chunk in chunks_factory():
        if chunk:
            hasher.update(chunk)
    k = int.from_bytes(hasher.digest(), "little") % L
    left = _point_mul(s, B)
    right = _point_add(r_pt, _point_mul(k, a_pt))
    return _point_compress(left) == _point_compress(right)
