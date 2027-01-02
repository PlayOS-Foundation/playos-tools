# SPDX-License-Identifier: MIT
"""PlayOS publisher CLI authentication (Sprint 126).

`playos auth login` uses the OAuth 2.0 Device Authorization Grant (RFC 8628)
against the public `playos-cli` Keycloak client: no client secret, no loopback
redirect listener. Tokens are cached in `$XDG_CONFIG_HOME/playos/auth.json`
(fallback `~/.config/playos/auth.json`) with mode 0600 in a 0700 directory and
are never printed.
"""

import base64
import json
import os
import re
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from .errors import CliError

CACHE_VERSION = 1
DEFAULT_CLIENT_ID = "playos-cli"
DEFAULT_ISSUER = "https://auth.playos.dev"
DEFAULT_STORE = "https://store.playos.dev"
DEFAULT_SCOPE = "openid profile email"
DEVICE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
TOKEN_REFRESH_MARGIN = 30


def config_dir(env=None):
    env = os.environ if env is None else env
    xdg = (env.get("XDG_CONFIG_HOME") or "").strip()
    if xdg:
        base = os.path.expanduser(xdg)
    else:
        home = env.get("HOME") or os.path.expanduser("~")
        base = os.path.join(home, ".config")
    return os.path.join(base, "playos")


def cache_path(env=None):
    return os.path.join(config_dir(env), "auth.json")


def realm_base(issuer):
    raw = (issuer or DEFAULT_ISSUER).strip().rstrip("/")
    if not raw:
        raw = DEFAULT_ISSUER
    parts = urllib.parse.urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise CliError(f"invalid issuer URL: {issuer!r}", code="usage",
                       exit_code=2, hint=f"use {DEFAULT_ISSUER} or another https origin")
    if "/realms/" in parts.path:
        return raw
    return raw + "/realms/playos"


def issuer_origin(issuer):
    raw = (issuer or DEFAULT_ISSUER).strip().rstrip("/")
    parts = urllib.parse.urlsplit(raw)
    origin = f"{parts.scheme}://{parts.netloc}"
    path = parts.path
    if "/realms/" in path:
        path = path.split("/realms/", 1)[0].rstrip("/")
    return origin + path


def _request(url, data=None, timeout=15):
    body = None
    headers = {"Accept": "application/json"}
    if data is not None:
        body = urllib.parse.urlencode(data).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(256 * 1024)
            return resp.status, raw
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read(256 * 1024)
        except Exception:
            raw = b""
        return exc.code, raw
    except Exception as exc:
        raise CliError(f"identity service unreachable: {exc}", code="auth_offline",
                       exit_code=1)


def _json_body(raw):
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return doc if isinstance(doc, dict) else None


def _decode_id_claims(id_token):
    """Decode (unverified display-only) ID token claims: username/subject."""
    if not isinstance(id_token, str) or id_token.count(".") != 2:
        return "", ""
    try:
        payload = id_token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        doc = json.loads(base64.urlsafe_b64decode(payload.encode("ascii")).decode("utf-8"))
    except Exception:
        return "", ""
    if not isinstance(doc, dict):
        return "", ""
    username = doc.get("preferred_username") or doc.get("email") or ""
    subject = doc.get("sub") or ""
    return str(username), str(subject)


def _ensure_dir(path):
    parent = os.path.dirname(path)
    os.makedirs(parent, mode=0o700, exist_ok=True)
    try:
        os.chmod(parent, 0o700)
    except OSError:
        pass


