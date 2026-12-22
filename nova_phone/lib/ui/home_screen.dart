import 'dart:async';

import 'package:flutter/material.dart';

import '../app_state.dart';
import '../core/format.dart';
import 'common.dart';
import 'files_tab.dart';
import 'more_tab.dart';
import 'notes_tab.dart';
import 'today_tab.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key, required this.state});
  final AppState state;
  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> with WidgetsBindingObserver {
  int _tab = 0;
  Timer? _tick;
  Timer? _sync;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _tick = Timer.periodic(const Duration(seconds: 1), (_) {
      if (mounted && _tab == 0) setState(() {}); // las cuentas atrás avanzan
    });
    _sync = Timer.periodic(
      const Duration(seconds: 45),
      (_) => widget.state.refresh(),
    );
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState s) {
    if (s == AppLifecycleState.resumed) widget.state.refresh();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _tick?.cancel();
    _sync?.cancel();
    super.dispose();
  }

  String _status(AppState s) {
    if (s.online) return 'En línea';
    if (s.fromCloud) {
      final pc = s.cloudAt;
      return pc == null
          ? 'Por la nube'
          : 'Por la nube · el PC la actualizó ${whenText(pc)}';
    }
    final at = s.syncedAt;
    return at == null
        ? 'Sin conexión'
        : 'Sin conexión · copia de ${whenText(at)}';
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.state;
    return ListenableBuilder(
      listenable: s,
      builder: (context, _) => Scaffold(
        appBar: AppBar(
          title: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(s.serverName),
              Text(
                _status(s),
                style: TextStyle(
                  fontSize: 12,
                  color: s.online ? kGreen : kPeach,
                ),
              ),
            ],
          ),
          actions: [
            if (s.busy)
              const Padding(
                padding: EdgeInsets.all(14),
                child: SizedBox(
                  width: 20,
                  height: 20,
                  child: CircularProgressIndicator(strokeWidth: 2),
                ),
              ),
            IconButton(
              tooltip: 'Actualizar',
              icon: const Icon(Icons.refresh),
              onPressed: () => s.refresh(force: true),
            ),
            PopupMenuButton<String>(
              onSelected: (v) async {
                if (v == 'test') {
                  await guarded(context, () async {
                    await s.alarms.testIn(const Duration(seconds: 10));
                    if (context.mounted)
                      toast(
                        context,
                        'Sonará en 10 segundos. Puedes bloquear la pantalla para comprobar que suena igual.',
                      );
                  });
                }
                if (v == 'unpair') {
                  final ok = await showDialog<bool>(
                    context: context,
                    builder: (ctx) => AlertDialog(
                      title: const Text('¿Desvincular este celular?'),
                      content: const Text(
                        'Dejará de ver y manejar tu Nova hasta que lo vincules otra vez con un QR nuevo.',
                      ),
                      actions: [
                        TextButton(
                          onPressed: () => Navigator.pop(ctx, false),
                          child: const Text('Cancelar'),
                        ),
                        FilledButton(
                          onPressed: () => Navigator.pop(ctx, true),
                          child: const Text('Desvincular'),
                        ),
                      ],
                    ),
                  );
                  if (ok == true) await s.unpair();
                }
              },
              itemBuilder: (_) => const [
                PopupMenuItem(
                  value: 'test',
                  child: Text('Probar alarma (10 s)'),
                ),
                PopupMenuItem(
                  value: 'unpair',
                  child: Text('Desvincular este celular'),
                ),
              ],
            ),
          ],
        ),
        body: Column(
          children: [
            if (!s.online && s.error != null)
              Container(
                width: double.infinity,
                color: const Color(0xFF3A2A1E),
                padding: const EdgeInsets.all(10),
                child: Text(
                  s.error!,
                  style: const TextStyle(color: kPeach, fontSize: 13),
                ),
              ),
            Expanded(
              child: IndexedStack(
                index: _tab,
                children: [
                  TodayTab(state: s),
                  NotesTab(state: s),
                  FilesTab(state: s),
                  MoreTab(state: s),
                ],
              ),
            ),
          ],
        ),
        bottomNavigationBar: NavigationBar(
          selectedIndex: _tab,
          onDestinationSelected: (i) => setState(() => _tab = i),
          destinations: const [
            NavigationDestination(
              icon: Icon(Icons.today_outlined),
              selectedIcon: Icon(Icons.today),
              label: 'Hoy',
            ),
            NavigationDestination(
              icon: Icon(Icons.sticky_note_2_outlined),
              selectedIcon: Icon(Icons.sticky_note_2),
              label: 'Notas',
            ),
            NavigationDestination(
              icon: Icon(Icons.folder_outlined),
              selectedIcon: Icon(Icons.folder),
              label: 'Archivos',
            ),
            NavigationDestination(
              icon: Icon(Icons.more_horiz),
              selectedIcon: Icon(Icons.more_horiz),
              label: 'Más',
            ),
          ],
        ),
      ),
    );
  }
}
