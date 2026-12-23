# Publicar el APK en GitHub y actualizarlo

La app vive en la carpeta `nova_phone/` **del mismo repositorio que Nova** (el de `asistente`).

**Cómo funciona:** subes una etiqueta `app-v1.0.1` → GitHub Actions compila el APK, lo firma con tu llave y lo publica en **Releases** → la app de quien ya la tiene instalada lo detecta y ofrece descargarlo.
Nada de esto cuesta dinero. **El repositorio tiene que ser público**: así la app puede consultar las versiones sin ninguna clave.

> **Dos tipos de etiqueta en el mismo repositorio** (no se mezclan):
> `v0.2.0` = una versión de **Nova** en el PC (la usa su actualizador) · `app-v1.0.1` = una versión de la **app** del celular.

## Preparación (una sola vez)

**1. Mete la app en el repositorio de Nova.** Si hoy está en `~/Proyectos/nova_phone`:
```bash
cd ~/Proyectos
mkdir -p asistente/nova_phone
tar --exclude=build --exclude=.dart_tool --exclude=.git -cf - -C nova_phone . | tar -xf - -C asistente/nova_phone
cd asistente
unzip -o ~/Descargas/nova_phone_app.zip       # la app al día + los flujos de GitHub (.github/workflows)
cd nova_phone
flutter clean && flutter pub get
flutter pub add url_launcher                  # para abrir la descarga
```
(La carpeta vieja `~/Proyectos/nova_phone` puedes dejarla como respaldo y borrarla cuando todo funcione.)

**2. Crea tu llave de firma** (un solo comando; hace falta Java, `keytool`), **desde la carpeta `nova_phone`**:
```bash
python3 tools/prepare_android.py        # si no lo habías hecho
python3 tools/setup_signing.py
```
Crea `android/app/nova-release.jks` y `android/key.properties` (nunca se suben a git: quedan en el `.gitignore` de la app **y** en el de Nova), cambia `build.gradle` para firmar con ella y te muestra **tres secretos**.
Guárdalos en GitHub: *Settings → Secrets and variables → Actions → New repository secret* (con `gh` son tres líneas que el propio script te imprime). Luego sube todo:
```bash
cd ..                                   # raíz del repositorio de Nova
git add -A && git status                # comprueba que NO aparece ningún .jks ni key.properties
git commit -m "App móvil dentro del repositorio + publicación del APK" && git push
```

**3. Copia de seguridad de la llave (importante).** Guarda `nova_phone/android/app/nova-release.jks` y las contraseñas de `nova_phone/android/key.properties` **fuera del ordenador** (gestor de contraseñas, USB).
Android solo deja actualizar una app si la versión nueva está firmada con **la misma llave**. Si la pierdes, la gente tendría que desinstalar y volver a vincular el celular.

**4. Cámbiate a la versión firmada (una vez).** La app que tienes instalada ahora está firmada con la llave de depuración, y Android no permite actualizarla con otra llave. Una sola vez:
desinstala Nova del celular, instala la primera versión publicada (paso siguiente) y vuelve a vincularla. Haz esto **antes** de dársela a nadie más.

## Publicar una versión

```bash
git tag app-v1.0.0
git push origin app-v1.0.0
```
En la pestaña **Actions** verás «Publicar APK de la app» trabajando (unos 5-10 minutos). Al terminar, en **Releases** aparece «Nova (app) 1.0.0» con `nova-1.0.0.apk` y su huella `.sha256`.
Para la siguiente: sube el número (`app-v1.0.1` arreglos, `app-v1.1.0` novedades, `app-v2.0.0` cambios grandes) y repite. El código de versión de Android se calcula solo y crece siempre.
Una etiqueta con guion (`app-v1.1.0-beta.1`) se publica como «pre-versión»: no se ofrece a nadie por la app.

Antes de etiquetar, prueba en local lo mismo que hará GitHub (desde `nova_phone/`):
```bash
flutter build apk --release        # sale en build/app/outputs/flutter-apk/app-release.apk
```

