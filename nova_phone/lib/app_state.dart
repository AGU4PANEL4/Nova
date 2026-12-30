// El estado de la app: a qué Nova está vinculada, su última agenda y si hay conexión ahora.
import 'core/file_notices.dart';
import 'dart:async';

import 'package:flutter/foundation.dart';

import 'alarms/alarm_planner.dart';
import 'alarms/alarm_service.dart';
import 'background.dart';
import 'core/cloud.dart';
import 'core/nova_client.dart';
import 'core/pending.dart';
import 'core/updater.dart';
import 'core/pair_link.dart';
import 'core/store.dart';

class AppState extends ChangeNotifier {
  final Store _store = Store();
  final AlarmService alarms = AlarmService(); // las alarmas que suenan en este celular aunque Nova no esté
  Credentials? creds;
  NovaClient? _client;
  Map<String, dynamic>? snapshot; // lo último que mandó Nova (/api/sync)
  DateTime? syncedAt; // cuándo se comprobó por última vez
  bool online = false; // Nova (el PC) es alcanzable ahora mismo
  CloudConfig? cloud; // el buzón cifrado, si el PC lo configuró
  bool fromCloud = false; // la copia que se ve viene de la nube (Nova no estaba a la vista)
  DateTime? cloudAt; // cuándo subió el PC su última copia a la nube
  List<PendingCmd> pending = []; // lo que pedí sin Nova a la vista y Nova aún no ha aplicado
  String? notice; // algo que Nova no pudo hacer de lo que pedí (se enseña una vez)
  UpdateCheck? updateCheck; // qué dijo la última búsqueda de versiones nuevas
  bool checkingUpdate = false;
  UpdateInfo? get update => updateCheck?.status == UpdateStatus.available ? updateCheck!.info : null;
  bool get canQueue => cloud != null; // se pueden crear y quitar recordatorios sin Nova, vía la nube
  bool busy = false;
  bool ready = false;
  String? error;
  String _rev = '';

  bool get paired => creds != null;
  NovaClient get client => _client!;
  String get serverName => creds?.serverName ?? 'Nova';

  List<Map<String, dynamic>> _list(String key) {
    final v = snapshot?[key];
    return v is List
        ? v.whereType<Map<String, dynamic>>().toList()
        : <Map<String, dynamic>>[];
  }

  List<Map<String, dynamic>> get timers => _list('timers');
  List<Map<String, dynamic>> get reminders =>
      mergePending(_list('reminders'), pending, DateTime.now());
  List<Map<String, dynamic>> get notes {
    final n = snapshot?['notes'];
    final items = n is Map ? n['items'] : null;
    return items is List
        ? items.whereType<Map<String, dynamic>>().toList()
        : <Map<String, dynamic>>[];
  }

  Future<void> init() async {
    creds = await _store.loadCredentials();
    if (creds != null) {
      _client = NovaClient.fromCredentials(creds!);
      cloud = await _store.loadCloud();
      pending = await _store.loadPending();
      final saved = await _store.loadSnapshot();
      if (saved != null) {
        snapshot = saved.data;
        syncedAt = saved.at;
        _rev = (saved.data['rev'] as String?) ?? '';
      }
    }
    ready = true;
    notifyListeners();
    if (paired) {
      unawaited(alarms.ensurePermissions().then((_) => syncAlarms()));
      unawaited(refresh());
      unawaited(BackgroundSync.enable()); // sincroniza solo cada ~15 min aunque la app esté cerrada
      unawaited(checkUpdate()); // ¿hay una versión nueva en GitHub? (una vez por arranque)
    }
  }

  /// Programa en el celular las alarmas de la copia que tenemos (también sin conexión).
  Future<void> syncAlarms() async {
    if (!paired) return;
    await alarms.sync(
      planAlarms(timers: timers, reminders: reminders, now: DateTime.now()),
    );
    notifyListeners();
  }

