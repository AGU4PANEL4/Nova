#!/usr/bin/env python3
"""Conecta las novedades (actualizar desde la app y avisos de archivos) con tu código. Se puede repetir.
Si no encuentra algún punto, no cambia NADA y dice cuál. Uso, dentro de nova_phone:  python3 tools/aplicar_cambios.py"""
import re
import subprocess
import sys
from pathlib import Path

done = {}


def edit(path, marker, pattern, new):
    """Sustituye la primera coincidencia de `pattern` por new(match), salvo que `marker` ya esté."""
    text = done.get(path) or Path(path).read_text(encoding="utf-8")
    if marker not in text:
        m = re.search(pattern, text, re.S)
        if not m:
            sys.exit(f"✘ No encuentro dónde poner «{marker}» en {path}. No cambié nada: mándame ese archivo.")
        text = text[:m.start()] + new(m) + text[m.end():]
    done[path] = text


def imports(path, line):
    edit(path, line, r"^(?=import )|\nimport ", lambda m: f"{m.group(0)}{line}\n" if not m.group(0) else f"\n{line}{m.group(0)}")


bg, st, ui, prep = "lib/background.dart", "lib/app_state.dart", "lib/ui/more_tab.dart", "tools/prepare_android.py"

imports(bg, "import 'core/file_notices.dart';")
edit(bg, "checkNewFiles(client)", r"\n(\s*)reached = true;", lambda m: f"{m.group(0)}\n{m.group(1)}await checkNewFiles(client);")

imports(st, "import 'core/file_notices.dart';")
edit(st, "checkNewFiles(client)", r"\n(\s*)online = true;", lambda m: f"{m.group(0)}\n{m.group(1)}unawaited(checkNewFiles(client));")

imports(ui, "import '../core/apk_installer.dart';")
BUTTON = """class _InstallButton extends StatefulWidget {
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

"""
edit(ui, "class _InstallButton ", r"(?=///[^\n]*\nclass _VersionCard)|(?=class _VersionCard)", lambda m: BUTTON)
edit(ui, "_InstallButton(info: u", r"FilledButton\.icon\(\s*onPressed: \(\) => _download\(context, u\),.*?(?=\n\s*\),\s*\n\s*\),\s*\n\s*const Padding)",
     lambda m: "_InstallButton(info: u, browser: () => _download(context, u)),")
edit(ui, "La primera vez Android puede pedirte permiso para que Nova", r"'Al terminar la descarga,[^\n]*?',",
     lambda m: "'Cuando termine la descarga, pulsa «Instalar». La primera vez Android puede pedirte permiso para que Nova instale apps. Tus datos y la vinculación se conservan.',")

edit(prep, "REQUEST_INSTALL_PACKAGES", r"PERMISSIONS = \[\n",
     lambda m: m.group(0) + "    '<uses-permission android:name=\"android.permission.REQUEST_INSTALL_PACKAGES\"/>',\n")

files = "lib/ui/files_tab.dart"
imports(files, "import 'cloud_files.dart';")
edit(files, "CloudFiles(state: widget.state)", r"\n(\s*)const SectionTitle\('Del PC al celular'\),", lambda m: f"\n{m.group(1)}CloudFiles(state: widget.state),{m.group(0)}")

for path, text in done.items():
    Path(path).write_text(text, encoding="utf-8")
print("✔ Código conectado.")
subprocess.run([sys.executable, prep], check=True)
