import 'dart:convert';

import 'package:http/http.dart' as http;

import 'auth_controller.dart';

/// Snapshot of a download job as reported by the backend.
class JobStatus {
  final String jobId;
  final String status; // queued | downloading | processing | finished | error
  final double progress; // 0..100
  final String? title;
  final String? filename;
  final String? error;

  const JobStatus({
    required this.jobId,
    required this.status,
    required this.progress,
    this.title,
    this.filename,
    this.error,
  });

  bool get isTerminal => status == 'finished' || status == 'error';
  bool get isFinished => status == 'finished';

  factory JobStatus.fromJson(Map<String, dynamic> j) => JobStatus(
        jobId: j['jobId'] as String,
        status: j['status'] as String,
        progress: (j['progress'] as num?)?.toDouble() ?? 0,
        title: j['title'] as String?,
        filename: j['filename'] as String?,
        error: j['error'] as String?,
      );
}

class ApiException implements Exception {
  final int statusCode;
  final String body;
  ApiException(this.statusCode, this.body);
  @override
  String toString() => 'HTTP $statusCode: $body';
}

/// Static gateway API key, baked in at build time:
///   `flutter build <target> --dart-define=VGET_API_KEY=<key>`
/// Empty (the default) means no X-API-Key header, for keyless local dev.
const String vgetApiKey = String.fromEnvironment('VGET_API_KEY');

/// Thin client for the VGet backend.
class ApiClient {
  String baseUrl;
  String? token;
  final String apiKey;
  AuthController? auth;

  ApiClient(String baseUrl, {this.token, this.apiKey = vgetApiKey, this.auth})
      // Paths are joined as '$baseUrl/jobs'; drop trailing slashes so a
      // '.../vget/' setting does not produce '.../vget//jobs'.
      : baseUrl = baseUrl.trim().replaceAll(RegExp(r'/+$'), '');

  /// Headers for every API request: OIDC access token (if any) and the gateway
  /// API key (if built in). Kept for callers that still read headers directly.
  Map<String, String> get authHeaders => {
        if (_bearer != null) 'authorization': 'Bearer $_bearer',
        if (apiKey.isNotEmpty) 'X-API-Key': apiKey,
      };

  String? get _bearer => auth?.accessToken ?? token;

  Map<String, String> get _authHeader => authHeaders;

  Future<void> _prepareAuth() async {
    if (auth != null) {
      await auth!.ensureFresh();
      token = auth!.accessToken;
    }
  }

  Future<http.Response> _withRetry(
    Future<http.Response> Function() send,
  ) async {
    await _prepareAuth();
    var resp = await send();
    if (resp.statusCode == 401 && auth != null) {
      final ok = await auth!.refresh(silent: true);
      if (ok) {
        token = auth!.accessToken;
        resp = await send();
      }
    }
    return resp;
  }

  Future<String> createJob(String url, {String? format, String? cookies}) async {
    final resp = await _withRetry(() => http.post(
          Uri.parse('$baseUrl/jobs'),
          headers: {'content-type': 'application/json', ..._authHeader},
          body: jsonEncode({
            'url': url,
            if (format != null) 'format': format,
            if (cookies != null) 'cookies': cookies,
          }),
        ));
    if (resp.statusCode != 200) throw ApiException(resp.statusCode, resp.body);
    return jsonDecode(resp.body)['jobId'] as String;
  }

  Future<JobStatus> getJob(String id) async {
    final resp = await _withRetry(
      () => http.get(Uri.parse('$baseUrl/jobs/$id'), headers: _authHeader),
    );
    if (resp.statusCode != 200) throw ApiException(resp.statusCode, resp.body);
    return JobStatus.fromJson(jsonDecode(resp.body) as Map<String, dynamic>);
  }

  Future<http.Response> getFile(String id) {
    return _withRetry(
      () => http.get(fileUri(id), headers: _authHeader),
    );
  }

  /// URL for the produced file. Token is passed as a query param so that
  /// browser-initiated downloads (no custom headers) still authenticate.
  Uri fileUri(String id) {
    final bearer = _bearer;
    final q = bearer != null ? '?token=${Uri.encodeQueryComponent(bearer)}' : '';
    return Uri.parse('$baseUrl/jobs/$id/file$q');
  }

  Future<bool> health() async {
    try {
      final resp = await http
          .get(Uri.parse('$baseUrl/healthz'))
          .timeout(const Duration(seconds: 4));
      return resp.statusCode == 200;
    } catch (_) {
      return false;
    }
  }
}
