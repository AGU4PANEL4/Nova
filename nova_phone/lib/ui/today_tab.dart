import 'dart:ui' show FontFeature;

import 'package:flutter/material.dart';

import '../app_state.dart';
import '../core/format.dart';
import '../core/updater.dart';
import 'common.dart';

class TodayTab extends StatelessWidget {
  const TodayTab({super.key, required this.state});
  final AppState state;

  Future<void> _newTimer(BuildContext context) async {
    final v = await askFields(context, 'Temporizador', [
      Field('Minutos', number: true, hint: '10'),
      Field('Para qué (opcional)', hint: 'la pasta'),
    ]);
    if (v == null || !context.mounted) return;
    final minutes = double.tryParse(v[0].replaceAll(',', '.'));
    if (minutes == null || minutes <= 0) {
      toast(context, 'Escribe cuántos minutos.', bad: true);
      return;
    }
    final ok = await guarded(
      context,
      () => state.act(
        (c) => c.post('timers', {'minutes': minutes, 'message': v[1]}),
      ),
    );
    if (ok && context.mounted) toast(context, 'Temporizador creado');
  }

  /// Sin Nova a la vista pero con la nube: formulario con fecha y hora (el celular tiene que entender la hora por sí mismo para dejar la alarma).
  Future<void> _newReminderQueued(BuildContext context) async {
    final r = await showDialog<_NewReminder>(
      context: context,
      builder: (_) => const _ReminderDialog(),
    );
    if (r == null || !context.mounted) return;
    try {
      await state.queueReminder(
        text: r.text,
        repeat: r.repeat,
        at: r.at,
        time: r.time,
      );
      if (context.mounted) {
        toast(
          context,
          r.repeat == 'once'
              ? 'Listo: ${whenText(r.at)}. Sonará aunque Nova esté apagado.'
              : 'Listo. Sonará aunque Nova esté apagado.',
        );
      }
    } on ArgumentError catch (e) {
      if (context.mounted) toast(context, '${e.message}', bad: true);
    }
  }

  Future<void> _remove(Map<String, dynamic> r) async {
    if (r['pending'] == true || (!state.online && state.canQueue)) {
      await state.queueDelete(r);
      return;
    }
    await state.act(
      (c) => c.delete('reminders/${Uri.encodeComponent('${r['id']}')}'),
    );
  }

  Future<void> _newReminder(BuildContext context) async {
    if (!state.online && state.canQueue) {
      await _newReminderQueued(context);
      return;
    }
    final v = await askFields(context, 'Recordatorio', [
      Field('Qué y cuándo', hint: 'mañana 9:30 llamar al banco'),
    ]);
    if (v == null || v[0].isEmpty || !context.mounted) return;
    final ok = await guarded(context, () async {
      final r = await state.act((c) => c.post('reminders', {'text': v[0]}));
      final created = r['created'];
      if (context.mounted && created is Map && created['when'] != null)
        toast(context, 'Listo: ${whenText(fromTs(created['when']))}');
    });
    if (!ok) return;
  }

