import 'dart:convert';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'oidc_tokens.dart';

const _storeKey = 'vget.oidc.tokens';

abstract class TokenStore {
  Future<OidcTokens?> read();
  Future<void> write(OidcTokens tokens);
  Future<void> clear();
}

class MemoryTokenStore implements TokenStore {
  OidcTokens? tokens;

  @override
  Future<OidcTokens?> read() async => tokens;

  @override
  Future<void> write(OidcTokens value) async => tokens = value;

  @override
  Future<void> clear() async => tokens = null;
}

/// Prefers platform secure storage; falls back to SharedPreferences when the
/// plugin is unavailable (widget tests, some desktop builds).
class PersistentTokenStore implements TokenStore {
  PersistentTokenStore({FlutterSecureStorage? secure})
      : _secure = secure ?? const FlutterSecureStorage();

  final FlutterSecureStorage _secure;

  @override
  Future<OidcTokens?> read() async {
    final raw = await _readRaw();
    if (raw == null || raw.isEmpty) return null;
    try {
      return OidcTokens.fromJson(jsonDecode(raw) as Map<String, dynamic>);
    } catch (_) {
      return null;
    }
  }

  @override
  Future<void> write(OidcTokens tokens) async {
    await _writeRaw(jsonEncode(tokens.toJson()));
  }

  @override
  Future<void> clear() async {
    try {
      await _secure.delete(key: _storeKey);
    } catch (_) {}
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_storeKey);
  }

  Future<String?> _readRaw() async {
    try {
      final v = await _secure.read(key: _storeKey);
      if (v != null && v.isNotEmpty) return v;
    } catch (_) {}
    final prefs = await SharedPreferences.getInstance();
    return prefs.getString(_storeKey);
  }

  Future<void> _writeRaw(String value) async {
    try {
      await _secure.write(key: _storeKey, value: value);
      return;
    } catch (_) {}
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_storeKey, value);
  }
}
