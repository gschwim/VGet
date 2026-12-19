import 'package:flutter_test/flutter_test.dart';
import 'package:vget/oidc_client.dart';
import 'package:vget/oidc_tokens.dart';
import 'package:vget/pkce.dart';

void main() {
  test('PKCE S256 challenge is unpadded base64url of SHA-256', () {
    const verifier = 'dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk';
    expect(
      pkceChallengeS256(verifier),
      'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM',
    );
  });

  test('createPkcePair uses S256 and a long verifier', () {
    final pair = createPkcePair();
    expect(pair.verifier.length, greaterThanOrEqualTo(43));
    expect(pair.challenge, pkceChallengeS256(pair.verifier));
    expect(pair.challenge.contains('='), isFalse);
  });

  test('beginLogin includes PKCE S256, client_id vget, and offline_access', () {
    final pending = beginLogin(redirectUri: 'http://127.0.0.1:8765/callback');
    final uri = Uri.parse(pending.authorizeUrl);
    expect(uri.queryParameters['client_id'], 'vget');
    expect(uri.queryParameters['code_challenge_method'], 'S256');
    expect(uri.queryParameters['code_challenge'], pending.pkce.challenge);
    expect(uri.queryParameters['redirect_uri'], 'http://127.0.0.1:8765/callback');
    expect(uri.queryParameters['scope'], contains('offline_access'));
    expect(uri.queryParameters['scope'], contains('groups'));
    expect(uri.queryParameters['response_type'], 'code');
  });

  test('parseCallback reads code, state, and error', () {
    final ok = parseCallback(Uri.parse(
        'http://127.0.0.1:8765/callback?code=abc&state=xyz'));
    expect(ok.code, 'abc');
    expect(ok.state, 'xyz');
    expect(ok.error, isNull);

    final err = parseCallback(
        Uri.parse('vget://auth/callback?error=access_denied'));
    expect(err.error, 'access_denied');
  });

  test('OidcTokens round-trip JSON and expiry helpers', () {
    final tokens = OidcTokens(
      accessToken: 'a',
      refreshToken: 'r',
      idToken: 'i',
      expiresAt: DateTime.now().toUtc().add(const Duration(hours: 1)),
      email: 'schwim@bitrail.com',
    );
    final copy = OidcTokens.fromJson(tokens.toJson());
    expect(copy.accessToken, 'a');
    expect(copy.refreshToken, 'r');
    expect(copy.email, 'schwim@bitrail.com');
    expect(copy.isExpired, isFalse);
    expect(copy.expiresSoon, isFalse);
  });
}
