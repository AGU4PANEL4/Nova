// Cliente de la API de Nova (misma Wi-Fi). Solo dart:io: la conexión es HTTPS y SOLO se acepta el certificado cuya huella
// (sha256) se guardó al vincular (certificate pinning): si alguien se hace pasar por el PC, la conexión se rechaza.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'pair_link.dart';
import 'sha256.dart';

/// Nova contestó con un error (clave revocada, dato no válido, etc.). [message] está pensado para enseñarse.
class ApiException implements Exception {
  ApiException(this.status, this.message);
  final int status;
  final String message;
  bool get unauthorized => status == 401;
  @override
  String toString() => message;
}

/// No se pudo hablar con Nova (PC apagado, otra red, certificado distinto…).
class OfflineException implements Exception {
  OfflineException(this.message);
  final String message;
  @override
  String toString() => message;
}

class Credentials {
  Credentials({
    required this.host,
    required this.port,
    required this.fingerprint,
    required this.token,
    required this.serverName,
    required this.deviceName,
  });

  final String host;
  final int port;
  final String fingerprint;
  final String token;
  final String serverName;
  final String deviceName;

  Map<String, dynamic> toJson() => {
    'host': host,
    'port': port,
    'fp': fingerprint,
    'token': token,
    'server': serverName,
    'device': deviceName,
  };

  static Credentials? fromJson(Map<String, dynamic> j) {
    final host = j['host'], port = j['port'], fp = j['fp'], token = j['token'];
    if (host is! String || port is! int || fp is! String || token is! String)
      return null;
    return Credentials(
      host: host,
      port: port,
      fingerprint: fp,
      token: token,
      serverName: (j['server'] as String?) ?? 'Nova',
      deviceName: (j['device'] as String?) ?? 'Celular',
    );
  }
}

class NovaClient {
  NovaClient({
    required this.host,
    required this.port,
    required this.fingerprint,
    this.token = '',
    this.timeout = const Duration(seconds: 10),
  });

  factory NovaClient.fromCredentials(Credentials c) => NovaClient(
    host: c.host,
    port: c.port,
    fingerprint: c.fingerprint,
    token: c.token,
  );

  final String host;
  final int port;
  final String fingerprint;
  final String token;
  final Duration timeout;

  HttpClient _http() {
    final c = HttpClient()..connectionTimeout = timeout;
    // El certificado de Nova es autofirmado: el sistema lo rechaza, y aquí se acepta ÚNICAMENTE si es el de la huella guardada.
    c.badCertificateCallback = (X509Certificate cert, String h, int p) =>
        sha256Hex(cert.der) == fingerprint;
    return c;
  }

  Uri _uri(String path, [Map<String, String>? query]) => Uri(
    scheme: 'https',
    host: host,
    port: port,
    path: path,
    queryParameters: query,
  );

  Future<T> _guard<T>(Future<T> Function() body) async {
    try {
      return await body().timeout(const Duration(minutes: 30));
    } on ApiException {
      rethrow;
    } on HandshakeException {
      throw OfflineException(
        'El certificado no es el de tu Nova (¿otra red o un PC distinto?). Vuelve a vincular escaneando el QR.',
      );
    } on TlsException {
      throw OfflineException(
        'No se pudo establecer la conexión segura con Nova.',
      );
    } on SocketException {
      throw OfflineException(
        'No alcanzo a Nova: ¿estás en tu Wi-Fi y el PC está encendido?',
      );
    } on TimeoutException {
      throw OfflineException('Nova tardó demasiado en contestar.');
    } on HttpException catch (e) {
      throw OfflineException('Conexión interrumpida (${e.message}).');
    }
  }

  Future<Map<String, dynamic>> _json(
    String method,
    String path, {
    Map<String, String>? query,
    Object? body,
    bool auth = true,
  }) {
    return _guard(() async {
      final http = _http();
      try {
        final req = await http.openUrl(method, _uri(path, query));
        if (auth && token.isNotEmpty)
          req.headers.set('Authorization', 'Bearer $token');
        if (body != null) {
          final bytes = utf8.encode(jsonEncode(body));
          req.headers.contentType = ContentType(
            'application',
            'json',
            charset: 'utf-8',
          );
          req.contentLength = bytes.length;
          req.add(bytes);
        }
        final resp = await req.close().timeout(timeout);
        final text = await resp
            .transform(utf8.decoder)
            .join()
            .timeout(const Duration(minutes: 2));
        Map<String, dynamic> data = {};
        try {
          final d = jsonDecode(text);
          if (d is Map<String, dynamic>) data = d;
        } on FormatException {
          // sin cuerpo JSON
        }
        if (resp.statusCode >= 400) {
          throw ApiException(
            resp.statusCode,
            (data['error'] as String?) ?? 'Error ${resp.statusCode}',
          );
        }
        return data;
      } finally {
        http.close(force: true);
      }
    });
  }

