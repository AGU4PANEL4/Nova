# Nova en tu celular (misma Wi-Fi)

Nova puede abrir una pequeña **API local con HTTPS** para que tu celular maneje lo básico: temporizadores, recordatorios, notas, archivos,
portapapeles y búsquedas. Hoy se usa desde el **navegador del celular** (una página que sirve el propio Nova); más adelante, una app Android
puede usar exactamente la misma API.

> **Estado:** apagado por defecto. Solo funciona con el celular en **la misma red local** que el PC (y, si lo dejas activado, por Tailscale).

## Activarlo y vincular un celular
1. Ajustes → **Celular: control desde tu teléfono** → marca **Permitir la conexión** → Guardar.
2. Abre el puerto en el cortafuegos (por defecto el **8731**):
   - ufw: `sudo ufw allow 8731/tcp`
   - firewalld: `sudo firewall-cmd --permanent --add-port=8731/tcp && sudo firewall-cmd --reload`
3. Pulsa **Vincular un celular** y escanea el QR con la cámara del celular (también: `./run.sh --pair`).
4. El navegador avisa del certificado: es el de Nova (autofirmado). Acéptalo y el celular queda vinculado. Ese QR vale **una sola vez** y caduca en 3 minutos.

Para probar sin abrir Nova entera: `./run.sh --companion` (arranca solo el servidor y enseña el QR).

## Que funcione también con Nova cerrada (servicio)
Por defecto el servidor vive dentro de Nova: si cierras Nova, la página deja de responder. Para verlo todo desde el celular en cualquier momento (con el PC encendido):

- Ajustes → Celular → marca **Siempre activo (servicio)** → Guardar, o `./run.sh --companion-service on` (`off` lo quita, `status` lo muestra).
- Instala un servicio de usuario de systemd (`nova-companion.service`) que arranca solo al iniciar sesión, **sin ventana ni voz**. Registro: `journalctl --user -u nova-companion -f`.
- Con el servicio, Nova ya no abre su propio servidor (no compiten por el puerto); cambiar de uno a otro es solo marcar la casilla.

Qué hace el servicio con Nova cerrada: ver y crear temporizadores, recordatorios y notas, pasar archivos y portapapeles, buscar, y dejar al día los avisos programados en el celular.
Qué **no** hace: hablar ni sonar en el PC. Los recordatorios que se repiten solo suenan en el PC con Nova abierta (en el celular llegan igual, por ntfy). El **modo privado** también se respeta: cuando Nova lo activa, el servicio deja de anotar el portapapeles.
Con el PC apagado no hay servidor (lo único que llega entonces son los avisos programados en ntfy).

## Qué puedes hacer desde el celular
| Pestaña | Qué hace |
|---|---|
| **Hoy** | Ver, crear y cancelar temporizadores; ver, crear («mañana 9:30 llamar al banco»), posponer y cancelar recordatorios |
| **Notas** | Ver, añadir, marcar y borrar notas por lista |
| **Archivos** | Mandar archivos al PC (caen en `Descargas/Nova-del-celular`, sin pisar nunca otros) y recibir los que dejes en `Descargas/Nova-para-el-celular`, **sin buscar carpetas** (ver abajo) |
| **Más** | Buscar en internet (la misma búsqueda de Nova), enviar texto al portapapeles del PC y traer el actual |

### Archivos sin carpetas
**En Nova (PC)** hay una pestaña propia, **Archivos**, con dos páginas: **Enviar** (arrastras archivos al recuadro o los eliges con el botón, y aparecen solos en el celular; debajo ves lo que aún espera a que el celular lo baje y puedes quitarlo)
y **Recibidos** (lo que mandaste desde el celular, lo más nuevo primero, con **Abrir**, **ver su carpeta** y **borrar** —a la papelera si tu escritorio tiene—, más «Borrar todo» para que no se acumulen; la pestaña muestra un distintivo con lo nuevo).
Si arrastras un archivo a cualquier parte de Nova, el panel de siempre ofrece abajo las conversiones y, **arriba**, «📱 Enviar al celular».
Al elegir una conversión se abre una ventana para decidir el **nombre** y la **carpeta** (por defecto, los del archivo original) y marcar «Mandar también al celular cuando termine».

