# Cómo publicar versiones de Nova

Para quien mantiene el repositorio. Las versiones son **etiquetas de git** (`v0.1.0-alpha.1`…) y Nova se actualiza siguiéndolas (⚙ Ajustes → Actualizaciones).

## Cómo se numeran las versiones (SemVer)

Una versión tiene tres números: **`MAYOR.MENOR.PARCHE`**, por ejemplo `0.3.2`.

| Número | Súbelo cuando… | Ejemplo |
|---|---|---|
| **PARCHE** (`0.3.1` → `0.3.2`) | arreglas errores sin añadir nada nuevo | corregiste que «pausa» lance una rutina |
| **MENOR** (`0.3.2` → `0.4.0`) | añades algo nuevo sin romper lo que ya tenía el usuario | el ajuste de voz, el modo `--report` |
| **MAYOR** (`0.4.0` → `1.0.0`) | cambias algo de forma que **puede romper** lo de antes (formato de `.env`, de `routines.toml`…) | |

Al subir uno, los de su derecha vuelven a cero (`0.3.2` → `0.4.0`, no `0.4.2`).

**Mientras el primer número es `0` (`0.x.y`) el proyecto está «en desarrollo inicial»**: todo puede cambiar. Se pasa a `1.0.0` cuando lo consideras estable y
prometes no romper lo que funciona sin avisar. No hace falta tener prisa: muchos proyectos viven años en `0.x`.

### Las letras: alpha, beta, rc

Detrás de los números se añade un guion y una etiqueta para decir «esto todavía **no es la versión final**»:

| Etiqueta | Significa | Ejemplo |
|---|---|---|
| `-alpha.N` | Primeras pruebas. Faltan cosas, puede fallar mucho, cambia a diario. | `v0.1.0-alpha.1`, `v0.1.0-alpha.2` |
| `-beta.N` | Ya tiene todo lo que debe tener; se están buscando y arreglando fallos. | `v0.1.0-beta.1` |
| `-rc.N` (*release candidate*) | «Candidata»: si no aparece nada grave, **esta misma** pasa a ser la final. | `v0.1.0-rc.1` |
| *(sin etiqueta)* | La versión final de ese número. | `v0.1.0` |

El orden es: `v0.1.0-alpha.1` < `v0.1.0-alpha.2` < `v0.1.0-beta.1` < `v0.1.0-rc.1` < **`v0.1.0`** < `v0.1.1` < `v0.2.0`.
(Una versión final es siempre más nueva que sus alpha/beta/rc. Los números del final se comparan como números: `alpha.10` es posterior a `alpha.9`.)

**Camino típico:** `v0.1.0-alpha.1` → `alpha.2` → … → `v0.1.0-beta.1` → `beta.2` → `v0.1.0-rc.1` → `v0.1.0` → (arreglos) `v0.1.1` → (algo nuevo) `v0.2.0-alpha.1` …

La etiqueta se escribe **siempre con `v` delante y minúsculas**: `v0.1.0-alpha.1`. Nova solo reconoce ese formato; cualquier otra etiqueta (`backup`, `1.0`, `release-2`) se ignora.
(Python usa otra grafía, `0.1.0a1`, pero para etiquetas de git se usa la de SemVer con guion.)

## Primer commit y primera versión

```bash
cd ~/Apps/Nova                        # tu carpeta de Nova
git init -b main                      # crea el repositorio, con la rama «main»
git config user.name  "Tu nombre"     # (si no lo tenías ya configurado en git)
git config user.email "tu@correo"

git status                            # MIRA qué se va a subir: no debe salir .env, voices/, models/ ni .venv/
git add -A
git status                            # y otra vez, ya con todo preparado
git commit -m "Primera versión pública de Nova"
```

En GitHub: **New repository** → nombre `Nova` → **sin** README, `.gitignore` ni licencia (ya los tienes) → Create. Después:

```bash
git remote add origin https://github.com/AGU4PANEL4/Nova.git
git push -u origin main

git tag -a v0.1.0-alpha.1 -m "Nova 0.1.0-alpha.1: primera versión pública"   # -a = etiqueta «anotada» (con mensaje y fecha)
git push origin v0.1.0-alpha.1                                              # las etiquetas NO se suben con el push normal
```

Y, para que se vea bonito, en GitHub → **Releases → Draft a new release** → elige la etiqueta → marca **Set as a pre-release** (porque es alpha) → pega lo
de tu `CHANGELOG.md` → Publish.

> Si el repositorio es **privado**, quien instale necesita acceso (Nova no pide contraseñas en segundo plano: dirá que no puede comprobar). Para que se
> actualicen los demás, hazlo público o dales acceso.

## El día a día

Trabaja en `main` con commits pequeños y claros. Los mensajes, en presente y diciendo **qué cambia**:

```
Arregla que «pausa la canción» lance la rutina Descanso
Añade el ajuste de estilo y velocidad por voz
Actualiza el README con el modo --report
```

Cuando quieras que los demás reciban lo hecho, **publica una versión**:

1. Mueve lo que hay en `## [Sin publicar]` de `CHANGELOG.md` a una sección nueva con la versión y la fecha.
2. Pasa las pruebas: `scripts/tests.sh`.
3. `git add -A && git commit -m "Prepara la versión 0.1.0-alpha.2"`
4. `git tag -a v0.1.0-alpha.2 -m "Nova 0.1.0-alpha.2"`
5. `git push && git push origin v0.1.0-alpha.2`
6. (Opcional) crea la *Release* en GitHub, marcando «pre-release» si lleva alpha/beta/rc.

Los commits que no llevan etiqueta **no llegan** a quien usa el canal «Versiones» (el de por defecto): solo a quien elige «Cada cambio». Así puedes trabajar tranquilo en `main`.

### Si te equivocas

```bash
git tag -d v0.1.0-alpha.2                  # borra la etiqueta en tu equipo
git push origin :refs/tags/v0.1.0-alpha.2  # y en GitHub (hazlo solo si nadie la ha instalado todavía)
```

Mejor no «mover» una etiqueta ya publicada: publica la siguiente (`alpha.3`). Quien ya actualizó a la anterior no se entera de que cambió.

## Cómo la usa Nova

- Comprueba con `git fetch --tags` y mira las etiquetas `vX.Y.Z[-pre]` **que estén en tu rama**; la más alta (según el orden de arriba) es la «versión nueva».
- Actualizar es `git merge --ff-only <esa etiqueta>`: avanza exactamente hasta ella, no hasta lo que se haya publicado después.
- El canal se elige en ⚙ Ajustes → Actualizaciones (o `UPDATE_CHANNEL` en `.env`): `tags` (por defecto, incluye alpha/beta), `stable` (solo finales) o `dev` (cada commit).
- Si el repositorio todavía no tiene ninguna etiqueta de versión, se siguen los commits. En cuanto publiques la primera, empieza a seguir las versiones.
- La versión instalada sale de `git describe --tags`: `v0.1.0-alpha.1` si estás justo en ella, o `v0.1.0-alpha.1-5-gabc1234` si hay 5 cambios después.
