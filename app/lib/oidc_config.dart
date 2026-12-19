/// Authelia OIDC settings for the public PKCE client `vget`.
///
/// Override at build time:
///   --dart-define=VGET_OIDC_ISSUER=https://passkey.bitrail.com
///   --dart-define=VGET_OIDC_CLIENT_ID=vget
///   --dart-define=VGET_OIDC_REDIRECT_URI=https://app.example/callback
library;

const String oidcIssuer = String.fromEnvironment(
  'VGET_OIDC_ISSUER',
  defaultValue: 'https://passkey.bitrail.com',
);

const String oidcClientId = String.fromEnvironment(
  'VGET_OIDC_CLIENT_ID',
  defaultValue: 'vget',
);

const String oidcRedirectUriOverride = String.fromEnvironment(
  'VGET_OIDC_REDIRECT_URI',
);

const String oidcScopes = 'openid profile email groups offline_access';

const String desktopRedirectUri = 'http://127.0.0.1:8765/callback';
const String mobileRedirectUri = 'vget://auth/callback';
const int desktopLoopbackPort = 8765;

String get oidcDiscoveryUrl =>
    '${oidcIssuer.replaceAll(RegExp(r'/+$'), '')}/.well-known/openid-configuration';

String get oidcAuthorizationEndpoint =>
    '${oidcIssuer.replaceAll(RegExp(r'/+$'), '')}/api/oidc/authorization';

String get oidcTokenEndpoint =>
    '${oidcIssuer.replaceAll(RegExp(r'/+$'), '')}/api/oidc/token';

String get oidcUserinfoEndpoint =>
    '${oidcIssuer.replaceAll(RegExp(r'/+$'), '')}/api/oidc/userinfo';
