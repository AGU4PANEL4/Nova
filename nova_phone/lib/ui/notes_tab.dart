import 'package:flutter/material.dart';

import '../app_state.dart';
import 'common.dart';

class NotesTab extends StatelessWidget {
  const NotesTab({super.key, required this.state});
  final AppState state;

  Future<void> _add(BuildContext context) async {
    final v = await askFields(context, 'Nueva nota', [
      Field('Nota'),
      Field('Lista (opcional)', hint: 'compras'),
    ], ok: 'Añadir');
    if (v == null || v[0].isEmpty || !context.mounted) return;
    await guarded(
      context,
      () => state.act(
        (c) =>
            c.post('notes', {'text': v[0], if (v[1].isNotEmpty) 'lista': v[1]}),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final notes = state.notes;
    return Scaffold(
      backgroundColor: Colors.transparent,
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () => _add(context),
        icon: const Icon(Icons.add),
        label: const Text('Nota'),
      ),
      body: RefreshIndicator(
        onRefresh: () => state.refresh(force: true),
        child: ListView(
          padding: const EdgeInsets.fromLTRB(12, 8, 12, 90),
          children: [
            if (notes.isEmpty) const EmptyNote('No hay notas.'),
            for (final n in notes)
              Card(
                child: CheckboxListTile(
                  value: n['done'] == true,
                  onChanged: (_) => guarded(
                    context,
                    () => state.act(
                      (c) => c.post(
                        'notes/${Uri.encodeComponent('${n['id']}')}/toggle',
                      ),
                    ),
                  ),
                  title: Text(
                    '${n['text']}',
                    style: n['done'] == true
                        ? const TextStyle(
                            decoration: TextDecoration.lineThrough,
                            color: kDim,
                          )
                        : null,
                  ),
                  subtitle: Text(
                    '${n['label']}',
                    style: const TextStyle(color: kDim),
                  ),
                  secondary: IconButton(
                    icon: const Icon(Icons.close, color: kRed),
                    onPressed: () => guarded(
                      context,
                      () => state.act(
                        (c) => c.delete(
                          'notes/${Uri.encodeComponent('${n['id']}')}',
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            if (!state.online)
              const EmptyNote('Sin conexión: ves la última copia.'),
          ],
        ),
      ),
    );
  }
}