  Future<void> _create(BuildContext context) async {
    final what = await showModalBottomSheet<String>(
      context: context,
      builder: (ctx) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            ListTile(
              leading: const Icon(Icons.timer_outlined),
              title: const Text('Temporizador'),
              onTap: () => Navigator.pop(ctx, 'timer'),
            ),
            ListTile(
              leading: const Icon(Icons.alarm_add_outlined),
              title: const Text('Recordatorio'),
              onTap: () => Navigator.pop(ctx, 'reminder'),
            ),
          ],
        ),
      ),
    );
    if (!context.mounted) return;
    if (what == 'timer') await _newTimer(context);
    if (what == 'reminder') await _newReminder(context);
  }

  @override
  Widget build(BuildContext context) {
    final now = DateTime.now();
    final timers = state.timers;
    final reminders = [...state.reminders];
    DateTime? nextOf(Map<String, dynamic> r) =>
        nextOccurrence((r['occurrences'] as List?) ?? const [], now);
    reminders.sort((a, b) {
      final x = nextOf(a), y = nextOf(b);
      if (x == null && y == null) return 0;
      if (x == null) return 1;
      if (y == null) return -1;
      return x.compareTo(y);
    });
    return Scaffold(
      backgroundColor: Colors.transparent,
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () => _create(context),
        icon: const Icon(Icons.add),
        label: const Text('Nuevo'),
      ),
      body: RefreshIndicator(
        onRefresh: () => state.refresh(force: true),
        child: ListView(
          padding: const EdgeInsets.fromLTRB(12, 0, 12, 90),
          children: [
            _AlarmBanner(state: state),
            if (state.update != null)
              Card(
                child: ListTile(
                  leading: const Icon(Icons.system_update),
                  title: Text('Hay una versión nueva de Nova: ${state.update!.version}'),
                  subtitle: const Text('Ábrela en «Más → Versión de la app» para descargarla.'),
                ),
              ),
            if (state.notice != null)
              Card(
                child: ListTile(
                  leading: const Icon(Icons.info_outline, color: kRed),
                  title: Text(state.notice!),
                  trailing: IconButton(
                    icon: const Icon(Icons.close),
                    onPressed: state.clearNotice,
                  ),
                ),
              ),
            const SectionTitle('Temporizadores'),
            if (timers.isEmpty) const EmptyNote('No hay temporizadores.'),
            for (final t in timers)
              Card(
                child: ListTile(
                  leading: Text(
                    fromTs(t['when']).isAfter(now)
                        ? remainingText(fromTs(t['when']).difference(now))
                        : '¡Listo!',
                    style: const TextStyle(
                      fontSize: 22,
                      color: kPeach,
                      fontFeatures: [FontFeature.tabularFigures()],
                    ),
                  ),
                  title: Text('${t['text']}'),
                  trailing: IconButton(
                    icon: const Icon(Icons.close, color: kRed),
                    onPressed: () => guarded(
                      context,
                      () => state.act(
                        (c) => c.delete(
                          'timers/${Uri.encodeComponent('${t['id']}')}',
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            const SectionTitle('Recordatorios'),
            if (reminders.isEmpty) const EmptyNote('No hay recordatorios.'),
            for (final r in reminders)
              Card(
                child: ListTile(
                  title: Text('${r['text']}'),
                  subtitle: Text(
                    [
                      nextOf(r) != null
                          ? whenText(nextOf(r)!, now)
                          : 'sin próximas veces',
                      repeatText(
                        '${r['repeat']}',
                        (r['days'] as List?) ?? const [],
                      ),
                      if (r['pending'] == true) 'en cola hasta que Nova encienda',
                    ].where((e) => e.isNotEmpty).join(' · '),
                  ),
                  trailing: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      if (r['pending'] != true)
                        IconButton(
                        tooltip: 'Posponer 10 min',
                        icon: const Icon(Icons.snooze),
                        onPressed: () => guarded(
                          context,
                          () => state.act(
                            (c) => c.post(
                              'reminders/${Uri.encodeComponent('${r['id']}')}/snooze',
                              {'minutes': 10},
                            ),
                          ),
                        ),
                      ),
                      IconButton(
                        tooltip: 'Quitar',
                        icon: const Icon(Icons.close, color: kRed),
                        onPressed: () => guarded(context, () => _remove(r)),
                      ),
                    ],
                  ),
                ),
              ),
            if (!state.online)
              EmptyNote(
                state.canQueue
                    ? 'Sin conexión con Nova: ves la última copia. Puedes crear y quitar recordatorios; suenan aquí al momento y Nova los aplica cuando esté encendido y con internet. Los temporizadores y posponer necesitan tu Wi-Fi.'
                    : 'Sin conexión: ves la última copia. Para crear o cambiar cosas necesitas estar en tu Wi-Fi con Nova encendido.',
              ),
          ],
        ),
      ),
    );
  }
}

/// Dice si este celular está listo para sonar por su cuenta (permisos) y cuántas alarmas tiene programadas.
class _AlarmBanner extends StatelessWidget {
  const _AlarmBanner({required this.state});
  final AppState state;

  @override
  Widget build(BuildContext context) {
    final a = state.alarms;
    final String text;
    final Color color;
    VoidCallback? fix;
    String? fixLabel;
    if (!a.notificationsAllowed) {
      text = 'Las notificaciones de Nova están bloqueadas: no sonará nada. Actívalas en los ajustes del celular.';
      color = kRed;
      fix = () => a.openNotificationSettings();
      fixLabel = 'Abrir ajustes';
    } else if (a.error != null) {
      text = 'No pude programar las alarmas: ${a.error}';
      color = kRed;
    } else if (!a.exactAllowed) {
      text = 'Android no deja programar alarmas exactas: pueden retrasarse unos minutos. Permite «Alarmas y recordatorios» para esta app.';
      color = kPeach;
      fix = () => a.requestExactAlarms();
      fixLabel = 'Permitir';
    } else if (a.scheduled == 0) {
      text = 'Sin alarmas programadas en este celular (no hay recordatorios ni temporizadores próximos).';
      color = kDim;
    } else {
      final next = a.nextAlarm;
      text =
          '🔔 ${a.scheduled} alarma${a.scheduled == 1 ? '' : 's'} en este celular${next == null ? '' : ' · la próxima: ${whenText(next)}'}. Suenan aunque el PC esté apagado.';
      color = kGreen;
    }
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Row(
          children: [
            Expanded(
              child: Text(text, style: TextStyle(color: color, fontSize: 13)),
            ),
            if (fix != null)
              TextButton(onPressed: fix, child: Text(fixLabel ?? '')),
          ],
        ),
      ),
    );
  }
}

