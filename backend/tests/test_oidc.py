"""OIDC bearer-token tests: JWT verification, userinfo fallback, groups, bypass."""
import json
import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

ISSUER = "https://passkey.bitrail.com"
AUDIENCE = "vget"
KID = "test-rs256"


def _rsa():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key, key.public_key()


PRIVATE_KEY, PUBLIC_KEY = _rsa()
OTHER_PRIVATE, _ = _rsa()


def _jwks() -> dict[str, Any]:
    jwk = json.loads(RSAAlgorithm.to_jwk(PUBLIC_KEY))
    jwk.update({"use": "sig", "kid": KID, "alg": "RS256"})
    return {"keys": [jwk]}


def _metadata() -> dict[str, Any]:
    return {
        "issuer": ISSUER,
        "jwks_uri": f"{ISSUER}/jwks.json",
        "userinfo_endpoint": f"{ISSUER}/api/oidc/userinfo",
        "authorization_endpoint": f"{ISSUER}/api/oidc/authorization",
        "token_endpoint": f"{ISSUER}/api/oidc/token",
    }


def _sign(claims: dict[str, Any], *, key=PRIVATE_KEY, kid: str = KID) -> str:
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


def _base_claims(**extra: Any) -> dict[str, Any]:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "11111111-1111-4111-8111-111111111111",
        "email": "schwim@bitrail.com",
        "preferred_username": "schwim@bitrail.com",
        "groups": ["vget"],
        "iat": now,
        "exp": now + 3600,
    }
    claims.update(extra)
    return claims


