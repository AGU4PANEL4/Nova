import 'package:flutter/material.dart';

import '../core/nova_client.dart';

const Color kBg = Color(0xFF11111B);
const Color kCard = Color(0xFF1E1E2E);
const Color kAccent = Color(0xFFCBA6F7);
const Color kPeach = Color(0xFFFAB387);
const Color kGreen = Color(0xFFA6E3A1);
const Color kRed = Color(0xFFF38BA8);
const Color kDim = Color(0xFF9399B2);

ThemeData novaTheme() {
  final scheme = ColorScheme.fromSeed(
    seedColor: kAccent,
    brightness: Brightness.dark,
  );
  return ThemeData(
    useMaterial3: true,
    colorScheme: scheme,
    scaffoldBackgroundColor: kBg,
    appBarTheme: const AppBarTheme(
      backgroundColor: kBg,
      surfaceTintColor: Colors.transparent,
    ),
    cardTheme: CardThemeData(
      color: kCard,
      elevation: 0,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
    ),
    navigationBarTheme: const NavigationBarThemeData(
      backgroundColor: Color(0xFF181825),
    ),
    inputDecorationTheme: InputDecorationTheme(
      border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
      filled: true,
      fillColor: const Color(0xFF181825),
    ),
  );
}

void toast(BuildContext context, String text, {bool bad = false}) {
  final m = ScaffoldMessenger.of(context);
  m.hideCurrentSnackBar();
  m.showSnackBar(
    SnackBar(
      content: Text(text),
      backgroundColor: bad ? const Color(0xFF5B2333) : null,
      behavior: SnackBarBehavior.floating,
    ),
  );
}

/// Ejecuta [body] y enseña el error (de Nova o de conexión) en un aviso, en vez de romper la pantalla.
Future<bool> guarded(BuildContext context, Future<void> Function() body) async {
  try {
    await body();
    return true;
  } on ApiException catch (e) {
    if (context.mounted) toast(context, e.message, bad: true);
  } on OfflineException catch (e) {
    if (context.mounted) toast(context, e.message, bad: true);
  } catch (e) {
    if (context.mounted) toast(context, 'Algo falló: $e', bad: true);
  }
  return false;
}

class Field {
  Field(this.label, {this.hint = '', this.number = false});
  final String label;
  final String hint;
  final bool number;
}

/// Un cuadro con uno o varios campos de texto. Devuelve lo escrito (en orden) o null si se cancela.
Future<List<String>?> askFields(
  BuildContext context,
  String title,
  List<Field> fields, {
  String ok = 'Crear',
}) {
  final controllers = [for (final _ in fields) TextEditingController()];
  return showDialog<List<String>>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: Text(title),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            for (var i = 0; i < fields.length; i++)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: TextField(
                  controller: controllers[i],
                  autofocus: i == 0,
                  keyboardType: fields[i].number
                      ? const TextInputType.numberWithOptions(decimal: true)
                      : TextInputType.text,
                  decoration: InputDecoration(
                    labelText: fields[i].label,
                    hintText: fields[i].hint,
                  ),
                ),
              ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(ctx),
          child: const Text('Cancelar'),
        ),
        FilledButton(
          onPressed: () =>
              Navigator.pop(ctx, [for (final c in controllers) c.text.trim()]),
          child: Text(ok),
        ),
      ],
    ),
  );
}

class SectionTitle extends StatelessWidget {
  const SectionTitle(this.text, {super.key});
  final String text;
  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.fromLTRB(4, 18, 4, 6),
    child: Text(
      text.toUpperCase(),
      style: const TextStyle(
        color: kDim,
        fontSize: 12,
        letterSpacing: 1.1,
        fontWeight: FontWeight.w600,
      ),
    ),
  );
}

class EmptyNote extends StatelessWidget {
  const EmptyNote(this.text, {super.key});
  final String text;
  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.all(16),
    child: Text(text, style: const TextStyle(color: kDim)),
  );
}
