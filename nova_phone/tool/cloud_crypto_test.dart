// Comprueba que la app y el PC se entienden (AES-256-GCM) en las dos direcciones. Ejecútalo con:  dart run tool/cloud_crypto_test.dart
// Los bloques de ejemplo se generaron en Python (tests/test_cloud.py tiene los mismos vectores): clave = bytes 0..31.
import 'dart:convert';

import '../lib/core/cloud_crypto.dart'; // (ruta relativa: no depende del nombre del paquete)

const keyB64 = 'AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=';
const agendaBlob =
    'ZGVmZ2hpamtsbW5vMzm2CRWIdKQcDyqGvgpI0WCsJDDQXd9Ai+LxZNlgFGquy4Nhj7tYqd+OPDNh0NrzldwTyjkLOSHxXA==';
const ordenBlob =
    'eHl6e3x9fn+AgYKDanSZ/KYX2bJAlGuKl3JNMurmRg35kf/YDh02ZaiGEG+6WNxGSBbpLIwCiX7f4CRcXCRTWJIQ5DP+2iCUAA90HnMBUH+dPpdkZP54F2p7EwKFEx7G+mpGt6o9iibWWCl9u7YqRUdw1schBqQdJ13R4XvQNDaRGQs76pqCNytRRQ==';

var fallos = 0;
void check(bool ok, String text) {
  print('${ok ? '✔' : '✘'} $text');
  if (!ok) fallos++;
}

Future<bool> falla(Future<Object?> Function() f) async {
  try {
    await f();
    return false;
  } catch (_) {
    return true;
  }
}

Future<void> main() async {
  final data = await decryptBlob(keyB64, agendaBlob);
  check(
    data['hola'] == 'mundo' && jsonEncode(data['n']) == '[1,2,3]' && data['ñ'] == 'áéí',
    'La app descifra la agenda que cifra el PC',
  );
  check(
    await falla(() => decryptBlob(base64Url.encode(List<int>.filled(32, 7)), agendaBlob)),
    'Con otra clave no se abre',
  );

  final orden = await decryptBlob(keyB64, ordenBlob, aad: kCommandAad);
  check(
    orden['op'] == 'reminder_add' && orden['text'] == 'llamar al banco ñ' && orden['at'] == 1798000000,
    'La app descifra una orden que cifra el PC',
  );
  check(await falla(() => decryptBlob(keyB64, ordenBlob)), 'Una orden no se abre como agenda');
  check(
    await falla(() => decryptBlob(keyB64, agendaBlob, aad: kCommandAad)),
    'La agenda no se abre como orden',
  );

  // lo que la app cifra tiene que poder abrirlo el PC: se imprime para comprobarlo en Python (ver README_APP.md)
  final mia = await encryptBlob(keyB64, {'v': 1, 'id': 'cmd-desde-dart-01', 'op': 'reminder_add', 'text': 'ñandú ✔'}, aad: kCommandAad);
  final vuelta = await decryptBlob(keyB64, mia, aad: kCommandAad);
  check(vuelta['text'] == 'ñandú ✔', 'Ida y vuelta de la app consigo misma');
  check(mia != await encryptBlob(keyB64, vuelta, aad: kCommandAad), 'Cada cifrado usa un nonce distinto');
  print('BLOB_DESDE_DART=$mia');

  if (fallos > 0) throw StateError('$fallos comprobaciones fallaron');
}
