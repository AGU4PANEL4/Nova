// Guardado local: la clave de Nova en el almacén seguro de Android y la última agenda en un archivo (para verla sin conexión).
import 'dart:convert';
import 'dart:io';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:path_provider/path_provider.dart';

import 'cloud.dart';
import 'nova_client.dart';
import 'pending.dart';

class SavedSnapshot {
  SavedSnapshot(this.data, this.at);
  final Map<String, dynamic> data;
  final DateTime at;
}

class BgSyncInfo {
  BgSyncInfo(this.at, this.reached, this.viaCloud);
  final DateTime at;
  final bool reached; // true: habló con Nova; false: no hubo conexión (PC apagado u otra red)
  final bool viaCloud; // true: no llegó a Nova pero sí a la nube
}

class Store {
  static const FlutterSecureStorage _secure = FlutterSecureStorage();
  static const String _credKey = 'nova_credentials_v1';
  static const String _cloudKey = 'nova_cloud_v1';

  Future<Credentials?> loadCredentials() async {
    try {
      final raw = await _secure.read(key: _credKey);
      if (raw == null) return null;
      final j = jsonDecode(raw);
      return j is Map<String, dynamic> ? Credentials.fromJson(j) : null;
    } catch (_) {
      return null;
    }
  }

  Future<void> saveCredentials(Credentials c) =>
      _secure.write(key: _credKey, value: jsonEncode(c.toJson()));

  Future<CloudConfig?> loadCloud() async {
    try {
      final raw = await _secure.read(key: _cloudKey);
      if (raw == null) return null;
      final j = jsonDecode(raw);
      return j is Map<String, dynamic> ? CloudConfig.fromJson(j) : null;
    } catch (_) {
      return null;
    }
  }

  Future<void> saveCloud(CloudConfig c) =>
      _secure.write(key: _cloudKey, value: jsonEncode(c.toJson()));

  Future<void> clearCloud() async {
    try {
      await _secure.delete(key: _cloudKey);
    } catch (_) {}
  }

  Future<File> _snapshotFile() async {
    final dir = await getApplicationSupportDirectory();
    return File('${dir.path}/nova_snapshot.json');
  }

  Future<SavedSnapshot?> loadSnapshot() async {
    try {
      final f = await _snapshotFile();
      if (!await f.exists()) return null;
      final j = jsonDecode(await f.readAsString());
      if (j is! Map<String, dynamic> || j['data'] is! Map<String, dynamic>)
        return null;
      return SavedSnapshot(
        j['data'] as Map<String, dynamic>,
        DateTime.fromMillisecondsSinceEpoch(j['savedAt'] as int),
      );
    } catch (_) {
      return null;
    }
  }

  Future<void> saveSnapshot(Map<String, dynamic> data, DateTime at) async {
    try {
      final f = await _snapshotFile();
      await f.writeAsString(
        jsonEncode({'savedAt': at.millisecondsSinceEpoch, 'data': data}),
        flush: true,
      );
    } catch (_) {
      // sin copia local la app sigue funcionando; solo no se verá la agenda sin conexión
    }
  }

  // Cuándo corrió por última vez la sincronización en segundo plano y si llegó a hablar con Nova.
  Future<File> _pendingFile() async {
    final dir = await getApplicationSupportDirectory();
    return File('${dir.path}/nova_pending.json');
  }

  Future<List<PendingCmd>> loadPending() async {
    try {
      final f = await _pendingFile();
      if (!await f.exists()) return <PendingCmd>[];
      final j = jsonDecode(await f.readAsString());
      final items = j is Map ? j['items'] : null;
      if (items is! List) return <PendingCmd>[];
      return items.map(PendingCmd.fromJson).whereType<PendingCmd>().toList();
    } catch (_) {
      return <PendingCmd>[];
    }
  }

  Future<void> savePending(List<PendingCmd> items) async {
    try {
      final f = await _pendingFile();
      await f.writeAsString(
        jsonEncode({'items': [for (final p in items) p.toJson()]}),
        flush: true,
      );
    } catch (_) {}
  }

  Future<File> _bgFile() async {
    final dir = await getApplicationSupportDirectory();
    return File('${dir.path}/nova_bgsync.json');
  }

  Future<void> saveBgSync(DateTime at, {required bool reached, bool viaCloud = false}) async {
    try {
      final f = await _bgFile();
      await f.writeAsString(
        jsonEncode({'at': at.millisecondsSinceEpoch, 'reached': reached, 'cloud': viaCloud}),
        flush: true,
      );
    } catch (_) {}
  }

  Future<BgSyncInfo?> loadBgSync() async {
    try {
      final f = await _bgFile();
      if (!await f.exists()) return null;
      final j = jsonDecode(await f.readAsString());
      if (j is! Map<String, dynamic> || j['at'] is! int) return null;
      return BgSyncInfo(
        DateTime.fromMillisecondsSinceEpoch(j['at'] as int),
        j['reached'] == true,
        j['cloud'] == true,
      );
    } catch (_) {
      return null;
    }
  }

  Future<void> clearAll() async {
    try {
      await _secure.delete(key: _credKey);
      await _secure.delete(key: _cloudKey);
      final f = await _snapshotFile();
      if (await f.exists()) await f.delete();
      final b = await _bgFile();
      if (await b.exists()) await b.delete();
      final q = await _pendingFile();
      if (await q.exists()) await q.delete();
    } catch (_) {}
  }
}
