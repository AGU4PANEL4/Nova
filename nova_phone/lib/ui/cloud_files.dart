import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../app_state.dart';
import '../core/cloud_files.dart';
import '../core/format.dart';
import 'common.dart';

/// Sección «En la nube» de la pestaña Archivos. No aparece si la nube no está configurada.
class CloudFiles extends StatefulWidget {
  const CloudFiles({super.key, required this.state});
  final AppState state;
  @override
  State<CloudFiles> createState() => _CloudFilesState();
}

class _CloudFilesState extends State<CloudFiles> {
  List<CloudFile> _files = [];
  String? _busy;
  String? _error;
  double _progress = 0;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final c = widget.state.cloud;
    if (c == null) return;
    try {
      final files = await listCloudFiles(c);
      if (mounted) {
        setState(() {
          _files = files;
          _error = null;
        });
      }
    } on Object {
      if (mounted) setState(() => _error = 'No pude leer la nube. ¿Actualizaste el buzón?');
    }
  }

  Future<void> _save(CloudFile f) async {
    setState(() {
      _busy = f.id;
      _progress = 0;
    });
    await guarded(context, () async {
      final bytes = await downloadCloudFile(widget.state.cloud!, f, (p) {
        if (mounted) setState(() => _progress = p);
      });
      await FilePicker.saveFile(dialogTitle: 'Guardar archivo', fileName: f.name, bytes: bytes);
    });
    if (mounted) setState(() => _busy = null);
  }

  @override
  Widget build(BuildContext context) {
    if (widget.state.cloud == null) return const SizedBox.shrink();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const SectionTitle('En la nube (con el PC apagado)'),
        TextButton.icon(onPressed: _load, icon: const Icon(Icons.refresh), label: const Text('Actualizar')),
        if (_error != null) EmptyNote(_error!) else if (_files.isEmpty) const EmptyNote('No hay archivos en la nube.'),
        for (final f in _files)
          Card(
            child: ListTile(
              title: Text(f.name),
              subtitle: _busy == f.id ? LinearProgressIndicator(value: _progress) : Text(sizeText(f.size), style: const TextStyle(color: kDim)),
              onTap: _busy == null ? () => _save(f) : null,
              trailing: IconButton(
                tooltip: 'Quitar de la nube',
                icon: const Icon(Icons.close, color: kRed),
                onPressed: () async {
                  await guarded(context, () => deleteCloudFile(widget.state.cloud!, f.id));
                  await _load();
                },
              ),
            ),
          ),
      ],
    );
  }
}
