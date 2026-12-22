// Prueba la lógica de lo que el celular pide a Nova sin conexión. Ejecútalo con:  dart run tool/pending_test.dart
import '../lib/core/pending.dart';

var fallos = 0;
void check(bool ok, String text) {
  print('${ok ? '✔' : '✘'} $text');
  if (!ok) fallos++;
}

int secs(DateTime d) => d.millisecondsSinceEpoch ~/ 1000;

PendingCmd add(Map<String, dynamic> data, {String id = 'cmd-prueba-0001', bool sent = false}) =>
    PendingCmd(id: id, op: 'reminder_add', data: data, createdAt: secs(DateTime.now()), sent: sent);

void main() {
  // miércoles 23 dic 2026, 10:00
  final now = DateTime(2026, 12, 23, 10, 0);

  // ── una vez
  final once = add({'text': 'llamar al banco', 'repeat': 'once', 'at': secs(now) + 3600});
  var r = provisionalReminder(once, now)!;
  check(r['pending'] == true && r['id'] == 'pending:cmd-prueba-0001', 'un recordatorio pendiente se marca y tiene id propio');
  check((r['occurrences'] as List).length == 1 && (r['occurrences'] as List).first == secs(now) + 3600, 'una vez: una sola hora');
  check(occurrencesFor({'repeat': 'once', 'at': secs(now) - 5}, now).isEmpty, 'una hora que ya pasó no suena');

  // ── cada día: 31 días de ventana, desde hoy si aún no pasó la hora
  var occ = occurrencesFor({'repeat': 'daily', 'time': '11:30'}, now);
  check(occ.length == 30 && occ.first == secs(DateTime(2026, 12, 23, 11, 30)), 'diario 11:30 empieza hoy (aún no pasó) y cubre 30 días (hasta el 21 ene): ${occ.length}');
  occ = occurrencesFor({'repeat': 'daily', 'time': '09:00'}, now);
  check(occ.first == secs(DateTime(2026, 12, 24, 9, 0)), 'diario 09:00 empieza mañana (hoy ya pasó)');

  // ── lunes a viernes: el sábado 26 y el domingo 27 no
  occ = occurrencesFor({'repeat': 'weekdays', 'time': '09:30'}, now);
  final days = occ.map((s) => DateTime.fromMillisecondsSinceEpoch(s * 1000).weekday).toSet();
  check(!days.contains(DateTime.saturday) && !days.contains(DateTime.sunday), 'de lunes a viernes no incluye fines de semana');
  check(occ.contains(secs(DateTime(2026, 12, 28, 9, 30))) && !occ.contains(secs(DateTime(2026, 12, 26, 9, 30))), 'viernes→lunes: salta sábado y domingo');
  check(occurrencesFor({'repeat': 'daily', 'time': 'mal'}, now).isEmpty, 'hora mal escrita: nada');
  check(occurrencesFor({'repeat': 'monthly', 'time': '09:00'}, now).isEmpty, 'repetición no admitida: nada');

  // ── mezclar con la agenda de Nova
  final agenda = [
    {'id': 'a1', 'text': 'vitaminas', 'occurrences': [secs(now) + 100]},
    {'id': 'a2', 'text': 'gimnasio', 'occurrences': [secs(now) + 200]},
  ];
  final del = PendingCmd(id: 'cmd-borrar-0001', op: 'reminder_delete', data: {'rid': 'a1'}, createdAt: secs(now));
  var m = mergePending(agenda, [once, del], now);
  check(m.map((e) => e['id']).toList().toString() == '[a2, pending:cmd-prueba-0001]', 'quitar oculta el de Nova y crear lo añade: $m');
  check(mergePending(agenda, [], now).length == 2, 'sin pendientes, la agenda queda igual');

  // ── cuando Nova ya aplicó las órdenes
  var rec = reconcilePending([once, del], [{'id': 'cmd-prueba-0001', 'ok': true, 'err': ''}], now);
  check(rec.keep.length == 1 && rec.keep.first.id == 'cmd-borrar-0001' && rec.failures.isEmpty, 'lo aplicado deja de estar pendiente; lo demás sigue');
  rec = reconcilePending([once], [{'id': 'cmd-prueba-0001', 'ok': false, 'err': 'no entendí la hora'}], now);
  check(rec.keep.isEmpty && rec.failures.length == 1 && rec.failures.first.contains('llamar al banco'), 'si Nova no pudo, se avisa: ${rec.failures}');
  rec = reconcilePending([once], [{'id': 'cmd-prueba-0001', 'ok': false, 'err': 'esa hora ya pasó'}], now);
  check(rec.keep.isEmpty && rec.failures.isEmpty, '«ya pasó» no es un fallo: el celular ya sonó solo');
  rec = reconcilePending([once], null, now);
  check(rec.keep.length == 1, 'sin resultados todavía, sigue pendiente');
  final caducada = add({'text': 'x', 'repeat': 'once', 'at': secs(now) - 600});
  check(reconcilePending([caducada], null, now).keep.isEmpty, 'una vez que ya pasó y nadie aplicó: se descarta');
  final vieja = PendingCmd(id: 'cmd-vieja-00001', op: 'reminder_delete', data: {'rid': 'z'}, createdAt: secs(now) - 31 * 86400);
  check(reconcilePending([vieja], null, now).keep.isEmpty, 'a los 30 días se descarta');

  // ── guardar y leer
  final back = PendingCmd.fromJson(once.toJson())!;
  check(back.id == once.id && back.op == once.op && back.data['text'] == 'llamar al banco' && !back.sent, 'se guarda y se lee igual');
  check(PendingCmd.fromJson({'id': 1}) == null && PendingCmd.fromJson('x') == null, 'datos raros no rompen');
  final wire = once.toWire();
  check(wire['v'] == 1 && wire['id'] == once.id && wire['op'] == 'reminder_add' && wire['text'] == 'llamar al banco' && wire['at'] == once.data['at'], 'lo que viaja al PC tiene el formato que espera');

  // ── identificadores
  final ids = {for (var i = 0; i < 200; i++) newCmdId()};
  check(ids.length == 200 && ids.every((i) => RegExp(r'^[A-Za-z0-9_-]{8,64}$').hasMatch(i)), 'los ids son únicos y los acepta el buzón');

  if (fallos > 0) throw StateError('$fallos comprobaciones fallaron');
}
