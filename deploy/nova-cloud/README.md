# Nova Cloud

Un buzón **gratuito y cifrado** para que tu celular vea la agenda de Nova (recordatorios, temporizadores, notas) **desde cualquier red y con el PC apagado**.
Cada persona lo despliega en **su propia cuenta de Cloudflare**: no hay servidor central, nadie más ve tus datos.

## Cómo funciona

- Nova (en el PC) cifra la agenda con AES-256-GCM y sube **un solo bloque** al buzón. La clave solo la tienen tu PC y tus celulares.
- El celular baja ese bloque (en segundo plano, cada ~15 min, y al abrir la app) y lo descifra. Las alarmas se programan en el propio celular.
- El buzón solo ve texto ilegible y el momento de la última subida. Para entrar hace falta el token.
- Cuando el celular está en tu Wi-Fi sigue hablando directo con Nova; la nube es el respaldo.
- **Crear y quitar recordatorios desde el celular sin Nova a la vista:** la alarma queda en el celular al momento y la orden (cifrada) espera en el buzón. Nova la recoge en cuanto esté encendido y con internet (≤ 2 min), la aplica con las reglas de siempre y la borra del buzón. En la lista se ve «en cola» hasta entonces.

## Instalar

### Forma fácil (recomendada): desde Nova, sin terminal

1. Abre Nova → **Ajustes → Avisos al celular → Nube**.
2. **① Crear mi llave en Cloudflare**: se abre la página de Cloudflare con los permisos ya marcados. Baja, pulsa *Continue to summary* y *Create Token*, y copia la llave que muestra. (Si no tienes cuenta, el botón «No tengo cuenta» la crea gratis en un minuto.)
3. **② Pega la llave** en el cuadro y pulsa **③ Crear mi buzón**.

Nova hace el resto: crea la base de datos, sube el buzón con su token secreto, activa su dirección `.workers.dev`, comprueba que contesta y sube la primera copia de tu agenda. La llave de Cloudflare solo se usa en ese momento: **Nova no la guarda** y puedes borrarla después en Cloudflare (Mi perfil → Tokens de API).

Para ver tu agenda en el celular, abre la app **una vez en tu Wi-Fi**: recibe la nube sola.

Lo mismo en terminal: `./run.sh --cloud setup`.

El mismo botón sirve para **actualizar** el buzón cuando salga una versión nueva y, marcando «Cambiar también las claves», para cambiar el token y la clave si pierdes un celular.

### Forma manual (con terminal, si prefieres controlarlo todo)

1. En el PC: `./run.sh --cloud init` → te da un **token**. Cópialo.
2. Despliega el buzón (Node 20+ y una cuenta gratuita de Cloudflare):
   ```bash
   cd nova-cloud
   npm install
   npx wrangler login
   npx wrangler deploy
   npx wrangler secret put NOVA_TOKEN      # el nombre es NOVA_TOKEN; pega el token cuando lo pida
   ```
   Si `deploy` se queja de que la base de datos no existe: `npx wrangler d1 create nova-cloud`, copia el `database_id` dentro de `wrangler.jsonc` (en `d1_databases`) y repite `npx wrangler deploy`.
3. Con la dirección que te da Cloudflare:
   ```bash
   ./run.sh --cloud connect https://nova-cloud.TU-USUARIO.workers.dev
   ./run.sh --cloud test        # sube, baja y descifra: debe decir «bien»
   ```
4. Abre la app del celular una vez en tu Wi-Fi.

Un subdominio recién creado puede tardar uno o dos minutos en tener su certificado: si `connect` da un error de SSL, espera y repite.

## Comandos

| | |
|---|---|
| `./run.sh --cloud setup` | el asistente en terminal: crea el buzón por ti (lo mismo que la pantalla de Nova) |
| `./run.sh --cloud init` | crea el token y la clave (si ya existen, los muestra) |
| `./run.sh --cloud connect URL` | conecta con tu buzón y sube la primera copia |
| `./run.sh --cloud test` | prueba de punta a punta |
| `./run.sh --cloud status` | cuándo subió el PC por última vez |
| `./run.sh --cloud rotate` | token y clave nuevos (si perdiste un celular); cambia también `NOVA_TOKEN` en Cloudflare |
| `./run.sh --cloud off` | borra token y clave del PC; los celulares se olvidan de la nube al verte en tu Wi-Fi |

## Costes y límites (plan gratuito de Cloudflare, comprobado el 20/12/2026 en su documentación)

| | Gratis | Uso típico de Nova |
|---|---|---|
| Peticiones al Worker | 100 000 / día | ~100 / día por celular en segundo plano + ~750 / día del PC encendido (mira cada 2 min si hay órdenes) |
| D1: filas leídas | 5 millones / día | 1 por petición |
| D1: filas escritas | 100 000 / día | unas pocas al día (cambios, «sigo vivo» cada 6 h y 2 por cada orden del celular) |
| D1: almacenamiento | 5 GB | unos KB |
| CPU por petición | 10 ms | el Worker no cifra nada: sobra |

Los límites los fija Cloudflare y pueden cambiar: mira [developers.cloudflare.com/workers/platform/pricing](https://developers.cloudflare.com/workers/platform/pricing/).
Si alguna vez se superan, el buzón deja de contestar hasta las 00:00 UTC y la app sigue con la última copia y sus alarmas.

## Seguridad, en corto

- Cifrado de extremo a extremo: el buzón nunca recibe la clave. Un atacante que robe el token solo podría *borrar o reemplazar* el bloque, no leerlo; la app rechaza lo que no se abre con su clave.
- El token tiene que tener ≥ 32 caracteres; si no, el buzón rechaza todo (error 503).
- La llave de Cloudflare del asistente lleva solo tres permisos (Workers Scripts: editar, D1: editar, Cuenta: leer) y no se guarda; bórrala cuando termines.
- Si pierdes un celular: `--cloud rotate`, cambia `NOVA_TOKEN` en Cloudflare y revoca el celular con `--revoke`.
- Las órdenes del celular van cifradas con la misma clave (y una etiqueta distinta): el buzón no puede inventarlas ni leerlas, y Nova solo acepta **crear** (una vez, cada día o de lunes a viernes) y **quitar** recordatorios; cualquier otra cosa se descarta. Con solo el token no se puede hacer nada en tu PC.
- Límite de la cola: 200 órdenes; lo que Nova no recoja en 30 días se borra.
- Aún necesitan tu Wi-Fi: temporizadores, posponer, notas, portapapeles y archivos.
- La agenda sube con ventana de 30 días; si las notas son enormes (> ~1 MB cifrado) se suben sin notas para que los avisos nunca dejen de llegar.

## Actualizar un buzón ya desplegado

Si ya tenías el buzón de la versión anterior, solo hay que subir el código nuevo (el token y la base de datos se conservan):

```bash
cd nova-cloud            # la carpeta con el código nuevo
npx wrangler deploy
```

Después, `./run.sh --cloud test` debe decir también «Órdenes del celular: disponibles».
