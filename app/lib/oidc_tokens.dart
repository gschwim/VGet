import 'dart:convert';

/// Tokens persisted after a successful Authelia authorization-code exchange.
class OidcTokens {
  final String accessToken;
  final String? refreshToken;
  final String? idToken;
  final DateTime expiresAt;
  final String? email;

  const OidcTokens({
    required this.accessToken,
    required this.expiresAt,
    this.refreshToken,
    this.idToken,
    this.email,
  });

  bool get isExpired => DateTime.now().isAfter(expiresAt);

  bool get expiresSoon =>
      DateTime.now().isAfter(expiresAt.subtract(const Duration(seconds: 60)));

  OidcTokens copyWith({
    String? accessToken,
    String? refreshToken,
    String? idToken,
    DateTime? expiresAt,
    String? email,
  }) {
    return OidcTokens(
      accessToken: accessToken ?? this.accessToken,
      refreshToken: refreshToken ?? this.refreshToken,
      idToken: idToken ?? this.idToken,
      expiresAt: expiresAt ?? this.expiresAt,
      email: email ?? this.email,
    );
  }

  Map<String, dynamic> toJson() => {
        'access_token': accessToken,
        'refresh_token': refreshToken,
        'id_token': idToken,
        'expires_at': expiresAt.toUtc().toIso8601String(),
        'email': email,
      };

  factory OidcTokens.fromJson(Map<String, dynamic> j) => OidcTokens(
        accessToken: j['access_token'] as String,
        refreshToken: j['refresh_token'] as String?,
        idToken: j['id_token'] as String?,
        expiresAt: DateTime.parse(j['expires_at'] as String).toUtc(),
        email: j['email'] as String?,
      );

  factory OidcTokens.fromTokenResponse(
    Map<String, dynamic> j, {
    String? previousRefresh,
    String? email,
  }) {
    final expiresIn = (j['expires_in'] as num?)?.toInt() ?? 3600;
    return OidcTokens(
      accessToken: j['access_token'] as String,
      refreshToken: (j['refresh_token'] as String?) ?? previousRefresh,
      idToken: j['id_token'] as String?,
      expiresAt: DateTime.now().toUtc().add(Duration(seconds: expiresIn)),
      email: email ?? emailFromIdToken(j['id_token'] as String?),
    );
  }
}

/// Best-effort email from an ID token payload. Authelia 4.39 ID tokens often
/// omit email; userinfo is the source of truth.
String? emailFromIdToken(String? idToken) {
  if (idToken == null || idToken.isEmpty) return null;
  final parts = idToken.split('.');
  if (parts.length != 3) return null;
  try {
    final normalized = base64Url.normalize(parts[1]);
    final payload = jsonDecode(utf8.decode(base64Url.decode(normalized)))
        as Map<String, dynamic>;
    for (final key in ['email', 'preferred_username']) {
      final v = payload[key];
      if (v is String && v.trim().isNotEmpty) return v.trim();
    }
  } catch (_) {}
  return null;
}

String? emailFromUserinfo(Map<String, dynamic> info) {
  for (final key in ['email', 'preferred_username', 'sub']) {
    final v = info[key];
    if (v is String && v.trim().isNotEmpty) return v.trim();
  }
  return null;
}
