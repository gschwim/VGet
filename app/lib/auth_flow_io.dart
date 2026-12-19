import 'dart:async';
import 'dart:io';

import 'package:app_links/app_links.dart';
import 'package:url_launcher/url_launcher.dart';

import 'oidc_client.dart';
import 'oidc_config.dart';

String platformRedirectUri() {
  if (oidcRedirectUriOverride.isNotEmpty) return oidcRedirectUriOverride;
  if (Platform.isAndroid || Platform.isIOS) return mobileRedirectUri;
  return desktopRedirectUri;
}

/// Complete the browser OIDC dance and return the callback URI.
Future<Uri> authorizeInteractive(PendingLogin pending) async {
  if (Platform.isAndroid || Platform.isIOS) {
    return _mobileAuthorize(pending);
  }
  return _desktopLoopback(pending);
}

Future<Uri> _desktopLoopback(PendingLogin pending) async {
  final server = await HttpServer.bind(InternetAddress.loopbackIPv4, desktopLoopbackPort);
  try {
    final launched = await launchUrl(
      Uri.parse(pending.authorizeUrl),
      mode: LaunchMode.externalApplication,
    );
    if (!launched) {
      throw OidcException('Could not open the system browser');
    }
    final request = await server.first.timeout(const Duration(minutes: 5));
    final callback = request.requestedUri;
    request.response
      ..statusCode = 200
      ..headers.contentType = ContentType.html
      ..write(
        '<!doctype html><html><body style="font-family:sans-serif;padding:2rem">'
        '<h1>VGet sign-in complete</h1>'
        '<p>You can close this window and return to the app.</p>'
        '</body></html>',
      );
    await request.response.close();
    return callback;
  } on TimeoutException {
    throw OidcException('Sign-in timed out');
  } finally {
    await server.close(force: true);
  }
}

Future<Uri> _mobileAuthorize(PendingLogin pending) async {
  final links = AppLinks();
  final launched = await launchUrl(
    Uri.parse(pending.authorizeUrl),
    mode: LaunchMode.externalApplication,
  );
  if (!launched) {
    throw OidcException('Could not open the system browser');
  }
  final initial = await links.getInitialLink();
  if (initial != null && initial.scheme == 'vget') return initial;
  return links.uriLinkStream
      .firstWhere((uri) => uri.scheme == 'vget')
      .timeout(const Duration(minutes: 5), onTimeout: () {
    throw OidcException('Sign-in timed out');
  });
}

/// Web-only: pending login is restored after the redirect. No-op on IO.
PendingLogin? consumeWebPendingLogin() => null;

Uri? webCallbackUri() => null;

void clearWebCallbackQuery() {}
