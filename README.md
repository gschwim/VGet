# VGet

Paste a link, get the media. A cross-platform (macOS / web / mobile) media downloader
built with **Flutter** clients talking to a **yt-dlp** backend.

> Rewrite of the original Kivy desktop app. The old app and its history are preserved on
> the `dev` branch.

## Architecture

```
Flutter client (macOS / web / iOS / Android)
  • URL input + progress + result
  • Authelia OIDC (Authorization Code + PKCE S256) at passkey.bitrail.com
  • Cookie capture (per-platform) for authenticated media
        |  HTTPS (REST + SSE)  Authorization: Bearer <access_token>
        v   Internet -> Nginx (TLS, rate-limit) -> backend
Backend (FastAPI + yt-dlp + ffmpeg)
  • verify Authelia access tokens (JWT via JWKS, or opaque token via /userinfo)
  • require group vget or admins
  • run download jobs, stream progress, serve the file
  • cookies used per-job then deleted; never persisted
```

## Auth (Authelia 4.39)

Issuer: `https://passkey.bitrail.com`  
Client: public PKCE client `vget` (`require_pkce`, `S256`, scopes
`openid profile email groups offline_access`).

**What Authelia 4.39 emits**

- Access tokens are **opaque by default** (`access_token_signed_response_alg = none`),
  typically `authelia_at_…`. They are not JWTs unless the client is configured
  with a signing algorithm.
- ID tokens are RS256 JWTs with the minimal OIDC claims. In 4.39, `groups`,
  `email`, and `preferred_username` are **not** in the ID token unless a claims
  policy adds them.
- With the `groups` scope, group membership is returned by
  `GET /api/oidc/userinfo` using the access token.

**Backend verification**

1. Compact JWT → verify RS256 via issuer JWKS (`iss`, `exp`, `aud` or `client_id`).
2. If the JWT already has `groups`, authorize from the token.
3. Opaque access token, or JWT without `groups` → ` /api/oidc/userinfo` with a
   short TTL cache (default 30s).
4. Caller must be in `vget` or `admins`.

`VGET_DEV_AUTH_BYPASS=true` skips this for local testing. `GET /healthz` needs no auth.

Environment: `VGET_OIDC_ISSUER` (default `https://passkey.bitrail.com`),
`VGET_OIDC_AUDIENCE` (default `vget`), `VGET_OIDC_ALLOWED_GROUPS` (default `vget,admins`).

The Flutter client persists `access_token`, `refresh_token`, `id_token`, and
`expires_at`, refreshes with `offline_access` before expiry and once on HTTP 401,
and still sends `X-API-Key` when built with `--dart-define=VGET_API_KEY=...`.

## Repo layout

| Path        | What |
|-------------|------|
| `backend/`  | FastAPI service wrapping yt-dlp; Dockerfile + docker-compose |
| `app/`      | Flutter client |
| `nix/`      | NixOS module for the backend service |
| `flake.nix` | Nix packages, checks, and dev shells (`backend`, `flutter`) |

## Quick start (backend)

```bash
cd backend
cp .env.example .env            # set VGET_DEV_AUTH_BYPASS=true for local testing
docker compose up --build       # serves on http://localhost:8000

# smoke test (dev bypass on):
curl -s -X POST localhost:8000/jobs \
  -H 'content-type: application/json' \
  -d '{"url":"https://www.youtube.com/watch?v=aqz-KE-bpKQ"}'
# -> {"jobId":"..."}
curl -N localhost:8000/jobs/<jobId>/events     # SSE progress
curl -OJ localhost:8000/jobs/<jobId>/file      # download the result
```

## Status

- Backend job pipeline with Authelia OIDC bearer auth (dev bypass for local runs).
- Flutter client: passkey sign-in, token refresh, cookie capture for authenticated media.