def load_cache(env=None):
    path = cache_path(env)
    try:
        with open(path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(doc, dict) or doc.get("v") != CACHE_VERSION:
        return None
    if not isinstance(doc.get("access_token"), str) or not doc.get("access_token"):
        return None
    return doc


def save_cache(doc, env=None):
    path = cache_path(env)
    _ensure_dir(path)
    payload = json.dumps(doc, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    tmp = path + f".tmp.{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, payload)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def delete_cache(env=None):
    path = cache_path(env)
    try:
        os.unlink(path)
        return True
    except FileNotFoundError:
        return False


def cache_mode_ok(env=None):
    path = cache_path(env)
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
    except OSError:
        return False
    return mode == 0o600


def _device_url(base):
    return base + "/protocol/openid-connect/auth/device"


def _token_url(base):
    return base + "/protocol/openid-connect/token"


def _revoke_url(base):
    return base + "/protocol/openid-connect/revoke"


def login(env=None, issuer=None, store=None, no_browser=False, out=None, sleep=time.sleep,
          timeout=None):
    """Run the device authorization flow and cache the resulting tokens."""
    env = os.environ if env is None else env
    out = sys.stderr if out is None else out
    issuer_val = issuer or env.get("PLAYOS_AUTH_ISSUER") or DEFAULT_ISSUER
    base = realm_base(issuer_val)
    origin = issuer_origin(issuer_val)
    default_store = (store or DEFAULT_STORE).rstrip("/")
    status, raw = _request(_device_url(base), {
        "client_id": DEFAULT_CLIENT_ID,
        "scope": DEFAULT_SCOPE,
    })
    doc = _json_body(raw)
    if status != 200 or not doc or not doc.get("device_code"):
        err = (doc or {}).get("error", f"HTTP {status}")
        raise CliError(f"device authorization request failed: {err}",
                       code="auth_failed", exit_code=1)
    device_code = doc["device_code"]
    user_code = doc.get("user_code", "")
    verify = doc.get("verification_uri_complete") or doc.get("verification_uri") or origin + "/activate"
    interval = max(1, int(doc.get("interval", 5) or 5))
    expires_in = max(1, int(doc.get("expires_in", 600) or 600))
    if timeout is not None:
        expires_in = min(expires_in, max(1, int(timeout)))

    if out:
        try:
            out.write(f"Open {verify}\n")
            out.write(f"and confirm the code: {user_code}\n")
            out.flush()
        except Exception:
            pass
    if not no_browser:
        try:
            webbrowser.open(verify)
        except Exception:
            pass

    deadline = time.monotonic() + expires_in
    while True:
        status, raw = _request(_token_url(base), {
            "grant_type": DEVICE_GRANT_TYPE,
            "device_code": device_code,
            "client_id": DEFAULT_CLIENT_ID,
        })
        doc = _json_body(raw) or {}
        if status == 200 and doc.get("access_token"):
            break
        err = doc.get("error", "")
        if err == "authorization_pending":
            pass
        elif err == "slow_down":
            interval += 5
        elif err == "expired_token":
            raise CliError("device authorization expired; run playos auth login again",
                           code="auth_expired", exit_code=1)
        elif err == "access_denied":
            raise CliError("device authorization was denied", code="auth_denied",
                           exit_code=1)
        elif status not in (400, 401, 403):
            raise CliError(f"token request failed: {err or status}", code="auth_failed",
                           exit_code=1)
        else:
            raise CliError(f"device authorization failed: {err or status}",
                           code="auth_failed", exit_code=1)
        if time.monotonic() + interval > deadline:
            raise CliError("device authorization timed out", code="auth_expired",
                           exit_code=1)
        sleep(interval)

    expires_in_tok = int(doc.get("expires_in", 300) or 300)
    username, subject = _decode_id_claims(doc.get("id_token", ""))
    previous = load_cache(env) or {}
    cache = {
        "v": CACHE_VERSION,
        "issuer": origin,
        "client_id": DEFAULT_CLIENT_ID,
        "access_token": doc["access_token"],
        "refresh_token": doc.get("refresh_token", ""),
        "expires_at": int(time.time()) + expires_in_tok,
        "default_store": store or previous.get("default_store") or DEFAULT_STORE,
        "username": username or previous.get("username", ""),
        "subject": subject or previous.get("subject", ""),
    }
    save_cache(cache, env)
    return summary(cache, env)


def summary(cache, env=None):
    return {
        "ok": True,
        "signed_in": True,
        "issuer": cache.get("issuer", ""),
        "client_id": cache.get("client_id", DEFAULT_CLIENT_ID),
        "username": cache.get("username", ""),
        "subject": cache.get("subject", ""),
        "expires_at": cache.get("expires_at", 0),
        "default_store": cache.get("default_store", DEFAULT_STORE),
        "cache_path": cache_path(env),
        "cache_mode_ok": cache_mode_ok(env),
    }


def status(env=None):
    cache = load_cache(env)
    if cache is None:
        raise CliError("not signed in", code="auth_required", exit_code=1,
                       hint="run: playos auth login")
    out = summary(cache, env)
    now = int(time.time())
    out["expires_in"] = max(0, int(cache.get("expires_at", 0)) - now)
    out["has_refresh_token"] = bool(cache.get("refresh_token"))
    return out


def _refresh(env, cache):
    base = realm_base(cache.get("issuer") or env.get("PLAYOS_AUTH_ISSUER") or DEFAULT_ISSUER)
    refresh_token = cache.get("refresh_token") or ""
    if not refresh_token:
        raise CliError("session expired", code="auth_required", exit_code=1,
                       hint="run: playos auth login")
    status_code, raw = _request(_token_url(base), {
        "grant_type": "refresh_token",
        "client_id": cache.get("client_id") or DEFAULT_CLIENT_ID,
        "refresh_token": refresh_token,
    })
    doc = _json_body(raw) or {}
    if status_code != 200 or not doc.get("access_token"):
        raise CliError("sign-in expired", code="auth_required", exit_code=1,
                       hint="run: playos auth login")
    expires_in = int(doc.get("expires_in", 300) or 300)
    username, subject = _decode_id_claims(doc.get("id_token", ""))
    cache["access_token"] = doc["access_token"]
    if doc.get("refresh_token"):
        cache["refresh_token"] = doc["refresh_token"]
    cache["expires_at"] = int(time.time()) + expires_in
    if username:
        cache["username"] = username
    if subject:
        cache["subject"] = subject
    save_cache(cache, env)
    return cache["access_token"]


def access_token(env=None, force_refresh=False):
    """Return a valid cached access token, refreshing it once when needed."""
    env = os.environ if env is None else env
    cache = load_cache(env)
    if cache is None:
        raise CliError("not signed in", code="auth_required", exit_code=1,
                       hint="run: playos auth login (or pass --token)")
    now = int(time.time())
    expires_at = int(cache.get("expires_at", 0) or 0)
    if not force_refresh and cache.get("access_token") and (expires_at == 0 or now < expires_at - TOKEN_REFRESH_MARGIN):
        return cache["access_token"]
    return _refresh(env, cache)


def logout(env=None):
    env = os.environ if env is None else env
    cache = load_cache(env)
    revoked = False
    if cache:
        refresh_token = cache.get("refresh_token") or ""
        if refresh_token:
            try:
                base = realm_base(cache.get("issuer") or DEFAULT_ISSUER)
                status_code, _ = _request(_revoke_url(base), {
                    "token": refresh_token,
                    "client_id": cache.get("client_id") or DEFAULT_CLIENT_ID,
                    "token_type_hint": "refresh_token",
                }, timeout=5)
                revoked = status_code in (200, 204)
            except Exception:
                revoked = False
    existed = delete_cache(env)
    return {"ok": True, "signed_out": True, "was_signed_in": bool(cache),
            "revoked": revoked, "deleted": existed, "cache_path": cache_path()}
