// Sincronización en segundo plano: cada ~15 min (el mínimo que permite Android) el celular le pregunta a Nova si cambió algo
// y reprograma sus alarmas, SIN abrir la app. Con el PC encendido y el celular en la misma Wi-Fi habla con Nova; si no hay
// conexión con Nova, usa la copia de la nube (si el PC la configuró); y si tampoco hay, se queda la última copia y las alarmas ya programadas.
import 'core/file_notices.dart';
import 'dart:ui' show DartPluginRegistrant;

import 'package:workmanager/workmanager.dart';

import 'alarms/alarm_planner.dart';
import 'alarms/alarm_service.dart';
import 'core/cloud.dart';
import 'core/nova_client.dart';
import 'core/pending.dart';
import 'core/store.dart';

const String kSyncTask = 'nova_sync';

/// Punto de entrada que Android ejecuta en segundo plano (otro «isolate»: no comparte nada con la app abierta).
@pragma('vm:entry-point')
void novaCallbackDispatcher() {
  Workmanager().executeTask((task, inputData) async {
    DartPluginRegistrant.ensureInitialized();
    try {
      await runBackgroundSync();
    } catch (_) {
      // nunca debe fallar en bucle: la próxima ejecución lo intentará de nuevo
    }
    return true;
  });
}

List<Map<String, dynamic>> _maps(Object? v) => v is List
    ? v.whereType<Map<String, dynamic>>().toList()
    : <Map<String, dynamic>>[];

/// Una pasada de sincronización: copia nueva si cambió algo + alarmas reprogramadas (también sin conexión, porque la ventana de 30 días avanza).
Future<void> runBackgroundSync() async {
  final store = Store();
  final creds = await store.loadCredentials();
  if (creds == null) return; // sin vínculo no hay nada que hacer
  final alarms = AlarmService();
  final saved = await store.loadSnapshot();
  var data = saved?.data;
  final rev = (data?['rev'] as String?) ?? '';
  var reached = false;
  var viaCloud = false;
  var cloud = await store.loadCloud();
  var pending = await store.loadPending();
  final client = NovaClient.fromCredentials(creds);
  try {
    final r = await client.get(
      'sync',
      query: {'days': '30', if (rev.isNotEmpty) 'since': rev},
    );
    reached = true;
    await checkNewFiles(client);
    if (r['unchanged'] != true) {
      data = r;
      await store.saveSnapshot(r, DateTime.now());
    }
    cloud = await refreshCloudConfig(client, store, cloud); // la nube que configuró el PC, como mucho cada 6 h
  } on OfflineException {
    // PC apagado u otra red: probamos con la nube; si tampoco, seguimos con la última copia
    final cfg = cloud;
    if (cfg != null) {
      try {
        final c = await CloudClient(cfg).pull(since: rev);
        viaCloud = true;
        if (c.data != null) {
          data = c.data;
          await store.saveSnapshot(c.data!, DateTime.now());
        }
      } on OfflineException {
        // sin internet
      } on CloudException catch (e) {
        // buzón vacío o clave cambiada: se queda la última copia; si cambió la clave, se pedirá la nueva en cuanto Nova esté a la vista
        if (cloudKeyChanged(e)) await markCloudStale(store, cfg);
      }
    }
  } on ApiException catch (e) {
    if (e.unauthorized) {
      // Nova ya no reconoce este celular: no debe sonar nada de ese vínculo
      await alarms.cancelAll();
      await store.clearAll();
    }
    return;
  }
  if (data != null) {
    // lo que pedí desde el celular y Nova aún no ha aplicado también suena (y lo ya aplicado deja de contarse dos veces)
    if (pending.isNotEmpty) {
      final r = reconcilePending(pending, data['cmds'], DateTime.now());
      pending = r.keep;
      if (cloud != null) await flushPendingCmds(cloud, pending);
      await store.savePending(pending);
    }
    await alarms.sync(
      planAlarms(
        timers: _maps(data['timers']),
        reminders: mergePending(_maps(data['reminders']), pending, DateTime.now()),
        now: DateTime.now(),
      ),
    );
  }
  await store.saveBgSync(DateTime.now(), reached: reached, viaCloud: viaCloud);
}

class BackgroundSync {
  /// Activa la tarea periódica (se puede llamar en cada arranque: Android no la duplica).
  static Future<void> enable() async {
    try {
      await Workmanager().initialize(novaCallbackDispatcher);
      await Workmanager().registerPeriodicTask(
        kSyncTask,
        kSyncTask,
        frequency: const Duration(minutes: 15),
        constraints: Constraints(networkType: NetworkType.connected), // con la nube, también sirve con datos móviles
      );
    } catch (_) {
      // sin tarea en segundo plano la app sigue funcionando: sincroniza al abrirla
    }
  }

  static Future<void> disable() async {
    try {
      await Workmanager().cancelByUniqueName(kSyncTask);
    } catch (_) {}
  }
}