## Instalar (para quien no sabe nada)

1. En el celular, abrir la página **Releases** del repositorio (`https://github.com/TU-USUARIO/TU-REPOSITORIO/releases`), buscar la más reciente que se llame **«Nova (app) X.Y.Z»** y pulsar el archivo **nova-X.Y.Z.apk**.
2. Abrir el archivo descargado y pulsar **Instalar**. La primera vez Android pide permitir «instalar apps de esta fuente» para el navegador: se acepta.
3. Si Play Protect avisa de «app no verificada», es porque la app no está en Google Play: «Instalar de todos modos».
4. Abrir Nova y vincularla (QR de Nova en el PC: Ajustes → Avisos al celular).

## Actualizar

La app busca sola, una vez cada vez que se abre: si hay versión nueva aparece un aviso en «Hoy» y en **Más → Versión de la app** con el botón **Descargar**. Se baja el APK, se abre y se pulsa «Instalar»: la vinculación y los datos se conservan.
También sirve [Obtainium](https://obtainium.imranr.dev/) (app gratuita): apuntándola al repositorio, avisa e instala las versiones nuevas sin que la app haga nada.

## Si algo falla

- **`429 Too Many Requests` al descargar de Maven/Gradle**: es un límite pasajero de los servidores de descarga con las direcciones de GitHub. No es tu código. El flujo ya reintenta solo hasta 4 veces y guarda en caché lo descargado; si aun así falla, espera 10-15 minutos y repítelo: `gh run rerun ID --failed`.
- **«Faltan los secretos de firma»**: repite el paso 2 (los tres secretos, con esos nombres exactos).
- **«keystore password was incorrect»** o **«Los secretos de firma no cuadran»**: la contraseña (o el alias, o la llave) guardados en GitHub no son los de tu `nova-release.jks`. Se arregla guardando los tres otra vez, **desde los mismos archivos y desde `nova_phone/`**:
  ```bash
  cd ~/Proyectos/asistente/nova_phone
  PW=$(grep '^storePassword=' android/key.properties | cut -d= -f2-)
  keytool -list -keystore android/app/nova-release.jks -storepass "$PW" -alias nova | head -3   # debe mostrar la entrada «nova»
  printf '%s' "$PW" | gh secret set ANDROID_KEYSTORE_PASSWORD
  base64 -w0 android/app/nova-release.jks | gh secret set ANDROID_KEYSTORE_BASE64
  printf '%s' nova | gh secret set ANDROID_KEY_ALIAS
  gh run list -L 3                      # y luego:  gh run rerun ID_DE_LA_FALLIDA --failed
  ```
  (Si el `keytool` de arriba falla en tu PC, el problema está en tus archivos locales, no en GitHub.)
- **«El APK salió firmado con la llave de depuración»**: falta subir el cambio de `build.gradle` (`git add -A && git commit && git push`) antes de etiquetar.
- **Falla la compilación por una plataforma de Android**: en `tools/prepare_android.py` se usa `compileSdk 37`; GitHub la descarga sola, pero si hay un error de licencias o de versión, pásame el mensaje.
- **La app no avisa de la versión nueva**: solo avisa si la versión instalada salió de GitHub (las compilaciones con `flutter run` la tienen apagada), la release no es borrador ni pre-versión, la etiqueta empieza por `app-v` y el repositorio es público.
- **Se filtraron los secretos o la llave**: crea una llave nueva con `setup_signing.py` en otra carpeta, cambia los secretos, y avisa a la gente de que tendrá que reinstalar una vez (la llave vieja ya no es de fiar).

## Nova (PC) y la app

La app y Nova se hablan por una API pequeña; mientras no se rompa, cualquier versión de una funciona con la otra. Como van en el mismo repositorio, un cambio que toque a las dos puede ir en un único commit; si una versión de Nova necesita una app más nueva, publica también `app-vX.Y.Z` y el aviso de la app saldrá solo.
Nova (el PC) se actualiza sola desde las etiquetas `vX.Y.Z`; las `app-v…` las ignora.
