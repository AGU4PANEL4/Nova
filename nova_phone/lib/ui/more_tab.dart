import '../core/apk_installer.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:url_launcher/url_launcher.dart';

import '../app_state.dart';
import '../core/format.dart';
import '../core/store.dart';
import '../core/updater.dart';
import 'common.dart';

class MoreTab extends StatefulWidget {
  const MoreTab({super.key, required this.state});
  final AppState state;
  @override
  State<MoreTab> createState() => _MoreTabState();
}

class _MoreTabState extends State<MoreTab> {
  final TextEditingController _query = TextEditingController();
  String _answer = '';
  bool _searching = false;
  String _pcClipboard = '';
  BgSyncInfo? _bg;

  @override
  void initState() {
    super.initState();
    _loadBg();
  }

  Future<void> _loadBg() async {
    final info = await Store().loadBgSync();
    if (mounted) setState(() => _bg = info);
  }

  @override
  void dispose() {
    _query.dispose();
    super.dispose();
  }

  Future<void> _search() async {
    final q = _query.text.trim();
    if (q.length < 3) return;
    setState(() {
      _searching = true;
      _answer = 'Buscando…';
    });
    final ok = await guarded(context, () async {
      final r = await widget.state.client.post('search', {'query': q});
      if (mounted) setState(() => _answer = '${r['answer']}');
    });
    if (!ok && mounted) setState(() => _answer = '');
    if (mounted) setState(() => _searching = false);
  }

  Future<void> _sendClipboard() async {
    await guarded(context, () async {
      final data = await Clipboard.getData(Clipboard.kTextPlain);
      final text = data?.text ?? '';
      if (text.trim().isEmpty)
        throw ArgumentError('El portapapeles de este celular está vacío.');
      final r = await widget.state.client.post('clipboard', {'text': text});
      if (mounted)
        toast(
          context,
          'Enviado (${r['chars']} caracteres): ya puedes pegarlo en el PC',
        );
    });
  }