**Del celular al PC:** en cualquier app (Galería, Archivos, WhatsApp…) pulsa **Compartir → Nova**. El archivo sale solo hacia el PC; si no estás en tu Wi-Fi, espera en la app y sale al llegar.
En el PC cae en `Descargas/Nova-del-celular` y Nova te lo avisa con una notificación con botón **Abrir** (o lo abre directamente, o abre su carpeta): se elige en
Ajustes → Avisos al celular o con `COMPANION_ON_RECEIVE=aviso|abrir|carpeta|nada`.

**Del PC al celular:** arrástralo a Ajustes → Avisos al celular, o `./run.sh --send-to-phone ARCHIVO…` (acepta varios), o clic derecho → «Abrir con» → «Enviar al celular (Nova)»
(se activa con `./run.sh --send-menu on` y se quita con `off`). Aparece solo en la app (pestaña Archivos → «Recibidos del PC»), se baja solo —hasta 100 MB; los más grandes esperan a que los pidas—
y con un toque se abre en la app adecuada. Con la app cerrada, la sincronización en segundo plano (cada ~15 min) lo baja y avisa con una notificación; si tienes avisos por ntfy, además suena enseguida.
Solo funciona por tu Wi-Fi: los archivos no pasan por la nube.

## Seguridad (qué hay y qué no)
- **Solo red local.** El servidor rechaza cualquier dirección que no sea de tu red doméstica (192.168…, 10…, 172.16–31…) o de Tailscale (`COMPANION_TAILSCALE=0` lo quita), aunque el puerto estuviera abierto.
- **HTTPS con certificado propio.** El QR lleva la **huella** del certificado: la futura app Android solo hablará con ese certificado exacto (*pinning*). En el navegador, en cambio, hay que aceptar el aviso del certificado: úsalo solo en una Wi-Fi de confianza (tu casa), no en redes públicas.
- **Código de vinculación de un solo uso** (128 bits, caduca en minutos) que se cambia por una **clave propia de cada celular** (256 bits). En el PC solo queda su huella (sha256), nunca la clave. Se puede **quitar** un celular en cualquier momento (Ajustes, o `./run.sh --revoke ID`); desde ese instante deja de funcionar.
- **Tope de intentos**: 6 intentos de vinculación por minuto, límites de peticiones por celular y de búsquedas.
- **Alcance mínimo.** El celular **no** puede ejecutar comandos, abrir programas ni leer archivos del PC fuera de `Nova-para-el-celular`, ni hablar con el modelo con herramientas (solo hay búsqueda web). Es un mando a distancia de lo básico.
- **Archivos**: tamaño máximo (`COMPANION_MAX_MB`, 200), nombres saneados, sin rutas, sin enlaces simbólicos, nunca se pisa un archivo existente.
- **Modo privado**: con él activo, el historial del portapapeles que ve el celular está vacío.
- Mira qué hace cada celular (últimos movimientos) en Ajustes → Celular; `./run.sh --devices` lista los vinculados.

## Ajustes (`.env`)
```
COMPANION=0               # 1 = servidor encendido al abrir Nova
COMPANION_PORT=8731
COMPANION_CLIPBOARD=1     # el celular puede enviar texto al portapapeles del PC y pedir el actual
COMPANION_MAX_MB=200      # máximo por archivo subido
COMPANION_PAIR_MINUTES=3  # lo que vale un QR
COMPANION_TAILSCALE=1     # aceptar direcciones de Tailscale (para usarlo fuera de casa)
COMPANION_INBOX=          # vacío = Descargas/Nova-del-celular
COMPANION_OUTBOX=         # vacío = Descargas/Nova-para-el-celular
```

