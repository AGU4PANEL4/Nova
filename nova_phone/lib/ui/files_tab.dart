import 'cloud_files.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../app_state.dart';
import '../core/format.dart';
import 'common.dart';

class _Upload {
  _Upload(this.name, this.total);
  final String name;
  final int total;
  int sent = 0;
  bool done = false;
  String? error;
}

class FilesTab extends StatefulWidget {
  const FilesTab({super.key, required this.state});
  final AppState state;
  @override
  State<FilesTab> createState() => _FilesTabState();
}

class _FilesTabState extends State<FilesTab> {
  final List<_Upload> _uploads = [];
  List<Map<String, dynamic>> _files = [];
  bool _loaded = false;
  String? _downloading;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    if (!widget.state.paired) return;
    await guarded(context, () async {
      final d = await widget.state.client.get('files');
      final list = d['files'];
      if (mounted)
        setState(
          () => _files = list is List
              ? list.whereType<Map<String, dynamic>>().toList()
              : [],
        );
    });
    if (mounted) setState(() => _loaded = true);
  }

  Future<void> _pickAndUpload() async {
    // file_picker 13: pickFiles() devuelve la lista elegida (vacía si cancelas). En Android los archivos son «content://», sin ruta: se leen con
    // readAsByteStream() del propio PlatformFile.
    final List<PlatformFile> files = await FilePicker.pickFiles();
    for (final f in files) {
      final int? size = await f.length();
      final up = _Upload(f.name, size ?? 0);
      if (mounted) setState(() => _uploads.insert(0, up));
      if (size == null) {
        up.error = 'No pude leer el archivo.';
        if (mounted) setState(() {});
        continue;
      }
      try {
        await widget.state.client.upload(
          f.name,
          f.readAsByteStream(),
          size,
          onProgress: (s) {
            up.sent = s;
            if (mounted) setState(() {});
          },
        );
        up.done = true;
      } catch (e) {
        up.error = '$e';
      }
      if (mounted) setState(() {});
    }
  }

  Future<void> _download(String name) async {
    setState(() => _downloading = name);
    await guarded(context, () async {
      final bytes = await widget.state.client.download(name);
      await FilePicker.saveFile(
        dialogTitle: 'Guardar archivo',
        fileName: name,
        bytes: bytes,
      );
      if (mounted) toast(context, 'Guardado: $name');
    });
    if (mounted) setState(() => _downloading = null);
  }

  Future<void> _remove(String name) async {
    await guarded(context, () async {
      await widget.state.client.delete('files/${Uri.encodeComponent(name)}');
      await _load();
    });
  }

  @override
  Widget build(BuildContext context) {
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.all(12),
        children: [
          const SectionTitle('Enviar al PC'),
          FilledButton.icon(
            onPressed: widget.state.online ? _pickAndUpload : null,
            icon: const Icon(Icons.upload_file),
            label: const Text('Elegir archivos'),
          ),
          const Padding(
            padding: EdgeInsets.fromLTRB(4, 6, 4, 0),
            child: Text(
              'Llegan a Descargas/Nova-del-celular, sin pisar nunca otros archivos.',
              style: TextStyle(color: kDim, fontSize: 12),
            ),
          ),
          for (final u in _uploads)
            Card(
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(u.name),
                    const SizedBox(height: 6),
                    if (u.error != null)
                      Text(u.error!, style: const TextStyle(color: kRed))
                    else
                      LinearProgressIndicator(
                        value: u.total == 0
                            ? null
                            : (u.done ? 1 : u.sent / u.total),
                      ),
                    Text(
                      u.done
                          ? 'Enviado (${sizeText(u.total)})'
                          : '${sizeText(u.sent)} de ${sizeText(u.total)}',
                      style: const TextStyle(color: kDim, fontSize: 12),
                    ),
                  ],
                ),
              ),
            ),
          CloudFiles(state: widget.state),
          const SectionTitle('Del PC al celular'),
          if (_loaded && _files.isEmpty)
            const EmptyNote(
              'No hay archivos. Pon uno en la carpeta «Nova-para-el-celular» del PC, o usa ./run.sh --send-to-phone ARCHIVO.',
            ),
          for (final f in _files)
            Card(
              child: ListTile(
                title: Text('${f['name']}'),
                subtitle: Text(
                  sizeText((f['size'] as num).toInt()),
                  style: const TextStyle(color: kDim),
                ),
                trailing: _downloading == f['name']
                    ? const SizedBox(
                        width: 22,
                        height: 22,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          IconButton(
                            tooltip: 'Bajar',
                            icon: const Icon(Icons.download),
                            onPressed: () => _download('${f['name']}'),
                          ),
                          IconButton(
                            tooltip: 'Quitar del PC',
                            icon: const Icon(Icons.close, color: kRed),
                            onPressed: () => _remove('${f['name']}'),
                          ),
                        ],
                      ),
              ),
            ),
          const SizedBox(height: 40),
        ],
      ),
    );
  }
}