  Future<void> _fetchClipboard() async {
    await guarded(context, () async {
      final r = await widget.state.client.get('clipboard');
      final text = '${r['text'] ?? ''}';
      await Clipboard.setData(ClipboardData(text: text));
      if (mounted) {
        setState(() => _pcClipboard = text);
        toast(context, 'Copiado en este celular');
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final online = widget.state.online;
    return ListView(
      padding: const EdgeInsets.all(12),
      children: [
        const SectionTitle('Buscar en internet'),
        Row(
          children: [
            Expanded(
              child: TextField(
                controller: _query,
                textInputAction: TextInputAction.search,
                onSubmitted: (_) => _search(),
                decoration: const InputDecoration(
                  hintText: '¿Qué quieres saber?',
                ),
              ),
            ),
            const SizedBox(width: 8),
            FilledButton(
              onPressed: online && !_searching ? _search : null,
              child: const Text('Buscar'),
            ),
          ],
        ),
        if (_answer.isNotEmpty)
          Card(
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: SelectableText(_answer),
            ),
          ),
        const SectionTitle('Portapapeles'),
        Row(
          children: [
            Expanded(
              child: FilledButton.tonalIcon(
                onPressed: online ? _sendClipboard : null,
                icon: const Icon(Icons.upload),
                label: const Text('Enviar al PC'),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: FilledButton.tonalIcon(
                onPressed: online ? _fetchClipboard : null,
                icon: const Icon(Icons.download),
                label: const Text('Traer del PC'),
              ),
            ),
          ],
        ),
        if (_pcClipboard.isNotEmpty)
          Card(
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: SelectableText(_pcClipboard),
            ),
          ),
        const SectionTitle('Nube'),
        Card(
          child: ListTile(
            leading: Icon(
              widget.state.cloud == null ? Icons.cloud_off : Icons.cloud_done,
            ),
            title: Text(
              widget.state.cloud == null
                  ? 'No configurada'
                  : (widget.state.cloudAt == null
                        ? 'Activa'
                        : 'Activa · el PC subió la agenda ${whenText(widget.state.cloudAt!)}'),
            ),
            subtitle: Text(
              widget.state.cloud == null
                  ? 'Con la nube verías tu agenda desde cualquier red y con el PC apagado, y podrías crear recordatorios desde aquí. Actívala en Nova (PC): Ajustes → Avisos al celular → Nube. La app la recibe sola cuando estés en tu Wi-Fi.'
                  : 'Un buzón cifrado en tu propia cuenta: solo tu PC y tus celulares pueden leerlo.',
            ),
            trailing: widget.state.cloud == null
                ? null
                : IconButton(
                    icon: const Icon(Icons.refresh),
                    tooltip: 'Pedir la nube de nuevo a Nova (en tu Wi-Fi)',
                    onPressed: () async {
                      toast(context, 'Pidiéndole la configuración a Nova…');
                      await widget.state.renewCloud();
                    },
                  ),
          ),
        ),
        const SectionTitle('Sincronización en segundo plano'),
        Card(
          child: ListTile(
            leading: Icon(
              _bg == null
                  ? Icons.sync_disabled
                  : (_bg!.reached || _bg!.viaCloud ? Icons.sync : Icons.sync_problem),
            ),
            title: Text(
              _bg == null
                  ? 'Aún no se ha ejecutado'
                  : 'Última: ${whenText(_bg!.at)}',
            ),
            subtitle: Text(
              _bg == null
                  ? 'Android la ejecuta sola cada ~15 min con la app cerrada (necesita tu Wi-Fi y Nova encendido).'
                  : (_bg!.reached
                        ? 'Habló con Nova y reprogramó las alarmas.'
                        : (_bg!.viaCloud
                              ? 'No encontró a Nova; usó la copia de la nube y reprogramó las alarmas.'
                              : 'No encontró a Nova ni la nube; se quedó con la última copia.')),
            ),
            trailing: IconButton(
              icon: const Icon(Icons.refresh),
              tooltip: 'Actualizar',
              onPressed: _loadBg,
            ),
          ),
        ),
        const SectionTitle('Versión de la app'),
        _VersionCard(state: widget.state),
        if (!online)
          const EmptyNote(
            'Estas funciones necesitan estar en tu Wi-Fi con Nova encendido.',
          ),
      ],
    );
  }
}

class _InstallButton extends StatefulWidget {
  const _InstallButton({required this.info, required this.browser});
  final UpdateInfo info;
  final VoidCallback browser; // plan B: la descarga por el navegador, como antes
  @override
  State<_InstallButton> createState() => _InstallButtonState();
}

class _InstallButtonState extends State<_InstallButton> {
  bool _busy = false;
  double? _progress;
  String? _error;

  Future<void> _install() async {
    setState(() {
      _busy = true;
      _error = null;
      _progress = null;
    });
    final error = await downloadAndInstall(widget.info, (p) {
      if (mounted) setState(() => _progress = p);
    });
    if (mounted) {
      setState(() {
        _busy = false;
        _error = error;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (_busy)
          SizedBox(width: 220, child: LinearProgressIndicator(value: _progress))
        else
          FilledButton.icon(
            onPressed: _install,
            icon: const Icon(Icons.system_update),
            label: Text('Actualizar a ${widget.info.version}'),
          ),
        if (_error != null) ...[
          Text(_error!),
          TextButton(onPressed: widget.browser, child: const Text('Descargar con el navegador')),
        ],
      ],
    );
  }
}

/// «Nova 1.2.0»: si hay una versión nueva en GitHub, la ofrece (Android descarga el APK y el usuario pulsa «Instalar»).
class _VersionCard extends StatelessWidget {
  const _VersionCard({required this.state});
  final AppState state;

  Future<void> _download(BuildContext context, UpdateInfo u) async {
    final ok = await launchUrl(
      Uri.parse(u.apkUrl),
      mode: LaunchMode.externalApplication,
    );
    if (!ok && context.mounted) {
      toast(context, 'No pude abrir la descarga. Entra en ${u.pageUrl}', bad: true);
    }
  }

  @override
  Widget build(BuildContext context) {
    final check = state.updateCheck;
    final u = state.update;
    final String subtitle;
    if (state.checkingUpdate) {
      subtitle = 'Buscando actualizaciones…';
    } else if (check == null || check.status == UpdateStatus.off) {
      subtitle = 'Compilación de desarrollo: no busca actualizaciones.';
    } else if (u != null) {
      subtitle = 'Hay una versión nueva: ${u.version}';
    } else if (check.status == UpdateStatus.error) {
      subtitle = check.message;
    } else {
      subtitle = check.message.isEmpty ? 'Tienes la última versión.' : check.message;
    }
    return Card(
      child: Column(
        children: [
          ListTile(
            leading: Icon(u != null ? Icons.system_update : Icons.verified_outlined),
            title: Text('Nova $kAppVersion'),
            subtitle: Text(subtitle),
            trailing: IconButton(
              icon: const Icon(Icons.refresh),
              tooltip: 'Buscar actualización',
              onPressed: state.checkingUpdate
                  ? null
                  : () => state.checkUpdate(manual: true),
            ),
          ),
          if (u != null) ...[
            if (u.notes.isNotEmpty)
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
                child: Align(
                  alignment: Alignment.centerLeft,
                  child: Text(
                    u.notes.split('\n').take(8).join('\n'),
                    style: const TextStyle(fontSize: 13),
                  ),
                ),
              ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 4),
              child: Align(
                alignment: Alignment.centerLeft,
                child: _InstallButton(info: u, browser: () => _download(context, u)),
              ),
            ),
            const Padding(
              padding: EdgeInsets.fromLTRB(16, 4, 16, 14),
              child: Text(
                'Cuando termine la descarga, pulsa «Instalar». La primera vez Android puede pedirte permiso para que Nova instale apps. Tus datos y la vinculación se conservan.',
                style: TextStyle(fontSize: 12),
              ),
            ),
          ],
        ],
      ),
    );
  }
}
