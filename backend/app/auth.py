"""OIDC bearer-token authentication against Authelia (or any OIDC issuer).

Authelia 4.39 token behaviour (passkey.bitrail.com)
-------------------------------------------------
* Access tokens are **opaque by default** (`access_token_signed_response_alg`
  defaults to ``none``). They look like ``authelia_at_…`` and are not JWTs.
* ID tokens are RS256 JWTs, but 4.39 ID tokens carry only the minimal OIDC
  claims by default. ``groups``, ``email`` and ``preferred_username`` are
  **not** in the ID token unless a claims policy puts them there.
* The ``groups`` scope makes group membership available at
  ``/api/oidc/userinfo``, which is the stable contract Authelia recommends.

Verification strategy used here
-------------------------------
1. If the bearer value is a compact JWT, verify it with the issuer JWKS
   (RS256): signature, ``iss``, ``exp``, and ``aud`` **or** ``client_id``
   matching ``VGET_OIDC_AUDIENCE``.
2. If that JWT already contains a ``groups`` claim, authorize from it.
3. Otherwise (opaque access token, or JWT without ``groups``) call
   ``/api/oidc/userinfo`` with the same bearer token and a short TTL cache.
   Userinfo both proves the access token is live and returns ``groups`` /
   ``email`` / ``preferred_username``.
4. The caller must belong to at least one of ``VGET_OIDC_ALLOWED_GROUPS``.

The Flutter client sends the **access token** as ``Authorization: Bearer``.
``VGET_DEV_AUTH_BYPASS=true`` short-circuits all of the above for local dev.
``/healthz`` stays unauthenticated.
"""
from __future__ import annotations

import hashlib
import logging
import threading
import time
from typing import Any

import jwt
import requests
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt.algorithms import RSAAlgorithm

from .config import Settings, get_settings

log = logging.getLogger("vget.auth")

_bearer = HTTPBearer(auto_error=False)
DEV_USER = "dev@local"

_lock = threading.Lock()
_metadata: dict[str, Any] | None = None
_metadata_issuer: str | None = None
_metadata_fetched_at = 0.0
_jwks: dict[str, Any] | None = None
_jwks_uri: str | None = None
_jwks_fetched_at = 0.0
_userinfo_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def reset_oidc_cache() -> None:
    """Drop discovery, JWKS and userinfo caches (tests / issuer changes)."""
    global _metadata, _metadata_issuer, _metadata_fetched_at
    global _jwks, _jwks_uri, _jwks_fetched_at
    with _lock:
        _metadata = None
        _metadata_issuer = None
        _metadata_fetched_at = 0.0
        _jwks = None
        _jwks_uri = None
        _jwks_fetched_at = 0.0
        _userinfo_cache.clear()


def looks_like_jwt(token: str) -> bool:
    parts = token.split(".")
    return len(parts) == 3 and all(parts)


