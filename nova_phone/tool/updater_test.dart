// Prueba la comprobación de versiones nuevas (sin móvil ni internet: un «GitHub» de mentira en local). Ejecútalo con:  dart run tool/updater_test.dart
import 'dart:convert';
import 'dart:io';

import '../lib/core/updater.dart';

var fallos = 0;
void check(bool ok, String text) {
  print('${ok ? '✔' : '✘'} $text');
  if (!ok) fallos++;
}

Map<String, dynamic> release(String tag, {bool draft = false, bool pre = false, List<Map<String, dynamic>>? assets, String? body}) => {
  'tag_name': tag,
  'draft': draft,
  'prerelease': pre,
  'html_url': 'https://github.com/ana/nova/releases/tag/$tag',
  'body': body ?? '- Novedades de $tag',
  'assets': assets ??
      [
        {'name': 'nova-${tag.replaceFirst('v', '')}.apk.sha256', 'browser_download_url': 'https://github.com/ana/nova/releases/download/$tag/x.sha256', 'size': 90},
        {'name': 'nova-${tag.replaceFirst('v', '')}.apk', 'browser_download_url': 'https://github.com/ana/nova/releases/download/$tag/nova-${tag.replaceFirst('v', '')}.apk', 'size': 21000000},
      ],
};

Future<HttpServer> fakeGithub(int status, Object? body) async {
  final s = await HttpServer.bind('127.0.0.1', 0);
  s.listen((req) async {
    req.response.statusCode = status;
    req.response.headers.contentType = ContentType.json;
    req.response.write(body is String ? body : jsonEncode(body));
    await req.response.close();
  });
  return s;
}

Future<UpdateCheck> run(int status, Object? body, {String current = '1.0.0', String repo = 'ana/nova', String prefix = 'v'}) async {
  final s = await fakeGithub(status, body is Map<String, dynamic> && body.containsKey('tag_name') ? [body] : body);
  try {
    return await checkForUpdate(repo: repo, current: current, apiBase: 'http://127.0.0.1:${s.port}', tagPrefix: prefix);
  } finally {
    await s.close(force: true);
  }
}

