// ignore_for_file: deprecated_member_use, avoid_web_libraries_in_flutter
import 'dart:html' as html;

import 'package:http/http.dart' as http;

import 'api.dart';

/// On web, fetch the file with the API headers (a browser navigation started by
/// launchUrl cannot send X-API-Key), then hand the bytes to the browser as a
/// download. [downloadDir] is ignored — the browser controls where downloads land.
Future<String> saveResult(ApiClient api, JobStatus job,
    {String? downloadDir}) async {
  final resp =
      await http.get(api.fileUri(job.jobId), headers: api.authHeaders);
  if (resp.statusCode != 200) {
    throw ApiException(resp.statusCode, resp.body);
  }
  final blob = html.Blob(<Object>[resp.bodyBytes]);
  final url = html.Url.createObjectUrlFromBlob(blob);
  final anchor = html.AnchorElement(href: url)
    ..download = job.filename ?? job.jobId;
  html.document.body?.append(anchor);
  anchor.click();
  anchor.remove();
  html.Url.revokeObjectUrl(url);
  return 'Started download in your browser';
}

Future<String?> defaultDownloadLocation() async => null;

String prettyPath(String path) => path;
