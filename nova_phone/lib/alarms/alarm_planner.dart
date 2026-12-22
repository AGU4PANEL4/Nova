// Decide QUÉ alarmas tiene que tener programadas el celular, a partir de la copia de la agenda que mandó Nova.
// Es Dart puro (sin plugins): se prueba aparte (tool/alarm_test.dart).
import 'dart:convert';

import '../core/format.dart';

class PlannedAlarm {
  PlannedAlarm({
    required this.id,
    required this.kind,
    required this.when,
    required this.title,
    required this.body,
  });
  final int id;
  final String kind; // 'timer' | 'reminder'
  final DateTime when;
  final String title;
  final String body;
}

/// Un número estable (el mismo texto y la misma hora dan siempre el mismo id): así, al reprogramar no se duplica ni se pierde nada.
/// FNV-1a de 32 bits; se mantiene positivo y por encima de 100 (los ids bajos se reservan para pruebas).
int stableId(String key) {
  var h = 0x811c9dc5;
  for (final c in utf8.encode(key)) {
    h ^= c;
    h = (h * 0x01000193) & 0xFFFFFFFF;
  }
  var id = h & 0x7FFFFFFF;
  if (id < 100) id += 100;
  return id;
}

/// Las alarmas a programar: temporizadores y todas las próximas veces de cada recordatorio dentro de [horizonDays] días,
/// de la más cercana a la más lejana, con un tope de [maxAlarms] (Android limita las alarmas por app).
List<PlannedAlarm> planAlarms({
  required List<Map<String, dynamic>> timers,
  required List<Map<String, dynamic>> reminders,
  required DateTime now,
  int maxAlarms = 150,
  int horizonDays = 30,
}) {
  final horizon = now.add(Duration(days: horizonDays));
  final earliest = now.add(
    const Duration(seconds: 3),
  ); // lo que ya casi es «ahora» no se programa
  final out = <PlannedAlarm>[];
  final seen = <int>{};

  void add(String kind, Object? rawText, Object? rawWhen) {
    if (rawWhen is! num) return;
    final when = fromTs(rawWhen);
    if (!when.isAfter(earliest) || when.isAfter(horizon)) return;
    final text = (rawText is String && rawText.trim().isNotEmpty)
        ? rawText.trim()
        : (kind == 'timer' ? 'Tiempo cumplido' : 'Recordatorio');
    final id = stableId('$kind|$text|${when.millisecondsSinceEpoch ~/ 1000}');
    if (!seen.add(id)) return;
    out.add(
      PlannedAlarm(
        id: id,
        kind: kind,
        when: when,
        title: kind == 'timer' ? '⏱ Temporizador' : '⏰ Recordatorio',
        body: text,
      ),
    );
  }

  for (final t in timers) {
    add('timer', t['text'], t['when']);
  }
  for (final r in reminders) {
    final occ = r['occurrences'];
    if (occ is! List) continue;
    for (final o in occ) {
      add('reminder', r['text'], o);
    }
  }
  out.sort((a, b) => a.when.compareTo(b.when));
  return out.length > maxAlarms ? out.sublist(0, maxAlarms) : out;
}
