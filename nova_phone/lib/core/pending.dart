// Órdenes que el celular deja para Nova cuando no lo alcanza (crear o quitar un recordatorio) y cómo se ven mientras tanto.
// Dart puro (sin plugins): se prueba aparte con «dart run tool/pending_test.dart».
//
// Mientras Nova no las aplica, la app las muestra igual («en cola») y programa su alarma en el propio celular: suena aunque el PC siga
// apagado. Cuando Nova las aplica, la agenda trae su resultado en `cmds` y la orden deja de estar pendiente.
import 'dart:math';

class PendingCmd {
  PendingCmd({
    required this.id,
    required this.op,
    required this.data,
    required this.createdAt,
    this.sent = false,
  });

  final String id; // también va en la orden: Nova nunca aplica dos veces la misma
  final String op; // 'reminder_add' | 'reminder_delete' | 'reminder_delete_cmd'
  final Map<String, dynamic> data;
  final int createdAt; // segundos
  bool sent; // ya está en el buzón de la nube

  Map<String, dynamic> toJson() => {
    'id': id,
    'op': op,
    'data': data,
    'created': createdAt,
    'sent': sent,
  };

  /// Lo que se cifra y se deja en el buzón.
  Map<String, dynamic> toWire() => {
    'v': 1,
    'id': id,
    'op': op,
    ...data,
    'created': createdAt,
  };

  static PendingCmd? fromJson(Object? j) {
    if (j is! Map) return null;
    final id = j['id'], op = j['op'], data = j['data'], created = j['created'];
    if (id is! String || op is! String || data is! Map || created is! int) return null;
    return PendingCmd(
      id: id,
      op: op,
      data: Map<String, dynamic>.from(data),
      createdAt: created,
      sent: j['sent'] == true,
    );
  }
}

/// Un identificador nuevo (8-64 letras, números, «_» o «-»: lo único que acepta el buzón).
String newCmdId() {
  final r = Random.secure();
  final salt = List.generate(10, (_) => r.nextInt(16).toRadixString(16)).join();
  return 'c${DateTime.now().millisecondsSinceEpoch.toRadixString(36)}-$salt';
}

/// Las próximas veces (en segundos desde 1970) de un recordatorio que Nova aún no ha creado, dentro de [horizonDays] días.
List<int> occurrencesFor(
  Map<String, dynamic> data,
  DateTime now, {
  int horizonDays = 30,
}) {
  final repeat = data['repeat'];
  final horizon = now.add(Duration(days: horizonDays));
  if (repeat == 'once') {
    final at = data['at'];
    return at is num && DateTime.fromMillisecondsSinceEpoch(at.toInt() * 1000).isAfter(now)
        ? [at.toInt()]
        : <int>[];
  }
  final time = data['time'];
  final m = time is String ? RegExp(r'^(\d\d):(\d\d)$').firstMatch(time) : null;
  if (m == null || (repeat != 'daily' && repeat != 'weekdays')) return <int>[];
  final h = int.parse(m.group(1)!), min = int.parse(m.group(2)!);
  final out = <int>[];
  for (var d = 0; d <= horizonDays; d++) {
    final t = DateTime(now.year, now.month, now.day + d, h, min);
    if (!t.isAfter(now) || t.isAfter(horizon)) continue;
    if (repeat == 'weekdays' && t.weekday > DateTime.friday) continue;
    out.add(t.millisecondsSinceEpoch ~/ 1000);
  }
  return out;
}

/// Cómo se ve en la lista un recordatorio pendiente (mismo formato que los de la agenda, más `pending: true`).
Map<String, dynamic>? provisionalReminder(PendingCmd c, DateTime now) {
  if (c.op != 'reminder_add') return null;
  final text = c.data['text'];
  if (text is! String || text.trim().isEmpty) return null;
  return {
    'id': 'pending:${c.id}',
    'text': text.trim(),
    'repeat': c.data['repeat'] ?? 'once',
    'time': c.data['time'] ?? '',
    'days': <int>[],
    'occurrences': occurrencesFor(c.data, now),
    'pending': true,
  };
}

/// La agenda de Nova + lo que el celular ha pedido y Nova aún no ha aplicado: lo que se ve y lo que suena.
List<Map<String, dynamic>> mergePending(
  List<Map<String, dynamic>> reminders,
  List<PendingCmd> pending,
  DateTime now,
) {
  final hidden = <String>{
    for (final p in pending)
      if (p.op == 'reminder_delete' && p.data['rid'] is String) p.data['rid'] as String,
  };
  final out = [
    for (final r in reminders)
      if (!hidden.contains('${r['id']}')) r,
  ];
  for (final p in pending) {
    final r = provisionalReminder(p, now);
    if (r != null) out.add(r);
  }
  return out;
}

class Reconciled {
  Reconciled(this.keep, this.failures);
  final List<PendingCmd> keep; // lo que sigue pendiente
  final List<String> failures; // lo que Nova no pudo crear (para avisar)
}

/// Quita lo que Nova ya aplicó (según `cmds` de la agenda), lo que caducó y lo viejo (30 días). Una hora que ya pasó no es un fallo:
/// el celular ya sonó por su cuenta.
Reconciled reconcilePending(List<PendingCmd> pending, Object? results, DateTime now) {
  final done = <String, Map>{};
  if (results is List) {
    for (final r in results) {
      if (r is Map && r['id'] is String) done[r['id'] as String] = r;
    }
  }
  final nowSecs = now.millisecondsSinceEpoch ~/ 1000;
  final keep = <PendingCmd>[];
  final failures = <String>[];
  for (final p in pending) {
    final res = done[p.id];
    if (res != null) {
      final err = '${res['err'] ?? ''}';
      if (res['ok'] == false && p.op == 'reminder_add' && !err.contains('ya pasó')) {
        failures.add('«${p.data['text']}»: $err');
      }
      continue;
    }
    if (p.createdAt < nowSecs - 30 * 86400) continue;
    final at = p.data['at'];
    if (p.op == 'reminder_add' && p.data['repeat'] == 'once' && at is num && at < nowSecs - 60) continue;
    keep.add(p);
  }
  return Reconciled(keep, failures);
}