  Future<void> pair(PairLink link, String deviceName) async {
    final c = await NovaClient.pair(link, deviceName);
    await _store.saveCredentials(c);
    creds = c;
    _client = NovaClient.fromCredentials(c);
    snapshot = null;
    _rev = '';
    cloud = null;
    notifyListeners();
    await alarms.ensurePermissions();
    unawaited(BackgroundSync.enable());
    cloud = await refreshCloudConfig(_client!, _store, null, force: true); // la nube llega con la vinculación
    await refresh(force: true);
  }

  /// Pregunta a Nova si cambió algo y, si sí, guarda la copia nueva. Sin conexión conserva la última copia.
  Future<void> refresh({bool force = false}) async {
    if (!paired || busy) return;
    busy = true;
    notifyListeners();
    try {
      final data = await client.get(
        'sync',
        query: {'days': '30', if (!force && _rev.isNotEmpty) 'since': _rev},
      );
      if (data['unchanged'] != true) {
        snapshot = data;
        _rev = (data['rev'] as String?) ?? '';
        await _store.saveSnapshot(data, DateTime.now());
      }
      syncedAt = DateTime.now();
      online = true;
      unawaited(checkNewFiles(client));
      fromCloud = false;
      error = null;
      cloud = await refreshCloudConfig(client, _store, cloud); // como mucho cada 6 h
      await _reconcile();
      await syncAlarms(); // también cuando no cambió nada: la ventana de 30 días avanza y entran alarmas nuevas
    } on OfflineException catch (e) {
      online = false;
      error = e.message;
      await _pullFromCloud(); // sin Nova a la vista: lo último que subió el PC al buzón
    } on ApiException catch (e) {
      if (e.unauthorized) {
        await _forget();
        error = 'Este celular ya no está vinculado a Nova. Vuelve a escanear el QR.';
      } else {
        error = e.message;
      }
    } finally {
      busy = false;
      notifyListeners();
    }
  }

  /// Con Nova fuera de alcance (otra red, PC apagado), baja la agenda del buzón en la nube. Si no hay nube o falla, se queda la última copia.
  Future<void> _pullFromCloud() async {
    final c = cloud;
    if (c == null) return;
    try {
      final r = await CloudClient(c).pull(since: _rev);
      final data = r.data;
      if (data != null) {
        snapshot = data;
        _rev = (data['rev'] as String?) ?? '';
        await _store.saveSnapshot(data, DateTime.now());
      }
      syncedAt = DateTime.now();
      cloudAt = r.pcAt;
      fromCloud = true;
      error = null;
      await _reconcile();
      await syncAlarms();
    } on OfflineException catch (e) {
      error = '${error ?? 'Sin conexión'} · ${e.message}';
    } on CloudException catch (e) {
      error = e.message;
      if (cloudKeyChanged(e)) cloud = await markCloudStale(_store, c); // se vuelve a pedir a Nova en cuanto esté a la vista
    }
  }

  /// Busca una versión nueva de la app en las Releases de GitHub. Sin [manual], solo una vez por arranque.
  Future<void> checkUpdate({bool manual = false}) async {
    if (checkingUpdate || (!manual && updateCheck != null)) return;
    checkingUpdate = true;
    notifyListeners();
    updateCheck = await checkForUpdate();
    checkingUpdate = false;
    notifyListeners();
  }

  /// «Pedir de nuevo a Nova»: vuelve a recibir la dirección, el token y la clave de la nube (hace falta tu Wi-Fi con Nova encendido).
  Future<void> renewCloud() async {
    final c = cloud;
    if (c != null) cloud = await markCloudStale(_store, c);
    await refresh(force: true);
  }

  /// Quita de «pendientes» lo que Nova ya aplicó (la agenda trae el resultado) y manda al buzón lo que aún no ha salido.
  Future<void> _reconcile() async {
    if (pending.isEmpty) return;
    final r = reconcilePending(pending, snapshot?['cmds'], DateTime.now());
    if (r.keep.length != pending.length) {
      pending = r.keep;
      await _store.savePending(pending);
    }
    if (r.failures.isNotEmpty) notice = 'Nova no pudo crear:\n${r.failures.join('\n')}';
    unawaited(flushPending());
  }

