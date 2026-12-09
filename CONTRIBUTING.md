# Cómo ayudar a probar y mejorar Nova

¡Gracias por probar Nova! Esto es lo que más ayuda:

## Probar y reportar fallos

1. Instala Nova siguiendo el [README](README.md) y úsala unos días.
2. Cuando algo falle, ejecuta `./run.sh --report`: guarda un archivo con el sistema, Hyprland, la música, la voz, el diagnóstico y los últimos
   eventos (**las claves van tapadas**, pero puede incluir frases que dijiste: revísalo antes). Abre un
   [Issue](../../issues/new/choose) con la plantilla «Reportar un fallo» y pega lo relevante.
3. Si falla al abrir, `./run.sh --debug` muestra más detalle. Para comprobar que todo está bien sin reportar nada: `./run.sh --doctor`.

Nova te avisa sola cuando hay una versión nueva (⚙ Ajustes → Actualizaciones, donde también eliges si recibir alpha/beta, solo estables o cada
cambio): actualiza cuando quieras y comprueba si el fallo sigue. Indica en el Issue qué versión tienes.

## Proponer cambios

- Haz un *fork*, crea una rama y abre un *Pull Request* explicando qué cambia y por qué.
- Antes de enviarlo, ejecuta las pruebas: `scripts/tests.sh` (no abren ventanas ni usan tus claves).
- El código y los mensajes están en español. Procura que cada cambio nuevo traiga su prueba en `tests/`.

## Qué NO subir nunca

Tu `.env`, claves, `voices/`, `models/` o `.venv/`. El `.gitignore` ya los excluye; si dudas, mira `git status` antes de cada commit.

## Publicar una versión (solo quien mantiene el repositorio)

Las versiones son etiquetas de git (`v0.1.0-alpha.1`, `v0.1.0-beta.1`, `v0.1.0`…). Los pasos y cómo numerarlas están en
[docs/PUBLICAR.md](docs/PUBLICAR.md).