class _NewReminder {
  _NewReminder(this.text, this.repeat, this.at, this.time);
  final String text;
  final String repeat; // 'once' | 'daily' | 'weekdays'
  final DateTime at;
  final String time; // «HH:MM»
}

class _ReminderDialog extends StatefulWidget {
  const _ReminderDialog();
  @override
  State<_ReminderDialog> createState() => _ReminderDialogState();
}

class _ReminderDialogState extends State<_ReminderDialog> {
  final _text = TextEditingController();
  String _repeat = 'once';
  DateTime _date = DateTime.now();
  TimeOfDay _time = TimeOfDay.fromDateTime(
    DateTime.now().add(const Duration(hours: 1)),
  );
  String? _error;

  @override
  void dispose() {
    _text.dispose();
    super.dispose();
  }

  Future<void> _pickDate() async {
    final now = DateTime.now();
    final d = await showDatePicker(
      context: context,
      initialDate: _date,
      firstDate: DateTime(now.year, now.month, now.day),
      lastDate: now.add(const Duration(days: 30)),
    );
    if (d != null) setState(() => _date = d);
  }

  Future<void> _pickTime() async {
    final t = await showTimePicker(context: context, initialTime: _time);
    if (t != null) setState(() => _time = t);
  }

  void _save() {
    final text = _text.text.trim();
    if (text.isEmpty) {
      setState(() => _error = 'Escribe qué recordar.');
      return;
    }
    final at = DateTime(
      _date.year,
      _date.month,
      _date.day,
      _time.hour,
      _time.minute,
    );
    if (_repeat == 'once' &&
        !at.isAfter(DateTime.now().add(const Duration(seconds: 30)))) {
      setState(() => _error = 'Esa hora ya pasó.');
      return;
    }
    Navigator.pop(
      context,
      _NewReminder(text, _repeat, at, '${two(_time.hour)}:${two(_time.minute)}'),
    );
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('Recordatorio'),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            TextField(
              controller: _text,
              autofocus: true,
              textCapitalization: TextCapitalization.sentences,
              decoration: const InputDecoration(labelText: 'Qué recordar'),
            ),
            const SizedBox(height: 12),
            DropdownButton<String>(
              value: _repeat,
              isExpanded: true,
              items: const [
                DropdownMenuItem(value: 'once', child: Text('Una vez')),
                DropdownMenuItem(value: 'daily', child: Text('Todos los días')),
                DropdownMenuItem(
                  value: 'weekdays',
                  child: Text('De lunes a viernes'),
                ),
              ],
              onChanged: (v) => setState(() => _repeat = v ?? 'once'),
            ),
            const SizedBox(height: 8),
            Row(
              children: [
                if (_repeat == 'once')
                  Expanded(
                    child: OutlinedButton.icon(
                      onPressed: _pickDate,
                      icon: const Icon(Icons.event),
                      label: Text('${two(_date.day)}/${two(_date.month)}'),
                    ),
                  ),
                if (_repeat == 'once') const SizedBox(width: 8),
                Expanded(
                  child: OutlinedButton.icon(
                    onPressed: _pickTime,
                    icon: const Icon(Icons.schedule),
                    label: Text('${two(_time.hour)}:${two(_time.minute)}'),
                  ),
                ),
              ],
            ),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(_error!, style: const TextStyle(color: kRed)),
              ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('Cancelar'),
        ),
        FilledButton(onPressed: _save, child: const Text('Guardar')),
      ],
    );
  }
}
