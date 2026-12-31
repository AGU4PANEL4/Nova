import 'package:flutter/material.dart';

import '../core/nova_client.dart';

const Color kBg = Color(0xFF11111B);
const Color kCard = Color(0xFF1E1E2E);
const Color kAccent = Color(0xFFCBA6F7);
const Color kPeach = Color(0xFFFAB387);
const Color kGreen = Color(0xFFA6E3A1);
const Color kRed = Color(0xFFF38BA8);
const Color kDim = Color(0xFF9399B2);

const Color kBlue = Color(0xFF89B4FA);
const Color kText = Color(0xFFCDD6F4);
const Color _glass = Color(0x99313244); // tarjetas translúcidas, como en el escritorio
const Color _line = Color(0x26CDD6F4);

RoundedRectangleBorder _round(double r) => RoundedRectangleBorder(
  borderRadius: BorderRadius.circular(r),
  side: const BorderSide(color: _line),
);

OutlineInputBorder _field(Color color) => OutlineInputBorder(
  borderRadius: BorderRadius.circular(18),
  borderSide: BorderSide(color: color),
);

ThemeData novaTheme() {
  final scheme = ColorScheme.fromSeed(
    seedColor: kAccent,
    brightness: Brightness.dark,
  ).copyWith(primary: kAccent, onPrimary: kBg, secondary: kBlue, surface: kCard, onSurface: kText, error: kRed);
  final pill = ButtonStyle(
    shape: WidgetStatePropertyAll(const StadiumBorder()),
    side: const WidgetStatePropertyAll(BorderSide(color: _line)),
    padding: const WidgetStatePropertyAll(EdgeInsets.symmetric(horizontal: 18, vertical: 12)),
  );
  return ThemeData(
    useMaterial3: true,
    colorScheme: scheme,
    scaffoldBackgroundColor: Colors.transparent, // deja ver el fondo de Nova (NovaBackground)
    appBarTheme: const AppBarTheme(
      backgroundColor: Colors.transparent,
      surfaceTintColor: Colors.transparent,
      scrolledUnderElevation: 0,
      titleTextStyle: TextStyle(color: kText, fontSize: 20, fontWeight: FontWeight.w700),
    ),
    cardTheme: CardThemeData(color: _glass, elevation: 0, margin: const EdgeInsets.symmetric(horizontal: 4, vertical: 5), shape: _round(20)),
    filledButtonTheme: FilledButtonThemeData(style: pill),
    outlinedButtonTheme: OutlinedButtonThemeData(style: pill),
    textButtonTheme: TextButtonThemeData(style: ButtonStyle(shape: WidgetStatePropertyAll(const StadiumBorder()))),
    floatingActionButtonTheme: const FloatingActionButtonThemeData(
      backgroundColor: kAccent,
      foregroundColor: kBg,
      elevation: 2,
      shape: StadiumBorder(),
    ),
    dialogTheme: DialogThemeData(backgroundColor: kCard, shape: _round(26)),
    popupMenuTheme: PopupMenuThemeData(color: const Color(0xFF313244), shape: _round(16)),
    snackBarTheme: SnackBarThemeData(
      backgroundColor: const Color(0xFF313244),
      contentTextStyle: const TextStyle(color: kText),
      shape: _round(16),
    ),
    progressIndicatorTheme: const ProgressIndicatorThemeData(color: kAccent),
    inputDecorationTheme: InputDecorationTheme(
      border: _field(_line),
      enabledBorder: _field(_line),
      focusedBorder: _field(kAccent),
      filled: true,
      fillColor: _glass,
    ),
  );
}

/// El fondo del escritorio: degradado oscuro con manchas de color suaves.
class NovaBackground extends StatelessWidget {
  const NovaBackground({super.key, required this.child});
  final Widget child;

  Widget _glow(Alignment at, Color color) => Positioned.fill(
    child: DecoratedBox(
      decoration: BoxDecoration(
        gradient: RadialGradient(center: at, radius: 1.1, colors: [color, const Color(0x00000000)]),
      ),
    ),
  );

  @override
  Widget build(BuildContext context) => ColoredBox(
    color: kBg,
    child: Stack(
      children: [
        _glow(const Alignment(-1, -0.9), const Color(0x3389B4FA)),
        _glow(const Alignment(1, -0.5), const Color(0x2ECBA6F7)),
        _glow(const Alignment(0.2, 1.2), const Color(0x2294E2D5)),
        Positioned.fill(child: child),
      ],
    ),
  );
}

class NavItem {
  const NavItem(this.icon, this.label);
  final IconData icon;
  final String label;
}

/// La barra de abajo del escritorio: una píldora con la pestaña activa en degradado.
class NovaNavBar extends StatelessWidget {
  const NovaNavBar({super.key, required this.items, required this.index, required this.onTap});
  final List<NavItem> items;
  final int index;
  final ValueChanged<int> onTap;

  @override
  Widget build(BuildContext context) => SafeArea(
    child: Container(
      margin: const EdgeInsets.fromLTRB(14, 4, 14, 10),
      padding: const EdgeInsets.all(5),
      decoration: BoxDecoration(
        color: _glass,
        border: Border.all(color: _line),
        borderRadius: BorderRadius.circular(30),
      ),
      child: Row(
        children: [
          for (var i = 0; i < items.length; i++)
            Expanded(
              child: Semantics(
                button: true,
                selected: i == index,
                child: GestureDetector(
                  behavior: HitTestBehavior.opaque,
                  onTap: () => onTap(i),
                  child: AnimatedContainer(
                    duration: const Duration(milliseconds: 220),
                    padding: const EdgeInsets.symmetric(vertical: 8),
                    decoration: BoxDecoration(
                      borderRadius: BorderRadius.circular(24),
                      gradient: i == index
                          ? const LinearGradient(colors: [Color(0x8089B4FA), Color(0x80CBA6F7)])
                          : null,
                    ),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(items[i].icon, size: 22, color: i == index ? kText : kDim),
                        Text(items[i].label, style: TextStyle(fontSize: 12, color: i == index ? kText : kDim)),
                      ],
                    ),
                  ),
                ),
              ),
            ),
        ],
      ),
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
