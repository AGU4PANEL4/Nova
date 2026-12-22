// El enlace del QR de Nova: https://IP:PUERTO/#pair=CÓDIGO&fp=HUELLA&n=NOMBRE
class PairLink {
  PairLink({
    required this.host,
    required this.port,
    required this.code,
    required this.fingerprint,
    required this.name,
  });

  final String host;
  final int port;
  final String code;
  final String fingerprint; // sha256 del certificado, 64 caracteres hexadecimales en minúsculas
  final String name;

  @override
  String toString() => 'PairLink($host:$port, ${fingerprint.substring(0, 8)}…)';
}

final RegExp _hex64 = RegExp(r'^[0-9a-f]{64}$');
final RegExp _codeChars = RegExp(r'^[A-Za-z0-9_-]{8,64}$');

/// Lee el enlace del QR (o pegado a mano). Devuelve null si no es un enlace de vinculación de Nova válido.
PairLink? parsePairLink(String raw) {
  final text = raw.trim();
  if (text.isEmpty) return null;
  final Uri uri;
  try {
    uri = Uri.parse(text);
  } on FormatException {
    return null;
  }
  if (uri.scheme != 'https' || uri.host.isEmpty || !uri.hasFragment)
    return null;
  final Map<String, String> frag;
  try {
    frag = Uri.splitQueryString(uri.fragment);
  } on FormatException {
    return null;
  } on ArgumentError {
    return null;
  }
  final code = frag['pair'] ?? '';
  final fp = (frag['fp'] ?? '').toLowerCase();
  if (!_codeChars.hasMatch(code) || !_hex64.hasMatch(fp)) return null;
  final port = uri.hasPort ? uri.port : 443;
  if (port <= 0 || port > 65535) return null;
  return PairLink(
    host: uri.host,
    port: port,
    code: code,
    fingerprint: fp,
    name: frag['n'] ?? 'Nova',
  );
}
