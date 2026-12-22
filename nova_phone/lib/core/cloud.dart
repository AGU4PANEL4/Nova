// La nube (opcional): un buzón CIFRADO que el usuario despliega gratis en su propia cuenta de Cloudflare (ver nova-cloud/).
// El PC sube ahí su agenda cifrada con AES-256-GCM; el celular la baja y la descifra con la clave que recibió de Nova por la
// conexión local ya vinculada. El buzón solo ve un bloque ilegible. Sirve cuando Nova no es alcanzable: otra red, PC apagado…
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'cloud_crypto.dart';
import 'nova_client.dart';
import 'pending.dart';
import 'store.dart';

/// Dónde está el buzón y con qué se entra y se descifra. [checkedAt] = cuándo se confirmó con Nova que sigue siendo esta.
class CloudConfig {
  CloudConfig({
    required this.url,
    required this.token,
    required this.key,
    required this.checkedAt,
  });
  final String url;
  final String token;
  final String key; // base64url de 32 bytes
  final DateTime checkedAt;

  Map<String, dynamic> toJson() => {
    'url': url,
    'token': token,
    'key': key,
    'checked': checkedAt.millisecondsSinceEpoch,
  };

  CloudConfig withChecked(DateTime t) =>
      CloudConfig(url: url, token: token, key: key, checkedAt: t);

  static CloudConfig? fromJson(Map<String, dynamic> j) {
    final url = j['url'], token = j['token'], key = j['key'];
    if (url is! String || token is! String || key is! String) return null;
    final u = Uri.tryParse(url);
    if (u == null || u.scheme != 'https' || u.host.isEmpty) return null; // solo cifrado en tránsito: nunca http
    final checked = j['checked'];
    return CloudConfig(
      url: url,
      token: token,
      key: key,
      checkedAt: DateTime.fromMillisecondsSinceEpoch(checked is int ? checked : 0),
    );
  }
}

/// El buzón contestó con un error. NO es un fallo de la vinculación con Nova: nunca debe hacer que la app olvide al PC.
class CloudException implements Exception {
  CloudException(this.status, this.message);
  final int status;
  final String message;
  @override
  String toString() => message;
}

/// Lo que se bajó: [data] es la agenda descifrada, o null si no había cambios. [pcAt] = cuándo la subió el PC.
class CloudPull {
  CloudPull(this.data, this.pcAt);
  final Map<String, dynamic>? data;
  final DateTime? pcAt;
}

class CloudClient {
  CloudClient(this.config, {this.timeout = const Duration(seconds: 15)});
  final CloudConfig config;
  final Duration timeout;

  /// Deja una orden (ya cifrada) en el buzón para que Nova la aplique cuando esté encendido.
  Future<void> send(String id, String blob) async {
    final http = HttpClient()..connectionTimeout = timeout;
    try {
      final req = await http.postUrl(Uri.parse('${config.url}/v1/commands')).timeout(timeout);
      req.headers.set('Authorization', 'Bearer ${config.token}');
      req.headers.set('User-Agent', 'Nova-App/1');
      req.headers.contentType = ContentType.json;
      req.add(utf8.encode(jsonEncode({'id': id, 'blob': blob})));
      final resp = await req.close().timeout(timeout);
      await resp.drain<void>().timeout(timeout);
      switch (resp.statusCode) {
        case 200:
          return;
        case 401:
          throw CloudException(401, 'La nube rechazó la clave de acceso.');
        case 404:
          throw CloudException(404, 'Tu buzón en la nube aún no admite órdenes: actualízalo con «npx wrangler deploy».');
        case 429:
          throw CloudException(429, 'Hay demasiadas órdenes esperando: enciende Nova para que las aplique.');
        default:
          throw CloudException(resp.statusCode, 'La nube respondió ${resp.statusCode}.');
      }
    } on CloudException {
      rethrow;
    } on SocketException {
      throw OfflineException('Sin internet para llegar a la nube.');
    } on TlsException {
      throw OfflineException('No se pudo establecer la conexión segura con la nube.');
    } on TimeoutException {
      throw OfflineException('La nube tardó demasiado en contestar.');
    } on HttpException catch (e) {
      throw OfflineException('Conexión con la nube interrumpida (${e.message}).');
    } finally {
      http.close(force: true);
    }
  }

