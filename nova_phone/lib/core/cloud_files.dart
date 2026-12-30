// Archivos que el PC dejó cifrados en la nube: se pueden bajar con el PC apagado y desde cualquier red.
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:cryptography/cryptography.dart';

import 'cloud.dart';

class CloudFile {
  CloudFile(this.id, this.parts, this.name, this.size);
  final String id;
  final int parts;
  final String name;
  final int size;
}

Future<String> _call(CloudConfig c, String method, String path) async {
  final http = HttpClient()..connectionTimeout = const Duration(seconds: 15);
  try {
    final req = await http.openUrl(method, Uri.parse('${c.url}$path'));
    req.headers.set('Authorization', 'Bearer ${c.token}');
    req.headers.set('User-Agent', 'Nova-App/1');
    final resp = await req.close().timeout(const Duration(seconds: 30));
    final body = await resp.transform(utf8.decoder).join().timeout(const Duration(seconds: 60));
    if (resp.statusCode != 200) throw HttpException('La nube respondió ${resp.statusCode}');
    return body;
  } finally {
    http.close(force: true);
  }
}

Future<List<int>> _open(CloudConfig c, String blob, String aad) => AesGcm.with256bits().decrypt(
  SecretBox.fromConcatenation(base64.decode(blob), nonceLength: 12, macLength: 16),
  secretKey: SecretKey(base64Url.decode(c.key)),
  aad: utf8.encode(aad),
);

Future<List<CloudFile>> listCloudFiles(CloudConfig c) async {
  final rows = (jsonDecode(await _call(c, 'GET', '/v1/files')) as Map)['files'] as List;
  final out = <CloudFile>[];
  for (final r in rows) {
    try {
      final id = r['id'] as String;
      final meta = jsonDecode(utf8.decode(await _open(c, r['meta'] as String, 'nova-filemeta:$id'))) as Map;
      out.add(CloudFile(id, r['parts'] as int, meta['name'] as String, meta['size'] as int));
    } on Object {
      // subido con otra clave: se ignora
    }
  }
  return out;
}

Future<Uint8List> downloadCloudFile(CloudConfig c, CloudFile f, void Function(double) onProgress) async {
  final bytes = BytesBuilder(copy: false);
  for (var n = 0; n < f.parts; n++) {
    final blob = (jsonDecode(await _call(c, 'GET', '/v1/files/${f.id}/$n')) as Map)['blob'] as String;
    bytes.add(await _open(c, blob, 'nova-file:${f.id}:$n:${f.parts}'));
    onProgress((n + 1) / f.parts);
  }
  return bytes.takeBytes();
}

Future<void> deleteCloudFile(CloudConfig c, String id) => _call(c, 'DELETE', '/v1/files/$id');