  Future<void> flushPending() async {
    final c = cloud;
    if (c == null || pending.isEmpty) return;
    if (await flushPendingCmds(c, pending)) await _store.savePending(pending);
  }

  void clearNotice() {
    notice = null;
    notifyListeners();
  }

  Future<void> _enqueue(List<PendingCmd> next) async {
    pending = next;
    await _store.savePending(pending);
    await syncAlarms(); // la alarma queda en el celular al momento
    notifyListeners();
    unawaited(flushPending());
  }

  /// Crea un recordatorio SIN Nova a la vista: suena en el celular ya, y Nova lo crea de verdad cuando esté encendido y con internet.
  /// [repeat]: 'once' (con [at]), 'daily' o 'weekdays' (con [time], «HH:MM»).
  Future<void> queueReminder({
    required String text,
    required String repeat,
    DateTime? at,
    String time = '',
  }) async {
    if (!canQueue) throw StateError('La nube no está configurada.');
    final data = <String, dynamic>{'text': text.trim(), 'repeat': repeat};
    if (repeat == 'once') {
      if (at == null) throw ArgumentError('Falta la fecha y la hora.');
      if (!at.isAfter(DateTime.now())) throw ArgumentError('Esa hora ya pasó.');
      data['at'] = at.millisecondsSinceEpoch ~/ 60000 * 60; // al minuto
    } else {
      data['time'] = time;
    }
    await _enqueue([
      ...pending,
      PendingCmd(
        id: newCmdId(),
        op: 'reminder_add',
        data: data,
        createdAt: DateTime.now().millisecondsSinceEpoch ~/ 1000,
      ),
    ]);
  }

  /// Quita un recordatorio SIN Nova a la vista (deja de sonar aquí al momento; Nova lo quita cuando pueda).
  Future<void> queueDelete(Map<String, dynamic> r) async {
    final id = '${r['id']}';
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    if (r['pending'] == true) {
      final cmdId = id.replaceFirst('pending:', '');
      final mine = pending.where((p) => p.id == cmdId).toList();
      final rest = pending.where((p) => p.id != cmdId).toList();
      // si la orden de crearlo aún no salió del celular, basta con olvidarla; si salió, hay que pedir que se quite
      final needsCancel = mine.any((p) => p.sent);
      await _enqueue([
        ...rest,
        if (needsCancel)
          PendingCmd(id: newCmdId(), op: 'reminder_delete_cmd', data: {'cmd': cmdId}, createdAt: now),
      ]);
    } else {
      await _enqueue([
        ...pending,
        PendingCmd(id: newCmdId(), op: 'reminder_delete', data: {'rid': id}, createdAt: now),
      ]);
    }
  }

  /// Ejecuta una orden contra Nova y después actualiza la copia. Los errores llegan a quien llama (para enseñarlos).
  Future<T> act<T>(Future<T> Function(NovaClient c) action) async {
    try {
      final r = await action(client);
      online = true;
      unawaited(refresh(force: true));
      return r;
    } on OfflineException {
      online = false;
      notifyListeners();
      rethrow;
    }
  }

  Future<void> unpair() async {
    try {
      await client.post('unpair');
    } catch (_) {
      // aunque Nova no conteste, este celular olvida la vinculación (se puede quitar también desde Ajustes de Nova)
    }
    await _forget();
  }

  Future<void> _forget() async {
    await BackgroundSync.disable();
    await alarms.cancelAll(); // sin vínculo no debe sonar nada de este Nova
    await _store.clearAll();
    creds = null;
    _client = null;
    snapshot = null;
    _rev = '';
    online = false;
    cloud = null;
    fromCloud = false;
    cloudAt = null;
    pending = [];
    notice = null;
    notifyListeners();
  }
}