def _token_cache_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def fetch_json(url: str, *, headers: dict[str, str] | None = None, timeout: float = 5.0) -> Any:
    """GET JSON. Isolated so tests can stub issuer HTTP without the network."""
    resp = requests.get(url, headers=headers, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def get_oidc_metadata(settings: Settings) -> dict[str, Any]:
    """Return (and cache) the issuer discovery document."""
    global _metadata, _metadata_issuer, _metadata_fetched_at
    issuer = settings.oidc_issuer_normalized
    now = time.time()
    with _lock:
        if (
            _metadata is not None
            and _metadata_issuer == issuer
            and now - _metadata_fetched_at < settings.oidc_jwks_cache_seconds
        ):
            return _metadata
    url = f"{issuer}/.well-known/openid-configuration"
    try:
        data = fetch_json(url)
    except Exception as exc:
        log.warning("OIDC discovery failed for %s: %s", url, exc)
        raise HTTPException(status_code=503, detail="OIDC discovery unavailable") from exc
    if not isinstance(data, dict) or data.get("issuer", "").rstrip("/") != issuer:
        raise HTTPException(status_code=503, detail="OIDC discovery issuer mismatch")
    with _lock:
        _metadata = data
        _metadata_issuer = issuer
        _metadata_fetched_at = time.time()
    return data


def get_jwks(settings: Settings) -> dict[str, Any]:
    """Return (and cache) the issuer JWKS document."""
    global _jwks, _jwks_uri, _jwks_fetched_at
    meta = get_oidc_metadata(settings)
    jwks_uri = meta.get("jwks_uri") or f"{settings.oidc_issuer_normalized}/jwks.json"
    now = time.time()
    with _lock:
        if (
            _jwks is not None
            and _jwks_uri == jwks_uri
            and now - _jwks_fetched_at < settings.oidc_jwks_cache_seconds
        ):
            return _jwks
    try:
        data = fetch_json(jwks_uri)
    except Exception as exc:
        log.warning("OIDC JWKS fetch failed for %s: %s", jwks_uri, exc)
        raise HTTPException(status_code=503, detail="OIDC JWKS unavailable") from exc
    if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
        raise HTTPException(status_code=503, detail="OIDC JWKS invalid")
    with _lock:
        _jwks = data
        _jwks_uri = jwks_uri
        _jwks_fetched_at = time.time()
    return data


def _rsa_key_for_jwt(token: str, settings: Settings):
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Invalid token") from exc
    kid = header.get("kid")
    alg = header.get("alg")
    if alg != "RS256":
        raise HTTPException(status_code=401, detail="Invalid token")
    keys = get_jwks(settings).get("keys") or []
    matched = None
    for jwk in keys:
        if kid and jwk.get("kid") == kid:
            matched = jwk
            break
        if not kid and jwk.get("kty") == "RSA" and matched is None:
            matched = jwk
    if matched is None:
        raise HTTPException(status_code=401, detail="Invalid token")
    try:
        return RSAAlgorithm.from_jwk(matched)
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid token") from exc


def _audience_ok(claims: dict[str, Any], audience: str) -> bool:
    aud = claims.get("aud")
    if isinstance(aud, str) and aud == audience:
        return True
    if isinstance(aud, (list, tuple)) and audience in aud:
        return True
    client_id = claims.get("client_id")
    return isinstance(client_id, str) and client_id == audience


def _groups_from(claims: dict[str, Any] | None) -> list[str] | None:
    if not claims or "groups" not in claims:
        return None
    raw = claims["groups"]
    if raw is None:
        return []
    if isinstance(raw, str):
        return [g for g in raw.replace(",", " ").split() if g]
    if isinstance(raw, (list, tuple)):
        return [str(g) for g in raw if str(g).strip()]
    return []


def identity_from_claims(claims: dict[str, Any]) -> str:
    for key in ("email", "preferred_username", "sub"):
        value = claims.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    raise HTTPException(status_code=401, detail="Token missing subject")


def _require_allowed_group(claims: dict[str, Any], settings: Settings) -> None:
    allowed = settings.allowed_groups
    if not allowed:
        return
    groups = _groups_from(claims)
    if groups is None:
        raise HTTPException(status_code=403, detail="Account not authorized")
    if allowed.isdisjoint(groups):
        raise HTTPException(status_code=403, detail="Account not authorized")


def verify_jwt(token: str, settings: Settings) -> dict[str, Any]:
    """Verify a compact RS256 JWT against the issuer JWKS."""
    issuer = settings.oidc_issuer_normalized
    try:
        signing_key = _rsa_key_for_jwt(token, settings)
        claims = jwt.decode(
            token,
            signing_key,
            algorithms=["RS256"],
            issuer=issuer,
            leeway=30,
            options={
                "require": ["exp", "iss"],
                "verify_aud": False,  # aud OR client_id, checked below
            },
        )
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=401, detail="Token expired") from exc
    except jwt.InvalidIssuerError as exc:
        raise HTTPException(status_code=401, detail="Token issuer mismatch") from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Invalid token") from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid token") from exc

    if not _audience_ok(claims, settings.oidc_audience):
        raise HTTPException(status_code=401, detail="Token audience mismatch")
    return claims


def fetch_userinfo(token: str, settings: Settings) -> dict[str, Any]:
    """Resolve an access token via the issuer userinfo endpoint, with TTL cache."""
    ttl = max(0, settings.oidc_userinfo_cache_seconds)
    key = _token_cache_key(token)
    now = time.time()
    if ttl:
        with _lock:
            hit = _userinfo_cache.get(key)
            if hit and hit[0] > now:
                return hit[1]

    meta = get_oidc_metadata(settings)
    userinfo_url = meta.get("userinfo_endpoint") or (
        f"{settings.oidc_issuer_normalized}/api/oidc/userinfo"
    )
    try:
        data = fetch_json(
            userinfo_url,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else 401
        if status in (401, 403):
            raise HTTPException(status_code=401, detail="Invalid token") from exc
        raise HTTPException(status_code=503, detail="OIDC userinfo unavailable") from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid token") from exc

    if not isinstance(data, dict):
        raise HTTPException(status_code=401, detail="Invalid token")

    if ttl:
        with _lock:
            _userinfo_cache[key] = (now + ttl, data)
            # Bound cache size so a flood of unique tokens cannot grow forever.
            if len(_userinfo_cache) > 2048:
                expired = [k for k, (exp, _) in _userinfo_cache.items() if exp <= now]
                for k in expired:
                    _userinfo_cache.pop(k, None)
    return data


def authenticate_bearer(token: str, settings: Settings) -> str:
    """Validate a bearer token and return the caller's identity (email)."""
    claims: dict[str, Any]
    if looks_like_jwt(token):
        claims = verify_jwt(token, settings)
        if _groups_from(claims) is None:
            # Authelia 4.39 ID tokens and default JWT access tokens omit groups.
            # Userinfo needs an access token; if this JWT is an ID token the
            # call fails and the request is rejected.
            userinfo = fetch_userinfo(token, settings)
            claims = {**claims, **userinfo}
    else:
        # Opaque Authelia access token (the 4.39 default).
        claims = fetch_userinfo(token, settings)

    _require_allowed_group(claims, settings)
    return identity_from_claims(claims)


def get_current_user(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    settings: Settings = Depends(get_settings),
) -> str:
    """Resolve the caller from a bearer token (or `?token=` for SSE/file URLs)."""
    if settings.dev_auth_bypass:
        return DEV_USER

    token = creds.credentials if creds else request.query_params.get("token")
    if not token:
        raise HTTPException(status_code=401, detail="Missing bearer token")
    return authenticate_bearer(token, settings)
