# VGet Flutter client

Cross-platform downloader UI. Sign in with Authelia at
`https://passkey.bitrail.com` (public PKCE client `vget`), then talk to the
backend with `Authorization: Bearer <access_token>`.

## Auth

- Authorization Code + PKCE (`S256`)
- Scopes: `openid profile email groups offline_access`
- Desktop: system browser + loopback `http://127.0.0.1:8765/callback`
- Mobile: `vget://auth/callback`
- Web: redirect back to the app URL (register that URI on the Authelia client,
  or pass `--dart-define=VGET_OIDC_REDIRECT_URI=...`)
- Tokens (`access_token`, `refresh_token`, `id_token`, `expires_at`) are stored
  and refreshed silently before expiry and once after HTTP 401
- Optional gateway key: `--dart-define=VGET_API_KEY=...` still sends `X-API-Key`

```bash
flutter pub get
flutter run -d chrome
flutter build web
```