Future<void> main() async {
  // ── versiones
  check(isNewerVersion('v1.2.0', '1.1.9') && isNewerVersion('2.0.0', '1.99.99') && isNewerVersion('1.0.10', '1.0.9'), 'compara por números, no por texto (1.0.10 > 1.0.9)');
  check(!isNewerVersion('1.0.0', '1.0.0') && !isNewerVersion('1.0.0', '1.0.1'), 'igual o anterior: no es nueva');
  check(isNewerVersion('1.0.0', '1.0.0-beta.2') && !isNewerVersion('1.0.0-beta.2', '1.0.0'), 'una final es posterior a su beta');
  check(isNewerVersion('v1.2', '1.1.5') && AppVersion.parse('3')!.toString() == '3.0.0', 'acepta v1.2 y 3 como 1.2.0 y 3.0.0');
  check(AppVersion.parse('1.2.3+45')!.toString() == '1.2.3', 'ignora el +build');
  check(AppVersion.parse('nada') == null && AppVersion.parse('') == null && AppVersion.parse('1.x') == null, 'lo que no es una versión no se entiende');
  check(!isNewerVersion('basura', '1.0.0') && !isNewerVersion('1.0.0', 'basura'), 'con una versión rara, nunca avisa');

  // ── lectura de la release
  var info = parseRelease(release('v1.2.0'), 'ana/nova')!;
  check(info.version == '1.2.0' && info.apkUrl.endsWith('nova-1.2.0.apk') && info.sizeBytes == 21000000 && info.notes == '- Novedades de v1.2.0', 'coge el APK (no el .sha256) y las notas');
  check(parseRelease(release('v1.2.0', draft: true), 'ana/nova') == null && parseRelease(release('v1.2.0', pre: true), 'ana/nova') == null, 'borradores y pre-versiones no cuentan');
  check(parseRelease(release('v1.2.0', assets: []), 'ana/nova') == null, 'sin APK, nada que ofrecer');
  check(
    parseRelease(release('v1.2.0', assets: [{'name': 'nova.apk', 'browser_download_url': 'https://evil.example/nova.apk', 'size': 1}]), 'ana/nova') == null,
    'un APK que no es de este repositorio se ignora',
  );
  check(
    parseRelease(release('v1.2.0', assets: [{'name': 'nova.apk', 'browser_download_url': 'https://github.com/otro/repo/releases/download/v1/nova.apk', 'size': 1}]), 'ana/nova') == null,
    'ni siquiera si es de GitHub pero de otro repositorio',
  );
  check(parseRelease({'tag_name': 7}, 'ana/nova') == null && parseRelease({}, 'ana/nova') == null, 'respuestas raras no rompen');

  // ── comprobación completa
  var r = await run(200, release('v1.2.0'));
  check(r.status == UpdateStatus.available && r.info!.version == '1.2.0', 'hay una versión nueva');
  r = await run(200, release('v1.0.0'));
  check(r.status == UpdateStatus.current, 'ya tienes la última');
  r = await run(200, release('v0.9.0'));
  check(r.status == UpdateStatus.current, 'si la publicada es más vieja, no «actualiza» hacia atrás');
  r = await run(404, {'message': 'Not Found'});
  check(r.status == UpdateStatus.current && r.message.contains('Todavía no'), 'repositorio sin versiones aún');
  r = await run(200, <Object>[]);
  check(r.status == UpdateStatus.current && r.message.contains('Todavía no'), 'lista vacía: tampoco hay versiones');
  r = await run(200, {'message': 'algo raro'});
  check(r.status == UpdateStatus.error, 'si GitHub no devuelve una lista, es un error (no una excepción)');
  r = await run(403, {'message': 'rate limit'});
  check(r.status == UpdateStatus.error && r.message.contains('esperar'), 'límite de GitHub: se explica');
  r = await run(500, '');
  check(r.status == UpdateStatus.error, 'error de GitHub: se explica');
  r = await run(200, 'esto no es json');
  check(r.status == UpdateStatus.error, 'respuesta ilegible: error, no excepción');
  r = await run(200, release('v1.2.0'), current: '0.0.0-dev');
  check(r.status == UpdateStatus.off, 'compilación de desarrollo: comprobación apagada');
  r = await run(200, release('v1.2.0'), repo: '');
  check(r.status == UpdateStatus.off, 'sin repositorio configurado: apagada');
  r = await run(200, release('v1.2.0'), repo: '../../etc/passwd');
  check(r.status == UpdateStatus.off, 'un nombre de repositorio raro no se acepta');
  // ── un repositorio compartido con otro proyecto (Nova usa v0.4.0… y la app app-v1.2.0…)
  final mixed = [
    release('v0.9.0', assets: []),                               // una versión de Nova: sin APK
    release('app-v1.1.0'),
    release('app-v1.3.0'),                                       // la más alta de la app, aunque no sea la primera de la lista
    release('app-v1.2.0'),
    release('app-v2.0.0-beta.1', pre: true),                     // pre-versión: no se ofrece
    release('v5.0.0'),                                           // «más alta» pero de Nova: no cuenta para la app
  ];
  r = await run(200, mixed, prefix: 'app-v');
  check(r.status == UpdateStatus.available && r.info!.version == '1.3.0' && r.info!.apkUrl.contains('/app-v1.3.0/'), 'con prefijo app-v elige la versión más alta de la APP: ${r.info?.version}');
  r = await run(200, mixed, prefix: 'app-v', current: '1.3.0');
  check(r.status == UpdateStatus.current, 'ya tienes la 1.3.0: nada que ofrecer (aunque haya un v5.0.0 de Nova)');
  r = await run(200, [release('v0.9.0'), release('v5.0.0')], prefix: 'app-v');
  check(r.status == UpdateStatus.current, 'si solo hay versiones de Nova, la app no tiene actualización');
  check(versionFromTag('app-v1.2.0', 'app-v')!.toString() == '1.2.0' && versionFromTag('v1.2.0', 'app-v') == null && versionFromTag('app-v1.2.0', 'v') == null, 'el prefijo decide de quién es cada etiqueta');
  r = await run(200, mixed);
  check(r.status == UpdateStatus.available && r.info!.version == '5.0.0', 'con el prefijo por defecto (v) se comporta como antes');
  r = await checkForUpdate(repo: 'ana/nova', current: '1.0.0', apiBase: 'http://127.0.0.1:1');
  check(r.status == UpdateStatus.error && r.message.contains('internet'), 'sin internet: lo dice');

  if (fallos > 0) throw StateError('$fallos comprobaciones fallaron');
}
