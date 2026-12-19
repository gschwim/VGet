import 'dart:convert';
import 'dart:math';

import 'package:crypto/crypto.dart';

/// RFC 7636 PKCE helpers. Authelia client `vget` requires `S256`.
class PkcePair {
  final String verifier;
  final String challenge;
  const PkcePair({required this.verifier, required this.challenge});
}

String randomUrlSafe([int bytes = 32]) {
  final rng = Random.secure();
  final data = List<int>.generate(bytes, (_) => rng.nextInt(256));
  return base64UrlEncode(data).replaceAll('=', '');
}

String pkceChallengeS256(String verifier) {
  final digest = sha256.convert(utf8.encode(verifier));
  return base64UrlEncode(digest.bytes).replaceAll('=', '');
}

PkcePair createPkcePair() {
  final verifier = randomUrlSafe(64);
  return PkcePair(verifier: verifier, challenge: pkceChallengeS256(verifier));
}