## La app para Android (APK)
El código de la app está en la carpeta [`nova_phone/`](../nova_phone) de este repositorio. El APK ya compilado y firmado se descarga de la página **Releases**
(busca «Nova (app)»; sus etiquetas son `app-vX.Y.Z`, distintas de las `vX.Y.Z` de Nova). La app avisa sola cuando hay una versión nueva.
Cómo se publica y cómo se instala, paso a paso: [`nova_phone/RELEASES.md`](../nova_phone/RELEASES.md).

## Nube: fuera de casa y con el PC apagado
En **Ajustes → Avisos al celular → Nube** un asistente crea, en tu cuenta gratuita de Cloudflare, un buzón **cifrado** donde Nova deja tu agenda. El celular la ve desde cualquier red
(aunque el PC esté apagado) y puede **crear y quitar recordatorios**: suenan al momento en el celular y Nova los aplica cuando enciende. La clave de cifrado solo la tienen tu PC y tus celulares.
Sin terminal: dos clics para crear la llave de Cloudflare, pegarla y listo. (En terminal: `./run.sh --cloud setup`.)

## Fuera de casa (más adelante)
La API ya acepta direcciones de **Tailscale** (100.64.0.0/10). Con Tailscale instalado en el PC y en el celular, el PC es alcanzable desde la calle sin abrir puertos en el router:
vincula con el celular en casa y luego usa `https://IP-de-Tailscale-del-PC:8731`. (Con el PC apagado no hay API; los **avisos** sí llegan, porque se programan en ntfy.)

## Para quien programe la app (referencia de la API)
Todas las rutas son `https://IP:PUERTO/api/...`, JSON, y (menos `hello` y `pair`) llevan `Authorization: Bearer <clave>`.

| Método y ruta | Cuerpo / respuesta |
|---|---|
| `GET /api/hello` | `{app, name, fingerprint}` (sin clave) |
| `POST /api/pair` | `{code, name}` → `{token, device_id, name, fingerprint}` (sin clave; el código se gasta) |
| `GET /api/ping`, `/api/status`, `/api/agenda` | estado; `agenda` = `{timers, reminders, now}` |
| `GET /api/cloud` | `{enabled, url?, token?, key?}`: la nube configurada, para que el celular la reciba por la conexión ya vinculada |
| `GET /api/sync?days=14&since=REV` | todo lo que la app necesita para funcionar sin el PC: `{rev, timers, reminders[{id,text,repeat,time,days,occurrences[]}], notes}`; con `since=REV` y sin cambios responde `{unchanged:true}` |
| `POST /api/timers` · `DELETE /api/timers/{id}` | `{minutes\|seconds\|hours, message?}` |
| `POST /api/reminders` · `POST /api/reminders/{id}/snooze` · `DELETE /api/reminders/{id}` | `{text}` en lenguaje natural, o `{text, time, date?, repeat?, days?}`; `{minutes}` |
| `GET/POST /api/notes` · `POST /api/notes/{id}/toggle` · `DELETE /api/notes/{id}` | `{text, lista?}` |
| `GET/POST /api/clipboard` · `GET /api/clipboard/history` | `{text}` |
| `POST /api/files?name=...` (cuerpo = el archivo, `Content-Length` obligatorio) · `GET /api/files` · `GET /api/files/{nombre}` · `DELETE /api/files/{nombre}` | subir / listar / bajar / borrar de `Nova-para-el-celular` |
| `POST /api/search` | `{query}` → `{answer}` |
| `POST /api/unpair` | desvincula este celular |

Errores: `{error: "texto para mostrar"}` con 400 (datos), 401 (sin clave o revocada), 403 (red no permitida / código no válido), 404, 413 (archivo grande), 429 (demasiado seguido).
La huella del certificado (`sha256` de su DER, en hexadecimal) viaja en el enlace del QR: `https://IP:PUERTO/#pair=CÓDIGO&fp=HUELLA&n=NOMBRE`.
