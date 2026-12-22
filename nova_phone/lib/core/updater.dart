// Avisa de versiones nuevas de la app mirando las «Releases» de GitHub del propio repositorio. Dart puro (solo dart:io): se prueba con
// «dart run tool/updater_test.dart». No descarga ni instala nada: da el enlace del APK y Android hace el resto (el usuario pulsa «Instalar»).
//
// Ambas constantes las pone la compilación en GitHub (--dart-define): quien haga su propio «fork» y compile, recibe los avisos de SU repositorio.
// Con «flutter run» a secas (sin definirlas) la comprobación queda apagada.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

const String kAppVersion = String.fromEnvironment('APP_VERSION', defaultValue: '0.0.0-dev');
const String kRepo = String.fromEnvironment('GITHUB_REPO', defaultValue: '');
// Las versiones de la app se etiquetan con este prefijo («v» → v1.2.0, «app-v» → app-v1.2.0). Si la app comparte repositorio con otro proyecto
// (Nova también usa etiquetas v0.1.0…), el prefijo evita confundirlas.
const String kTagPrefix = String.fromEnvironment('RELEASE_TAG_PREFIX', defaultValue: 'v');

/// «v1.2.3», «1.2», «1.2.3-beta.1+7» → (1, 2, 3, prerelease?). Lo que no se entiende da null.
class AppVersion implements Comparable<AppVersion> {
  AppVersion(this.major, this.minor, this.patch, this.pre);
  final int major, minor, patch;
  final String pre; // vacío = versión final

  static AppVersion? parse(String text) {
    final m = RegExp(r'^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.\-]+))?(?:\+.*)?$').firstMatch(text.trim());
    if (m == null) return null;
    return AppVersion(
      int.parse(m.group(1)!),
      int.parse(m.group(2) ?? '0'),
      int.parse(m.group(3) ?? '0'),
      m.group(4) ?? '',
    );
  }

  @override
  int compareTo(AppVersion o) {
    for (final c in [major.compareTo(o.major), minor.compareTo(o.minor), patch.compareTo(o.patch)]) {
      if (c != 0) return c;
    }
    if (pre == o.pre) return 0;
    if (pre.isEmpty) return 1; // 1.2.3 es posterior a 1.2.3-beta
    if (o.pre.isEmpty) return -1;
    return pre.compareTo(o.pre);
  }

  @override
  String toString() => '$major.$minor.$patch${pre.isEmpty ? '' : '-$pre'}';
}

/// «app-v1.2.0» con prefijo «app-v» → 1.2.0. Una etiqueta que no empieza por el prefijo (p. ej. «v0.4.0» de otro proyecto) no es de esta app.
AppVersion? versionFromTag(String tag, String prefix) =>
    tag.startsWith(prefix) ? AppVersion.parse(tag.substring(prefix.length)) : null;

bool isNewerVersion(String candidate, String current) {
  final a = AppVersion.parse(candidate), b = AppVersion.parse(current);
  return a != null && b != null && a.compareTo(b) > 0;
}

class UpdateInfo {
  UpdateInfo({
    required this.version,
    required this.apkUrl,
    required this.pageUrl,
    required this.notes,
    required this.sizeBytes,
  });
  final String version;
  final String apkUrl; // el APK, de este mismo repositorio
  final String pageUrl; // la página de la versión
  final String notes;
  final int sizeBytes;
}

enum UpdateStatus { off, current, available, error }

class UpdateCheck {
  UpdateCheck(this.status, {this.info, this.message = ''});
  final UpdateStatus status;
  final UpdateInfo? info;
  final String message;
}

/// De la respuesta de GitHub («releases/latest») a lo que importa. Null si no hay un APK de ESTE repositorio.
UpdateInfo? parseRelease(Map<String, dynamic> json, String repo, {String prefix = kTagPrefix}) {
  if (json['draft'] == true || json['prerelease'] == true) return null;
  final tag = json['tag_name'];
  final v = tag is String ? versionFromTag(tag, prefix) : null;
  if (v == null) return null;
  final downloads = 'https://github.com/$repo/releases/download/';
  final assets = json['assets'];
  if (assets is! List) return null;
  for (final a in assets) {
    if (a is! Map) continue;
    final name = a['name'], url = a['browser_download_url'];
    // solo APK y solo de las releases de este repositorio: nunca un enlace cualquiera que aparezca en la respuesta
    if (name is String && name.toLowerCase().endsWith('.apk') && url is String && url.startsWith(downloads)) {
      final page = json['html_url'];
      final size = a['size'];
      return UpdateInfo(
        version: v.toString(),
        apkUrl: url,
        pageUrl: page is String && page.startsWith('https://github.com/$repo/') ? page : 'https://github.com/$repo/releases/latest',
        notes: (json['body'] is String ? json['body'] as String : '').trim(),
        sizeBytes: size is int ? size : 0,
      );
    }
  }
  return null;
}

/// Mira si hay una versión más nueva. Nunca lanza: devuelve el estado. [apiBase] solo se cambia en las pruebas.
Future<UpdateCheck> checkForUpdate({
  String repo = kRepo,
  String current = kAppVersion,
  String apiBase = 'https://api.github.com',
  String tagPrefix = kTagPrefix,
  Duration timeout = const Duration(seconds: 10),
}) async {
  if (!RegExp(r'^[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+$').hasMatch(repo) || AppVersion.parse(current) == null || current.startsWith('0.0.0')) {
    return UpdateCheck(UpdateStatus.off);
  }
  final http = HttpClient()..connectionTimeout = timeout;
  try {
    final req = await http.getUrl(Uri.parse('$apiBase/repos/$repo/releases?per_page=30')).timeout(timeout);
    req.headers.set('Accept', 'application/vnd.github+json');
    req.headers.set('User-Agent', 'Nova-App/$current');
    final resp = await req.close().timeout(timeout);
    final text = await resp.transform(utf8.decoder).join().timeout(timeout);
    if (resp.statusCode == 404) {
      return UpdateCheck(UpdateStatus.current, message: 'Todavía no hay versiones publicadas.');
    }
    if (resp.statusCode == 403 || resp.statusCode == 429) {
      return UpdateCheck(UpdateStatus.error, message: 'GitHub pide esperar un poco. Prueba más tarde.');
    }
    if (resp.statusCode != 200) {
      return UpdateCheck(UpdateStatus.error, message: 'GitHub respondió ${resp.statusCode}.');
    }
    final j = jsonDecode(text);
    if (j is! List) return UpdateCheck(UpdateStatus.error, message: 'Respuesta inesperada de GitHub.');
    // de todas las versiones de ESTA app (por el prefijo de la etiqueta y con APK), la más alta; no «la última publicada»
    UpdateInfo? best;
    for (final r in j) {
      final info = r is Map<String, dynamic> ? parseRelease(r, repo, prefix: tagPrefix) : null;
      if (info != null && (best == null || isNewerVersion(info.version, best.version))) best = info;
    }
    if (best != null && isNewerVersion(best.version, current)) {
      return UpdateCheck(UpdateStatus.available, info: best);
    }
    return UpdateCheck(UpdateStatus.current, message: j.isEmpty ? 'Todavía no hay versiones publicadas.' : '');
  } on SocketException {
    return UpdateCheck(UpdateStatus.error, message: 'Sin internet para buscar actualizaciones.');
  } on TimeoutException {
    return UpdateCheck(UpdateStatus.error, message: 'GitHub tardó demasiado en contestar.');
  } on Object {
    return UpdateCheck(UpdateStatus.error, message: 'No pude comprobar las actualizaciones.');
  } finally {
    http.close(force: true);
  }
}
