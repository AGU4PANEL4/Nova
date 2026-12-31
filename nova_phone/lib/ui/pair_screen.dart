import 'package:flutter/material.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../app_state.dart';
import '../core/pair_link.dart';
import 'common.dart';

class PairScreen extends StatefulWidget {
  const PairScreen({super.key, required this.state});
  final AppState state;
  @override
  State<PairScreen> createState() => _PairScreenState();
}

class _PairScreenState extends State<PairScreen> {
  final TextEditingController _link = TextEditingController(text: '');
  final TextEditingController _name = TextEditingController(text: 'Mi celular');
  bool _busy = false;

  Future<void> _pair(String raw) async {
    if (_busy) return;
    final link = parsePairLink(raw);
    if (link == null) {
      toast(
        context,
        'Ese no es un QR de Nova. En el PC: Ajustes → Celular → Vincular un celular.',
        bad: true,
      );
      return;
    }
    setState(() => _busy = true);
    final name = _name.text.trim().isEmpty ? 'Mi celular' : _name.text.trim();
    await guarded(context, () => widget.state.pair(link, name));
    if (mounted) setState(() => _busy = false);
  }

  @override
  void dispose() {
    _link.dispose();
    _name.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Vincular con Nova')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Center(child: Image.asset('assets/logo.png', width: 96, height: 96)),
          const SizedBox(height: 12),
          const Text(
            '1. Pon el celular en la misma Wi-Fi que tu PC.\n2. En Nova: Ajustes → Celular → «Vincular un celular».\n3. Escanea el QR.',
            style: TextStyle(color: kDim),
          ),
          const SizedBox(height: 14),
          ClipRRect(
            borderRadius: BorderRadius.circular(16),
            child: SizedBox(
              height: 300,
              child: _busy
                  ? const Center(child: CircularProgressIndicator())
                  : MobileScanner(
                      onDetect: (capture) {
                        for (final b in capture.barcodes) {
                          final v = b.rawValue;
                          if (v != null && parsePairLink(v) != null) {
                            _pair(v);
                            break;
                          }
                        }
                      },
                    ),
            ),
          ),
          const SizedBox(height: 14),
          TextField(
            controller: _name,
            decoration: const InputDecoration(
              labelText: 'Nombre de este celular',
            ),
          ),
          const SizedBox(height: 18),
          const SectionTitle('¿No puedes escanear? Pega el enlace'),
          TextField(
            controller: _link,
            minLines: 1,
            maxLines: 3,
            decoration: const InputDecoration(
              labelText: 'Enlace de vinculación',
              hintText: 'https://192.168…:8731/#pair=…',
            ),
          ),
          const SizedBox(height: 10),
          FilledButton(
            onPressed: _busy ? null : () => _pair(_link.text),
            child: const Text('Vincular'),
          ),
          const SizedBox(height: 16),
          const Text(
            'La conexión usa HTTPS y solo acepta el certificado de tu Nova (su huella va en el QR). El código del QR vale una sola vez.',
            style: TextStyle(color: kDim, fontSize: 12),
          ),
        ],
      ),
    );
  }
}
