// El cifrado de la nube, aparte y sin dependencias de Flutter para poder probarlo con «dart run» (ver tool/cloud_crypto_test.dart).
import 'dart:convert';

import 'package:cryptography/cryptography.dart';

/// Etiquetas que van ligadas al cifrado (las mismas que usa el PC): una orden no puede hacerse pasar por la agenda, ni al revés.
const String kSnapshotAad = 'nova-cloud-v1';
const String kCommandAad = 'nova-cloud-cmd-v1';

List<int> _key(String keyB64) {
  final key = base64Url.decode(keyB64);
  if (key.length != 32) throw const FormatException('clave de la nube no válida');
  return key;
}

/// base64(nonce[12] + texto cifrado + etiqueta[16]) → JSON. Lanza si la clave no es la buena o el bloque está manipulado.
Future<Map<String, dynamic>> decryptBlob(
  String keyB64,
  String blob, {
  String aad = kSnapshotAad,
}) async {
  final box = SecretBox.fromConcatenation(
    base64.decode(blob),
    nonceLength: 12,
    macLength: 16,
  );
  final clear = await AesGcm.with256bits().decrypt(
    box,
    secretKey: SecretKey(_key(keyB64)),
    aad: utf8.encode(aad),
  );
  final j = jsonDecode(utf8.decode(clear));
  if (j is! Map<String, dynamic>) throw const FormatException('agenda no válida');
  return j;
}

/// JSON → base64(nonce[12] + texto cifrado + etiqueta[16]), con un nonce nuevo y aleatorio cada vez.
Future<String> encryptBlob(
  String keyB64,
  Map<String, dynamic> obj, {
  String aad = kSnapshotAad,
}) async {
  final box = await AesGcm.with256bits().encrypt(
    utf8.encode(jsonEncode(obj)),
    secretKey: SecretKey(_key(keyB64)),
    aad: utf8.encode(aad),
  );
  return base64.encode(box.concatenation());
}
