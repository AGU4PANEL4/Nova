// Formatos de fecha y hora en español, sin paquetes.
const _dias = ['lun', 'mar', 'mié', 'jue', 'vie', 'sáb', 'dom'];
const _meses = [
  'ene',
  'feb',
  'mar',
  'abr',
  'may',
  'jun',
  'jul',
  'ago',
  'sep',
  'oct',
  'nov',
  'dic',
];

DateTime fromTs(Object? ts) =>
    DateTime.fromMillisecondsSinceEpoch(((ts as num) * 1000).round());

String two(int n) => n.toString().padLeft(2, '0');

String hhmm(DateTime d) => '${two(d.hour)}:${two(d.minute)}';

/// «hoy 18:30», «mañana 09:00», «mié 23 dic 08:00».
String whenText(DateTime d, [DateTime? now]) {
  final n = now ?? DateTime.now();
  final today = DateTime(n.year, n.month, n.day);
  final day = DateTime(d.year, d.month, d.day);
  final diff = day.difference(today).inDays;
  if (diff == 0) return 'hoy ${hhmm(d)}';
  if (diff == 1) return 'mañana ${hhmm(d)}';
  return '${_dias[d.weekday - 1]} ${d.day} ${_meses[d.month - 1]} ${hhmm(d)}';
}

/// Cuenta atrás: «9:41», «1:02:03».
String remainingText(Duration d) {
  final s = d.inSeconds < 0 ? 0 : d.inSeconds;
  final h = s ~/ 3600, m = (s % 3600) ~/ 60, x = s % 60;
  return h > 0 ? '$h:${two(m)}:${two(x)}' : '$m:${two(x)}';
}

String repeatText(String repeat, List<dynamic> days) {
  switch (repeat) {
    case 'daily':
      return 'todos los días';
    case 'weekdays':
      return 'de lunes a viernes';
    case 'weekly':
      return days.isEmpty
          ? 'cada semana'
          : 'cada semana (${days.map((d) => d is int && d >= 0 && d < 7 ? _dias[d] : d.toString()).join(', ')})';
    case 'monthly':
      return 'cada mes';
    default:
      return '';
  }
}

/// La próxima vez (a partir de [now]) de una lista de instantes, o null si no queda ninguna.
DateTime? nextOccurrence(List<dynamic> occurrences, DateTime now) {
  DateTime? best;
  for (final o in occurrences) {
    final d = fromTs(o);
    if (!d.isBefore(now) && (best == null || d.isBefore(best))) best = d;
  }
  return best;
}

String sizeText(int bytes) => bytes >= 1048576
    ? '${(bytes / 1048576).toStringAsFixed(1)} MB'
    : '${(bytes / 1024).ceil().clamp(1, 1 << 30)} KB';