  /// Baja la agenda. Con [since] (la revisión que ya tenemos) el buzón contesta «sin cambios» y no se descifra nada.
  Future<CloudPull> pull({String since = ''}) async {
    final http = HttpClient()..connectionTimeout = timeout;
    try {
      final uri = Uri.parse(
        '${config.url}/v1/snapshot${since.isEmpty ? '' : '?since=${Uri.encodeQueryComponent(since)}'}',
      );
      final req = await http.getUrl(uri).timeout(timeout);
      req.headers.set('Authorization', 'Bearer ${config.token}');
      req.headers.set('User-Agent', 'Nova-App/1');
      final resp = await req.close().timeout(timeout);
      final text = await resp.transform(utf8.decoder).join().timeout(timeout);
      Map<String, dynamic> body = {};
      try {
        final d = jsonDecode(text);
        if (d is Map<String, dynamic>) body = d;
      } on FormatException {
        // sin cuerpo JSON
      }
      final at = body['updated_at'];
      final pcAt = at is int ? DateTime.fromMillisecondsSinceEpoch(at * 1000) : null;
      switch (resp.statusCode) {
        case 200:
          break;
        case 401:
          throw CloudException(401, 'La nube rechazó la clave de acceso. Conéctate a tu Wi-Fi para que Nova te dé la nueva.');
        case 404:
          throw CloudException(404, 'La nube está vacía: el PC aún no ha subido la agenda.');
        default:
          throw CloudException(resp.statusCode, 'La nube respondió ${resp.statusCode}.');
      }
      if (body['unchanged'] == true) return CloudPull(null, pcAt);
      final blob = body['blob'];
      if (blob is! String) throw CloudException(502, 'La nube no devolvió datos.');
      try {
        return CloudPull(await decryptBlob(config.key, blob), pcAt);
      } on Object {
        throw CloudException(422, 'No pude abrir lo que hay en la nube (¿clave cambiada en el PC?).');
      }
    } on CloudException {
      rethrow;
    } on SocketException {
      throw OfflineException('Sin internet para llegar a la nube.');
    } on HandshakeException {
      throw OfflineException('No se pudo establecer la conexión segura con la nube.');
    } on TlsException {
      throw OfflineException('No se pudo establecer la conexión segura con la nube.');
    } on TimeoutException {
      throw OfflineException('La nube tardó demasiado en contestar.');
    } on HttpException catch (e) {
      throw OfflineException('Conexión con la nube interrumpida (${e.message}).');
    } finally {
      http.close(force: true);
    }
  }
}

const Duration _recheckEvery = Duration(hours: 6);

/// Pregunta a Nova (por la conexión local, ya vinculada) cuál es la nube, como mucho cada 6 h. Si Nova dice que ya no hay nube, la olvida.
/// Nunca lanza: si Nova no contesta o es una versión que no sabe de la nube, se queda con lo que había.
Future<CloudConfig?> refreshCloudConfig(
  NovaClient client,
  Store store,
  CloudConfig? current, {
  bool force = false,
}) async {
  final now = DateTime.now();
  if (!force && current != null && now.difference(current.checkedAt) < _recheckEvery && now.isAfter(current.checkedAt)) {
    return current;
  }
  try {
    final r = await client.get('cloud');
    if (r['enabled'] == true) {
      final cfg = CloudConfig.fromJson({...r, 'checked': now.millisecondsSinceEpoch});
      if (cfg != null) {
        await store.saveCloud(cfg);
        return cfg;
      }
      return current; // datos raros: mejor lo que ya funcionaba
    }
    await store.clearCloud(); // Nova dice que la nube está apagada
    return null;
  } on OfflineException {
    return current;
  } on ApiException {
    return current; // (un Nova antiguo contesta «no existe»)
  }
}

/// Manda al buzón las órdenes que aún no están allí (cifradas con la clave de la nube). → true si alguna salió.
/// Nunca lanza: sin internet se reintenta en la siguiente sincronización.
Future<bool> flushPendingCmds(CloudConfig cfg, List<PendingCmd> pending) async {
  var sentAny = false;
  for (final p in pending) {
    if (p.sent) continue;
    try {
      final blob = await encryptBlob(cfg.key, p.toWire(), aad: kCommandAad);
      await CloudClient(cfg).send(p.id, blob);
      p.sent = true;
      sentAny = true;
    } on Object {
      break; // sin internet, buzón lleno o desactualizado: se intenta más tarde, en el mismo orden
    }
  }
  return sentAny;
}

/// La nube rechazó la clave o no se pudo abrir lo que hay (el PC la cambió con --cloud rotate): se marca como «por confirmar» y la próxima
/// vez que Nova esté a la vista (tu Wi-Fi) se le pide la nueva, sin esperar las 6 h de siempre.
Future<CloudConfig> markCloudStale(Store store, CloudConfig c) async {
  final stale = c.withChecked(DateTime.fromMillisecondsSinceEpoch(0));
  await store.saveCloud(stale);
  return stale;
}

bool cloudKeyChanged(CloudException e) => e.status == 401 || e.status == 422;