def _fresh_app(monkeypatch, tmp_path, **env):
    for k in (
        "VGET_ROOT_PATH",
        "VGET_JOB_TTL_SECONDS",
        "VGET_CLEANUP_INTERVAL_SECONDS",
        "VGET_MAX_WORK_BYTES",
        "VGET_OIDC_ISSUER",
        "VGET_OIDC_AUDIENCE",
        "VGET_OIDC_ALLOWED_GROUPS",
        "VGET_DEV_AUTH_BYPASS",
        "VGET_YTDLP_DIR",
    ):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("VGET_WORK_DIR", str(tmp_path / "work"))
    monkeypatch.setenv("VGET_DEV_AUTH_BYPASS", "false")
    monkeypatch.setenv("VGET_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("VGET_OIDC_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("VGET_OIDC_ALLOWED_GROUPS", "vget,admins")
    for k, v in env.items():
        monkeypatch.setenv(k, v)

    from app import auth, config, main

    config.get_settings.cache_clear()
    auth.reset_oidc_cache()

    userinfo_by_token: dict[str, dict[str, Any]] = {}

    def fake_fetch(url: str, *, headers=None, timeout=5.0):
        if url.endswith("/.well-known/openid-configuration"):
            return _metadata()
        if url.endswith("/jwks.json"):
            return _jwks()
        if url.endswith("/api/oidc/userinfo"):
            authz = (headers or {}).get("Authorization", "")
            token = authz.removeprefix("Bearer ").strip()
            if token in userinfo_by_token:
                return userinfo_by_token[token]
            raise __import__("requests").HTTPError(
                response=type("R", (), {"status_code": 401})()
            )
        raise AssertionError(f"unexpected OIDC URL {url}")

    monkeypatch.setattr(auth, "fetch_json", fake_fetch)

    import importlib

    importlib.reload(main)
    # Reload recreates get_settings cache usage; keep auth patched on the live module.
    monkeypatch.setattr(auth, "fetch_json", fake_fetch)
    return main, auth, userinfo_by_token


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_healthz_unauthenticated(monkeypatch, tmp_path):
    main, _, _ = _fresh_app(monkeypatch, tmp_path)
    with TestClient(main.app) as c:
        r = c.get("/healthz")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True
        assert body["yt_dlp_version"]


def test_missing_bearer_token(monkeypatch, tmp_path):
    main, _, _ = _fresh_app(monkeypatch, tmp_path)
    with TestClient(main.app) as c:
        r = c.post("/jobs", json={"url": "https://example.invalid/v"})
        assert r.status_code == 401
        assert "Missing bearer token" in r.json()["detail"]
        assert c.get("/auth/me").status_code == 401


def test_valid_oidc_jwt(monkeypatch, tmp_path):
    main, _, _ = _fresh_app(monkeypatch, tmp_path)
    token = _sign(_base_claims())
    with TestClient(main.app) as c:
        me = c.get("/auth/me", headers=_auth_header(token))
        assert me.status_code == 200, me.text
        assert me.json()["email"] == "schwim@bitrail.com"


def test_valid_jwt_client_id_without_aud(monkeypatch, tmp_path):
    main, _, _ = _fresh_app(monkeypatch, tmp_path)
    claims = _base_claims()
    del claims["aud"]
    claims["client_id"] = AUDIENCE
    token = _sign(claims)
    with TestClient(main.app) as c:
        me = c.get("/auth/me", headers=_auth_header(token))
        assert me.status_code == 200, me.text


def test_admins_group_allowed(monkeypatch, tmp_path):
    main, _, _ = _fresh_app(monkeypatch, tmp_path)
    token = _sign(_base_claims(groups=["admins"]))
    with TestClient(main.app) as c:
        assert c.get("/auth/me", headers=_auth_header(token)).status_code == 200


def test_expired_jwt(monkeypatch, tmp_path):
    main, _, _ = _fresh_app(monkeypatch, tmp_path)
    now = int(time.time())
    token = _sign(_base_claims(iat=now - 120, exp=now - 60))
    with TestClient(main.app) as c:
        r = c.get("/auth/me", headers=_auth_header(token))
        assert r.status_code == 401
        assert "expired" in r.json()["detail"].lower()


def test_wrong_issuer(monkeypatch, tmp_path):
    main, _, _ = _fresh_app(monkeypatch, tmp_path)
    token = _sign(_base_claims(iss="https://evil.example"))
    with TestClient(main.app) as c:
        r = c.get("/auth/me", headers=_auth_header(token))
        assert r.status_code == 401
        assert "issuer" in r.json()["detail"].lower()


def test_wrong_audience(monkeypatch, tmp_path):
    main, _, _ = _fresh_app(monkeypatch, tmp_path)
    token = _sign(_base_claims(aud="other-client"))
    with TestClient(main.app) as c:
        r = c.get("/auth/me", headers=_auth_header(token))
        assert r.status_code == 401
        assert "audience" in r.json()["detail"].lower()


def test_unauthorized_group(monkeypatch, tmp_path):
    main, _, _ = _fresh_app(monkeypatch, tmp_path)
    token = _sign(_base_claims(groups=["users"]))
    with TestClient(main.app) as c:
        r = c.get("/auth/me", headers=_auth_header(token))
        assert r.status_code == 403
        assert "not authorized" in r.json()["detail"].lower()


def test_wrong_signing_key_rejected(monkeypatch, tmp_path):
    main, _, _ = _fresh_app(monkeypatch, tmp_path)
    token = _sign(_base_claims(), key=OTHER_PRIVATE)
    with TestClient(main.app) as c:
        r = c.get("/auth/me", headers=_auth_header(token))
        assert r.status_code == 401


def test_opaque_access_token_uses_userinfo(monkeypatch, tmp_path):
    main, _, userinfo = _fresh_app(monkeypatch, tmp_path)
    opaque = "authelia_at_opaque_test_token"
    userinfo[opaque] = {
        "sub": "11111111-1111-4111-8111-111111111111",
        "email": "schwim@bitrail.com",
        "preferred_username": "schwim@bitrail.com",
        "groups": ["vget"],
    }
    with TestClient(main.app) as c:
        me = c.get("/auth/me", headers=_auth_header(opaque))
        assert me.status_code == 200, me.text
        assert me.json()["email"] == "schwim@bitrail.com"


def test_opaque_token_unauthorized_group(monkeypatch, tmp_path):
    main, _, userinfo = _fresh_app(monkeypatch, tmp_path)
    opaque = "authelia_at_no_group"
    userinfo[opaque] = {
        "sub": "abc",
        "email": "nobody@bitrail.com",
        "groups": ["users"],
    }
    with TestClient(main.app) as c:
        r = c.get("/auth/me", headers=_auth_header(opaque))
        assert r.status_code == 403


def test_opaque_token_invalid_userinfo(monkeypatch, tmp_path):
    main, _, _ = _fresh_app(monkeypatch, tmp_path)
    with TestClient(main.app) as c:
        r = c.get("/auth/me", headers=_auth_header("authelia_at_bogus"))
        assert r.status_code == 401


def test_jwt_without_groups_falls_back_to_userinfo(monkeypatch, tmp_path):
    """Authelia 4.39 ID/access JWTs omit groups unless a claims policy adds them."""
    main, _, userinfo = _fresh_app(monkeypatch, tmp_path)
    claims = _base_claims()
    del claims["groups"]
    del claims["email"]
    token = _sign(claims)
    userinfo[token] = {
        "sub": claims["sub"],
        "email": "schwim@bitrail.com",
        "groups": ["admins"],
    }
    with TestClient(main.app) as c:
        me = c.get("/auth/me", headers=_auth_header(token))
        assert me.status_code == 200, me.text
        assert me.json()["email"] == "schwim@bitrail.com"


def test_userinfo_cache_avoids_repeat_calls(monkeypatch, tmp_path):
    main, auth, userinfo = _fresh_app(monkeypatch, tmp_path)
    opaque = "authelia_at_cached"
    userinfo[opaque] = {
        "sub": "abc",
        "email": "schwim@bitrail.com",
        "groups": ["vget"],
    }
    calls = {"n": 0}
    original = auth.fetch_json

    def counting(url, *, headers=None, timeout=5.0):
        if url.endswith("/userinfo"):
            calls["n"] += 1
        return original(url, headers=headers, timeout=timeout)

    monkeypatch.setattr(auth, "fetch_json", counting)
    with TestClient(main.app) as c:
        assert c.get("/auth/me", headers=_auth_header(opaque)).status_code == 200
        assert c.get("/auth/me", headers=_auth_header(opaque)).status_code == 200
    assert calls["n"] == 1


def test_query_token_accepted(monkeypatch, tmp_path):
    main, _, _ = _fresh_app(monkeypatch, tmp_path)
    token = _sign(_base_claims())
    with TestClient(main.app) as c:
        r = c.get(f"/auth/me?token={token}")
        assert r.status_code == 200


def test_dev_auth_bypass(monkeypatch, tmp_path):
    main, _, _ = _fresh_app(monkeypatch, tmp_path, VGET_DEV_AUTH_BYPASS="true")
    with TestClient(main.app) as c:
        me = c.get("/auth/me")
        assert me.status_code == 200
        assert me.json()["email"] == "dev@local"
        r = c.post("/jobs", json={"url": "https://example.invalid/v"})
        # Bypass skips OIDC; job creation may still fail later in yt-dlp, but
        # must not be 401.
        assert r.status_code != 401


def test_dev_auth_bypass_healthz(monkeypatch, tmp_path):
    main, _, _ = _fresh_app(monkeypatch, tmp_path, VGET_DEV_AUTH_BYPASS="true")
    with TestClient(main.app) as c:
        body = c.get("/healthz").json()
        assert body["ok"] is True
        assert body["yt_dlp_version"]


def test_default_oidc_settings(monkeypatch):
    monkeypatch.delenv("VGET_OIDC_ISSUER", raising=False)
    monkeypatch.delenv("VGET_OIDC_AUDIENCE", raising=False)
    monkeypatch.delenv("VGET_OIDC_ALLOWED_GROUPS", raising=False)
    from app.config import Settings

    s = Settings(_env_file=None)
    assert s.oidc_issuer == "https://passkey.bitrail.com"
    assert s.oidc_audience == "vget"
    assert s.allowed_groups == {"vget", "admins"}