  Future<Map<String, dynamic>> get(String path, {Map<String, String>? query}) =>
      _json('GET', '/api/$path', query: query);
  Future<Map<String, dynamic>> post(String path, [Object? body]) =>
      _json('POST', '/api/$path', body: body ?? <String, dynamic>{});
  Future<Map<String, dynamic>> delete(String path) =>
      _json('DELETE', '/api/$path');

  /// Nova se identifica (sin clave): comprueba que hay un Nova ahí y que su certificado es el esperado.
  Future<Map<String, dynamic>> hello() =>
      _json('GET', '/api/hello', auth: false);

  /// Vincula este celular con el código del QR. Devuelve las credenciales listas para guardar.
  static Future<Credentials> pair(PairLink link, String deviceName) async {
    final c = NovaClient(
      host: link.host,
      port: link.port,
      fingerprint: link.fingerprint,
    );
    final r = await c._json(
      'POST',
      '/api/pair',
      body: {'code': link.code, 'name': deviceName},
      auth: false,
    );
    final token = r['token'];
    final fp = (r['fingerprint'] as String?) ?? link.fingerprint;
    if (token is! String || fp != link.fingerprint) {
      throw ApiException(500, 'La respuesta de Nova no es la esperada.');
    }
    return Credentials(
      host: link.host,
      port: link.port,
      fingerprint: link.fingerprint,
      token: token,
      serverName: (r['name'] as String?) ?? link.name,
      deviceName: deviceName,
    );
  }

  /// Sube un archivo al PC (carpeta Nova-del-celular), con progreso. [data] se lee una sola vez, en trozos.
  Future<Map<String, dynamic>> upload(
    String name,
    Stream<List<int>> data,
    int length, {
    void Function(int sent)? onProgress,
  }) {
    return _guard(() async {
      final http = _http();
      try {
        final req = await http.openUrl(
          'POST',
          _uri('/api/files', {'name': name}),
        );
        req.headers.set('Authorization', 'Bearer $token');
        req.headers.contentType = ContentType.binary;
        req.contentLength = length;
        var sent = 0;
        await req.addStream(
          data.map((chunk) {
            sent += chunk.length;
            onProgress?.call(sent);
            return chunk;
          }),
        );
        final resp = await req.close();
        final text = await resp.transform(utf8.decoder).join();
        final d = jsonDecode(text.isEmpty ? '{}' : text);
        final map = d is Map<String, dynamic> ? d : <String, dynamic>{};
        if (resp.statusCode >= 400)
          throw ApiException(
            resp.statusCode,
            (map['error'] as String?) ?? 'Error ${resp.statusCode}',
          );
        return map;
      } finally {
        http.close(force: true);
      }
    });
  }

  /// Baja un archivo de «Nova-para-el-celular» (entero en memoria: pensado para archivos normales).
  Future<Uint8List> download(
    String name, {
    void Function(int received, int total)? onProgress,
  }) {
    return _guard(() async {
      final http = _http();
      try {
        final req = await http.openUrl(
          'GET',
          _uri('/api/files/${Uri.encodeComponent(name)}'),
        );
        req.headers.set('Authorization', 'Bearer $token');
        final resp = await req.close();
        if (resp.statusCode >= 400) {
          final text = await resp.transform(utf8.decoder).join();
          String msg = 'Error ${resp.statusCode}';
          try {
            msg = (jsonDecode(text) as Map)['error'] as String? ?? msg;
          } catch (_) {}
          throw ApiException(resp.statusCode, msg);
        }
        final total = resp.contentLength;
        final out = BytesBuilder(copy: false);
        await for (final chunk in resp) {
          out.add(chunk);
          onProgress?.call(out.length, total);
        }
        return out.takeBytes();
      } finally {
        http.close(force: true);
      }
    });
  }
}
