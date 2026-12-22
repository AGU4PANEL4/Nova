// Las alarmas del propio celular: suenan a su hora aunque el PC esté apagado, la app cerrada y sin internet.
// Usa flutter_local_notifications (versión 23): cada alarma es una notificación programada de una sola vez, con la hora EXACTA que calculó Nova
// (por eso no hace falta saber en qué zona horaria estás). Tras un reinicio, el propio plugin las vuelve a programar.
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:timezone/timezone.dart' as tz;

import 'alarm_planner.dart';

class AlarmService {
  final FlutterLocalNotificationsPlugin _plugin =
      FlutterLocalNotificationsPlugin();
  bool _ready = false;

  bool notificationsAllowed =
      true; // el permiso de notificaciones de Android 13+
  bool exactAllowed = true; // el permiso de alarmas exactas
  int scheduled = 0; // cuántas alarmas hay programadas ahora
  DateTime? nextAlarm;
  String? error;

  static const int _testId = 7;
  static const String _channelId = 'nova_alarmas';

  static const AndroidNotificationDetails _android = AndroidNotificationDetails(
    _channelId,
    'Alarmas de Nova',
    channelDescription: 'Recordatorios y temporizadores de Nova',
    importance: Importance.max,
    priority: Priority.high,
    category: AndroidNotificationCategory.alarm,
    audioAttributesUsage: AudioAttributesUsage.alarm,
    visibility: NotificationVisibility.public,
    playSound: true,
    enableVibration: true,
  );
  static const NotificationDetails _details = NotificationDetails(
    android: _android,
  );

  AndroidFlutterLocalNotificationsPlugin? get _impl => _plugin
      .resolvePlatformSpecificImplementation<
        AndroidFlutterLocalNotificationsPlugin
      >();

  Future<void> init() async {
    if (_ready) return;
    const settings = InitializationSettings(
      android: AndroidInitializationSettings('@mipmap/ic_launcher'),
    );
    await _plugin.initialize(settings: settings);
    final impl = _impl;
    await impl?.createNotificationChannel(
      const AndroidNotificationChannel(
        _channelId,
        'Alarmas de Nova',
        description: 'Recordatorios y temporizadores de Nova',
        importance: Importance.max,
        audioAttributesUsage: AudioAttributesUsage.alarm,
        playSound: true,
        enableVibration: true,
      ),
    );
    _ready = true;
    await refreshPermissions();
  }

  /// Pide el permiso de notificaciones (Android 13+) y mira si se pueden programar alarmas exactas.
  Future<void> ensurePermissions() async {
    await init();
    final impl = _impl;
    if (impl == null) return;
    try {
      await impl.requestNotificationsPermission();
    } catch (e) {
      error = '$e';
    }
    await refreshPermissions();
  }

  Future<void> refreshPermissions() async {
    final impl = _impl;
    if (impl == null) return;
    try {
      notificationsAllowed = (await impl.areNotificationsEnabled()) ?? true;
      exactAllowed = (await impl.canScheduleExactNotifications()) ?? true;
    } catch (e) {
      error = '$e';
    }
  }

  Future<void> openNotificationSettings() async {
    await _plugin.openAppNotificationSettings();
  }

  Future<void> requestExactAlarms() async {
    await _impl?.requestExactAlarmsPermission();
    await refreshPermissions();
  }

  Future<void> _schedule(
    PlannedAlarm a,
    Set<int> have,
    AndroidScheduleMode mode,
  ) async {
    await _plugin.zonedSchedule(
      id: a.id,
      title: a.title,
      body: a.body,
      scheduledDate: tz.TZDateTime.fromMillisecondsSinceEpoch(
        tz.UTC,
        a.when.millisecondsSinceEpoch,
      ),
      notificationDetails: _details,
      androidScheduleMode: mode,
    );
  }

  /// Deja programadas EXACTAMENTE las alarmas de [plan]: añade las que faltan y quita las que ya no tocan (borradas, cambiadas, pasadas).
  Future<void> sync(List<PlannedAlarm> plan) async {
    try {
      await init();
      await refreshPermissions();
      final pending = await _plugin.pendingNotificationRequests();
      final have = {for (final p in pending) p.id};
      final want = {for (final a in plan) a.id};
      for (final id in have.difference(want)) {
        if (id != _testId) await _plugin.cancel(id: id);
      }
      var mode = exactAllowed
          ? AndroidScheduleMode.exactAllowWhileIdle
          : AndroidScheduleMode.inexactAllowWhileIdle;
      for (final a in plan) {
        if (have.contains(a.id)) continue;
        try {
          await _schedule(a, have, mode);
        } catch (e) {
          // si Android no deja las exactas, se programan aproximadas: es mejor que se retrase un poco a que no suene
          if (mode == AndroidScheduleMode.exactAllowWhileIdle) {
            exactAllowed = false;
            mode = AndroidScheduleMode.inexactAllowWhileIdle;
            await _schedule(a, have, mode);
          } else {
            rethrow;
          }
        }
      }
      scheduled = plan.length;
      nextAlarm = plan.isEmpty ? null : plan.first.when;
      error = null;
    } catch (e) {
      error = '$e';
    }
  }

  /// Una alarma de prueba para comprobar que suena (también con la pantalla apagada).
  Future<void> testIn(Duration d) async {
    await ensurePermissions();
    final when = DateTime.now().add(d);
    await _schedule(
      PlannedAlarm(
        id: _testId,
        kind: 'test',
        when: when,
        title: '🔔 Prueba de Nova',
        body: 'Si oyes esto, las alarmas del celular funcionan.',
      ),
      {},
      exactAllowed
          ? AndroidScheduleMode.exactAllowWhileIdle
          : AndroidScheduleMode.inexactAllowWhileIdle,
    );
  }

  Future<void> cancelAll() async {
    try {
      await init();
      await _plugin.cancelAllPendingNotifications();
      scheduled = 0;
      nextAlarm = null;
    } catch (e) {
      error = '$e';
    }
  }
}
