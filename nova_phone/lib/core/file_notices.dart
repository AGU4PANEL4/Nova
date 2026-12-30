// Notificación de la propia app cuando el PC deja un archivo nuevo para el celular.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:path_provider/path_provider.dart';

import 'nova_client.dart';

const NotificationDetails _details = NotificationDetails(
  android: AndroidNotificationDetails(
    'nova_archivos',
    'Archivos del PC',
    channelDescription: 'Avisa cuando Nova te envía un archivo',
    importance: Importance.high,
    priority: Priority.high,
  ),
);

bool _busy = false;

/// Nunca lanza. La primera vez solo apunta lo que ya había, sin avisar.
Future<void> checkNewFiles(NovaClient client) async {
  if (_busy) return;
  _busy = true;
  try {
    final list = (await client.get('files'))['files'];
    if (list is! List) return;
    final dir = await getApplicationSupportDirectory();
    final memo = File('${dir.path}/archivos_vistos.json');
    final current = <String, String>{
      for (final f in list.whereType<Map<String, dynamic>>()) '${f['name']}|${f['modified']}': '${f['name']}',
    };
    if (await memo.exists()) {
      final seen = (jsonDecode(await memo.readAsString()) as List).toSet();
      final fresh = [for (final e in current.entries) if (!seen.contains(e.key)) e.value];
      if (fresh.isNotEmpty) {
        final plugin = FlutterLocalNotificationsPlugin();
        await plugin.initialize(
          settings: const InitializationSettings(android: AndroidInitializationSettings('@mipmap/ic_launcher')),
        );
        final names = fresh.take(3).join(', ') + (fresh.length > 3 ? ' y ${fresh.length - 3} más' : '');
        await plugin.show(
          id: 8,
          title: 'Nova te envió un archivo',
          body: '$names. Ábrelo en Nova → Archivos.',
          notificationDetails: _details,
        );
      }
    }
    await memo.writeAsString(jsonEncode(current.keys.toList()));
  } on Object {
    // sin conexión o sin permiso: se intentará en la próxima sincronización
  } finally {
    _busy = false;
  }
}
