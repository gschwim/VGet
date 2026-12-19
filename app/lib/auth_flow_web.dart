// ignore_for_file: deprecated_member_use, avoid_web_libraries_in_flutter
import 'dart:convert';
import 'dart:html' as html;

import 'oidc_client.dart';
import 'oidc_config.dart';
import 'pkce.dart';

const _pendingKey = 'vget.oidc.pending';

String platformRedirectUri() {
  if (oidcRedirectUriOverride.isNotEmpty) return oidcRedirectUriOverride;
  final base = html.window.location;
  final path = base.pathname ?? '/';
  return '${base.origin}$path';
}

Future<Uri> authorizeInteractive(PendingLogin pending) async {
  html.window.sessionStorage[_pendingKey] = jsonEncode({
    'redirectUri': pending.redirectUri,
    'state': pending.state,
    'nonce': pending.nonce,
    'verifier': pending.pkce.verifier,
    'challenge': pending.pkce.challenge,
    'authorizeUrl': pending.authorizeUrl,
  });
  html.window.location.assign(pending.authorizeUrl);
  // The page navigates away; this future never completes in the browser.
  return Uri.parse(pending.redirectUri);
}

PendingLogin? consumeWebPendingLogin() {
  final raw = html.window.sessionStorage[_pendingKey];
  if (raw == null || raw.isEmpty) return null;
  html.window.sessionStorage.remove(_pendingKey);
  try {
    final j = jsonDecode(raw) as Map<String, dynamic>;
    return PendingLogin(
      authorizeUrl: j['authorizeUrl'] as String? ?? '',
      redirectUri: j['redirectUri'] as String,
      state: j['state'] as String,
      nonce: j['nonce'] as String? ?? '',
      pkce: PkcePair(
        verifier: j['verifier'] as String,
        challenge: j['challenge'] as String? ?? '',
      ),
    );
  } catch (_) {
    return null;
  }
}

Uri? webCallbackUri() {
  final href = html.window.location.href;
  final uri = Uri.parse(href);
  if (uri.queryParameters.containsKey('code') ||
      uri.queryParameters.containsKey('error')) {
    return uri;
  }
  return null;
}

void clearWebCallbackQuery() {
  final loc = html.window.location;
  final path = loc.pathname ?? '/';
  html.window.history.replaceState(null, 'VGet', path);
}
