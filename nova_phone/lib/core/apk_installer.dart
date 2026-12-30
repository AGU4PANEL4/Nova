// Baja el APK de la versión nueva dentro de la app y abre el instalador de Android (el usuario solo confirma «Instalar»).
import 'dart:async';
import 'dart:io';

import 'package:open_filex/open_filex.dart';
import 'package:path_provider/path_provider.dart';

import 'updater.dart';

/// Devuelve null si el instalador se abrió, o el motivo del fallo.
Future<String?> downloadAndInstall(UpdateInfo u, void Function(double?) onProgress) async {
  final http = HttpClient()..connectionTimeout = const Duration(seconds: 15);
  try {
    final dir = await getTemporaryDirectory();
    final file = File('${dir.path}/nova-update.apk');
    final req = await http.getUrl(Uri.parse(u.apkUrl));
    final resp = await req.close().timeout(const Duration(seconds: 30));
    if (resp.statusCode != 200) return 'GitHub respondió ${resp.statusCode}.';
    final total = u.sizeBytes > 0 ? u.sizeBytes : resp.contentLength;
    var got = 0;
    final out = file.openWrite();
    try {
      await for (final chunk in resp.timeout(const Duration(seconds: 30))) {
        out.add(chunk);
        got += chunk.length;
        onProgress(total > 0 ? (got / total).clamp(0.0, 1.0) : null);
      }
    } finally {
      await out.close();
    }
    if (u.sizeBytes > 0 && got != u.sizeBytes) return 'La descarga quedó incompleta.';
    final r = await OpenFilex.open(file.path, type: 'application/vnd.android.package-archive');
    return r.type == ResultType.done ? null : 'Android no abrió el instalador.';
  } on Object {
    return 'No pude descargar la actualización.';
  } finally {
    http.close(force: true);
  }
}
