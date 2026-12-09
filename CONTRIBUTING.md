# Cómo ayudar a probar y mejorar Nova

¡Gracias por probar Nova! Esto es lo que más ayuda.

> **Dónde se prueba:** Nova se desarrolla y se prueba en **Garuda y CachyOS** (Arch) con **Hyprland**. En otras derivadas de Arch debería funcionar;
> en otras distribuciones o escritorios puede fallar. Si lo pruebas en una distinta, cuéntalo en un Issue aunque todo vaya bien.

## Reportar un fallo

1. Instala Nova siguiendo el [README](README.md) y úsala unos días.
2. Cuando algo falle, ejecuta `./run.sh --report`: guarda un archivo con el sistema, Hyprland, la música, la voz, el diagnóstico y los últimos
   eventos. **Las claves van tapadas, pero puede incluir frases que dijiste: revísalo antes de pegarlo, porque los Issues son públicos.**
3. Abre un [Issue](../../issues/new/choose) con la plantilla «Reportar un fallo», pega lo relevante e indica qué **versión** de Nova tienes.
4. Si falla al abrir, `./run.sh --debug` muestra más detalle. Para comprobar que todo está bien sin reportar nada: `./run.sh --doctor`.

Nova te avisa sola cuando hay una versión nueva (⚙ Ajustes → Actualizaciones, donde también eliges si recibir alpha/beta, solo estables o cada
cambio): actualiza cuando quieras y comprueba si el fallo sigue.

## Proponer una idea

Abre un [Issue](../../issues/new/choose) con la plantilla «Proponer una idea». Un ejemplo concreto de para qué la usarías ayuda mucho más que una descripción general.

## Proponer cambios (Pull Request)

- **Si es algo grande, pregunta antes** en un Issue, para no perder tu esfuerzo. Si ya lo hiciste para ti, también puedes enviarlo.
- **Un Pull Request por cada cosa.** Si tienes varias mejoras o arreglos, envíalos por separado y no mezcles cambios personales (por ejemplo, tus propios valores por defecto).
- **Lo que gaste muchos recursos o sea solo estético** debe poder desactivarse en Ajustes y venir **desactivado por defecto**. Nova tiene que seguir siendo cómoda para usar a diario.
- Explica qué cambia y por qué.

### Preparar el entorno

```bash
# 1. Haz un fork en GitHub y clónalo
git clone https://github.com/TU_USUARIO/Nova.git ~/Apps/Nova && cd ~/Apps/Nova

# 2. Instala las dependencias (Arch y derivadas): paquetes, entorno .venv, voz y modelo del nombre
./install.sh

# 3. Crea una rama, haz tus cambios y pruébalos
git switch -c mi-cambio
./run.sh --debug        # abre Nova mostrando más detalle
scripts/tests.sh        # pruebas automáticas: no abren ventanas ni usan tus claves
```

### Estilo del código y de los commits

- El código, los comentarios y los mensajes de Nova están **en español**.
- Cada cambio nuevo debería traer su prueba en `tests/` (`scripts/tests.sh test_x` ejecuta solo un archivo, por ejemplo `scripts/tests.sh tests.test_agenda`).
- Los mensajes de commit van en presente y dicen qué cambia: «Arregla que “pausa la canción” lance la rutina Descanso», «Añade el ajuste de estilo y velocidad por voz».
- Si el cambio se nota al usarla, añade una línea en `## [Sin publicar]` del [CHANGELOG](CHANGELOG.md).

## Antes de enviar

Comprueba que no subes nada privado: tu `.env`, claves, `voices/`, `models/` o `.venv/`. El `.gitignore` ya los excluye, pero si dudas, mira `git status` antes de cada commit.
