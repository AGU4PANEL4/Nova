# Nova para el celular (app Android) · primera versión

Hace lo mismo que la página del celular (hoy, notas, archivos, buscar y portapapeles), pero como app:
vincula escaneando el QR **y solo habla con el certificado de TU Nova** (huella fijada), y guarda una **copia de tu agenda** para verla sin conexión.
**Entrega 2: alarmas en el propio celular** (suenan con el PC apagado, la app cerrada y sin internet).

## Instalar (o actualizar) sobre tu proyecto `nova_phone`
```bash
cd ~/dev/nova_phone
unzip -o ~/Descargas/nova_phone_app.zip
flutter pub add flutter_secure_storage path_provider mobile_scanner file_picker flutter_local_notifications timezone workmanager cryptography
python3 tools/prepare_android.py     # permisos, receptores de alarmas y «desugaring» en Gradle (solo añade lo que falta)
flutter run -d IDENTIFICADOR_DE_TU_CELULAR
```
La primera compilación con las alarmas tarda más (Gradle baja cosas nuevas). `flutter_local_notifications` 23 exige un Android Gradle Plugin y un
`compileSdk` recientes: el script pone `compileSdk = 37`; si Gradle se queja de la versión del plugin de Android (AGP), pégame el mensaje.

## Probar las alarmas
1. Abre la app y permite las notificaciones cuando lo pida. Arriba, en «Hoy», debe salir en verde «🔔 N alarmas en este celular · la próxima: …».
2. Menú ⋮ → **Probar alarma (10 s)**: bloquea la pantalla; a los 10 segundos debe sonar y vibrar.
3. De verdad sin el PC: crea en Nova un recordatorio para dentro de 3-4 minutos, abre la app un momento (se lleva la copia), **apaga el PC** y espera.
4. Reinicia el celular: las alarmas deben seguir ahí (el plugin las reprograma al arrancar).
5. Samsung: si una alarma llega tarde con la pantalla apagada, pon la app en «Sin restricciones» en Ajustes → Aplicaciones → Nova → Batería.

**Ojo con el doble aviso:** si en Nova tienes activados los avisos al celular por ntfy (Ajustes → Avisos al celular), el mismo recordatorio llegará por ntfy **y** por la alarma de la app. Cuando confíes en las alarmas de la app, desactiva «Recordatorios» y «Con el PC apagado» en Nova.

**Entrega 3: sincronización en segundo plano.** Aunque la app esté cerrada, cada ~15 min (el mínimo de Android; puede tardar más con el celular en reposo) pregunta a Nova si cambió algo y reprograma las alarmas. Solo cuando el PC está encendido y el celular en la misma Wi-Fi; si no, se queda con la última copia. Las alarmas programadas cubren 30 días hacia delante.

Probarla: crea un recordatorio en Nova para dentro de ~40 min, **no abras la app**, espera ~20 min con el PC encendido y apágalo. Debe sonar en el celular. (Si en Samsung no se sincroniza, pon la app en «Sin restricciones» en Batería.)

**Sobre ntfy:** un recordatorio creado justo antes de apagar el PC (menos de ~15 min antes de que el celular sincronice) solo lo cubre ntfy. Por eso conviene dejar activado «Con el PC apagado» como red de seguridad; solo recibirás aviso doble en esos casos.

## Probar el resto
1. En el PC, Nova (o `./run.sh --companion`, o el servicio) tiene que estar en marcha y el puerto 8731 abierto en el cortafuegos.
2. En el PC: Ajustes → Celular → **Vincular un celular** (aparece un QR).
3. En la app: apunta la cámara al QR (te pedirá permiso de cámara). Si no puedes escanear, pega el enlace en el cuadro de abajo.
4. Prueba: crear un temporizador y un recordatorio, una nota, subir una foto, bajar un archivo (pon uno en `Descargas/Nova-para-el-celular` del PC), buscar algo, enviar y traer el portapapeles.
5. Apaga el Wi-Fi del celular: la app debe seguir mostrando la última copia, con el aviso «Sin conexión».

## Si algo falla al compilar
- Pega las **primeras** líneas del error (las últimas suelen ser consecuencia).
- Errores de `FilePicker.pickFiles` / `saveFile`: ese paquete cambió su interfaz varias veces; dime la versión que `flutter pub add` instaló (está en `pubspec.yaml`).
- Errores de Gradle o de `minSdk`: dime el mensaje; suele ser una línea en `android/app/build.gradle.kts`.
- Samsung: si la instalación se bloquea, es el Bloqueador automático.

## Qué hay dentro
- `lib/core/` (Dart puro, probado contra un Nova real): cliente HTTPS con la huella fijada, lectura del enlace del QR, SHA-256, formatos.
- `lib/app_state.dart`: vinculación, copia local de la agenda (`/api/sync`) y estado de conexión.
- `lib/background.dart`: la tarea periódica (workmanager) que sincroniza y reprograma alarmas sin abrir la app.
- `lib/alarms/`: qué alarmas programar (Dart puro, probado) y el servicio que las programa en Android.
- `lib/ui/`: pantallas (vincular, Hoy, Notas, Archivos, Más).


## Entrega 4: la nube (agenda desde cualquier red)

Si en el PC activaste la nube (en Nova: Ajustes → Avisos al celular → Nube; ver `nova-cloud/README.md`), la app recibe **sola** la dirección, el token y la clave
la próxima vez que abras la app o sincronice en tu Wi-Fi. Cuando no alcanza a Nova (otra red, PC apagado) baja la agenda cifrada del buzón y reprograma
las alarmas; lo mismo hace la sincronización en segundo plano, ahora también con datos móviles. «Más → Nube» muestra si está activa y cuándo subió el PC su última copia.

Instalar: `flutter pub add cryptography` (Dart puro) y `flutter run`. Comprobar el cifrado (debe imprimir dos ✔): `dart run tool/cloud_crypto_test.dart`.
Por ahora la nube es de **solo lectura**: crear o borrar desde el celular sigue necesitando tu Wi-Fi.


## Entrega 5: recordatorios desde el celular sin Nova a la vista

Con la nube activa y sin alcanzar a Nova (otra red, PC apagado), «Nuevo → Recordatorio» abre un formulario con fecha y hora (una vez, todos los días o de lunes a viernes).
La alarma queda en el celular **al momento** y la orden cifrada espera en el buzón; Nova la aplica cuando esté encendido y con internet. Mientras tanto la lista dice «en cola».
Quitar un recordatorio funciona igual. Si Nova no puede crear alguno, la pestaña «Hoy» te lo dice. Con Nova a la vista todo sigue como antes (frase libre, posponer, temporizadores).

Pruebas de la lógica (Dart puro, sin móvil): `dart run tool/pending_test.dart` y `dart run tool/cloud_crypto_test.dart` (deben salir todo ✔).
Requiere actualizar también el buzón (`npx wrangler deploy` en `nova-cloud`) y el PC (`asistente_nube.zip`).


## Entrega 6: APK en GitHub y actualizaciones

El APK se compila y se firma solo en GitHub (Actions) y se publica en Releases; la app avisa cuando hay una versión nueva (Más → Versión de la app).
Todo el paso a paso está en `RELEASES.md`. Requiere `flutter pub add url_launcher`.
Pruebas: `dart run tool/updater_test.dart` y `python3 tool/test_tools.py`.
