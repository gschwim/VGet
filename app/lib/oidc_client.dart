import 'dart:convert';

import 'package:http/http.dart' as http;

import 'oidc_config.dart';
import 'oidc_tokens.dart';
import 'pkce.dart';

class OidcException implements Exception {
  final String message;
  OidcException(this.message);
  @override
  String toString() => message;
}

class PendingLogin {
  final String authorizeUrl;
  final String redirectUri;
  final String state;
  final String nonce;
  final PkcePair pkce;
  const PendingLogin({
    required this.authorizeUrl,
    required this.redirectUri,
    required this.state,
    required this.nonce,
    required this.pkce,
  });
}

PendingLogin beginLogin({required String redirectUri}) {
  final pkce = createPkcePair();
  final state = randomUrlSafe(24);
  final nonce = randomUrlSafe(24);
  final uri = Uri.parse(oidcAuthorizationEndpoint).replace(queryParameters: {
    'response_type': 'code',
    'client_id': oidcClientId,
    'redirect_uri': redirectUri,
    'scope': oidcScopes,
    'state': state,
    'nonce': nonce,
    'code_challenge': pkce.challenge,
    'code_challenge_method': 'S256',
  });
  return PendingLogin(
    authorizeUrl: uri.toString(),
    redirectUri: redirectUri,
    state: state,
    nonce: nonce,
    pkce: pkce,
  );
}

Future<OidcTokens> exchangeCode({
  required String code,
  required String redirectUri,
  required String verifier,
  http.Client? client,
}) async {
  return _tokenRequest(
    {
      'grant_type': 'authorization_code',
      'client_id': oidcClientId,
      'code': code,
      'redirect_uri': redirectUri,
      'code_verifier': verifier,
    },
    client: client,
  );
}

Future<OidcTokens> refreshTokens(
  OidcTokens current, {
  http.Client? client,
}) async {
  final refresh = current.refreshToken;
  if (refresh == null || refresh.isEmpty) {
    throw OidcException('No refresh token');
  }
  final next = await _tokenRequest(
    {
      'grant_type': 'refresh_token',
      'client_id': oidcClientId,
      'refresh_token': refresh,
    },
    client: client,
    previousRefresh: refresh,
    email: current.email,
  );
  return next.copyWith(email: current.email ?? next.email);
}

Future<Map<String, dynamic>> fetchUserinfo(
  String accessToken, {
  http.Client? client,
}) async {
  final httpClient = client ?? http.Client();
  final resp = await httpClient.get(
    Uri.parse(oidcUserinfoEndpoint),
    headers: {
      'Authorization': 'Bearer $accessToken',
      'Accept': 'application/json',
    },
  );
  if (resp.statusCode != 200) {
    throw OidcException('Userinfo failed (${resp.statusCode})');
  }
  return jsonDecode(resp.body) as Map<String, dynamic>;
}

Future<OidcTokens> _tokenRequest(
  Map<String, String> body, {
  http.Client? client,
  String? previousRefresh,
  String? email,
}) async {
  final httpClient = client ?? http.Client();
  final resp = await httpClient.post(
    Uri.parse(oidcTokenEndpoint),
    headers: {
      'Content-Type': 'application/x-www-form-urlencoded',
      'Accept': 'application/json',
    },
    body: body,
  );
  Map<String, dynamic> json;
  try {
    json = jsonDecode(resp.body) as Map<String, dynamic>;
  } catch (_) {
    throw OidcException('Token endpoint returned non-JSON (${resp.statusCode})');
  }
  if (resp.statusCode != 200 || json['access_token'] is! String) {
    final err = json['error_description'] ?? json['error'] ?? resp.body;
    throw OidcException('Token exchange failed: $err');
  }
  return OidcTokens.fromTokenResponse(
    json,
    previousRefresh: previousRefresh,
    email: email,
  );
}

/// Parse `code` / `state` / `error` from a callback URI.
({String? code, String? state, String? error}) parseCallback(Uri uri) {
  final q = uri.queryParameters;
  return (
    code: q['code'],
    state: q['state'],
    error: q['error_description'] ?? q['error'],
  );
}
