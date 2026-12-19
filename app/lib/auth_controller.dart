import 'package:flutter/foundation.dart';

import 'auth_flow.dart';
import 'oidc_client.dart';
import 'oidc_tokens.dart';
import 'token_store.dart';

class AuthController extends ChangeNotifier {
  AuthController({TokenStore? store}) : _store = store ?? PersistentTokenStore();

  final TokenStore _store;

  OidcTokens? _tokens;
  bool _ready = false;
  bool _busy = false;
  String? _error;

  bool get ready => _ready;
  bool get busy => _busy;
  bool get signedIn => _tokens != null;
  String? get email => _tokens?.email;
  String? get accessToken => _tokens?.accessToken;
  String? get error => _error;

  Future<void> restore() async {
    _error = null;
    try {
      _tokens = await _store.read();
      if (_tokens != null && _tokens!.expiresSoon) {
        await refresh(silent: true);
      }
      await _completeWebCallbackIfPresent();
    } catch (e) {
      _error = e.toString();
    } finally {
      _ready = true;
      notifyListeners();
    }
  }

  Future<void> signIn() async {
    _busy = true;
    _error = null;
    notifyListeners();
    try {
      final redirectUri = platformRedirectUri();
      final pending = beginLogin(redirectUri: redirectUri);
      final callback = await authorizeInteractive(pending);
      await _finishPending(pending, callback);
    } catch (e) {
      _error = e.toString();
    } finally {
      _busy = false;
      notifyListeners();
    }
  }

  Future<void> signOut() async {
    _tokens = null;
    await _store.clear();
    notifyListeners();
  }

  /// Refresh when the access token is near expiry. Returns false if signed out.
  Future<bool> ensureFresh() async {
    if (_tokens == null) return false;
    if (!_tokens!.expiresSoon) return true;
    return refresh(silent: true);
  }

  Future<bool> refresh({bool silent = false}) async {
    final current = _tokens;
    if (current == null) return false;
    try {
      var next = await refreshTokens(current);
      next = await _attachEmail(next);
      _tokens = next;
      await _store.write(next);
      notifyListeners();
      return true;
    } catch (e) {
      if (!silent) _error = e.toString();
      await signOut();
      return false;
    }
  }

  Future<void> _completeWebCallbackIfPresent() async {
    final callback = webCallbackUri();
    if (callback == null) return;
    final pending = consumeWebPendingLogin();
    clearWebCallbackQuery();
    if (pending == null) {
      _error = 'Sign-in callback was missing PKCE state';
      return;
    }
    await _finishPending(pending, callback);
  }

  Future<void> _finishPending(PendingLogin pending, Uri callback) async {
    final parsed = parseCallback(callback);
    if (parsed.error != null) {
      throw OidcException(parsed.error!);
    }
    if (parsed.code == null || parsed.code!.isEmpty) {
      throw OidcException('Authorization callback missing code');
    }
    if (parsed.state != pending.state) {
      throw OidcException('Authorization state mismatch');
    }
    var tokens = await exchangeCode(
      code: parsed.code!,
      redirectUri: pending.redirectUri,
      verifier: pending.pkce.verifier,
    );
    tokens = await _attachEmail(tokens);
    _tokens = tokens;
    await _store.write(tokens);
  }

  Future<OidcTokens> _attachEmail(OidcTokens tokens) async {
    try {
      final info = await fetchUserinfo(tokens.accessToken);
      final email = emailFromUserinfo(info) ?? tokens.email;
      return tokens.copyWith(email: email);
    } catch (_) {
      return tokens;
    }
  }
}
