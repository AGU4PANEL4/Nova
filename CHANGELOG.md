# Historial de cambios

Aquí se anota lo que trae cada versión de Nova. Las versiones siguen [SemVer](https://semver.org/lang/es/) (`MAYOR.MENOR.PARCHE`, con `-alpha.N` / `-beta.N` / `-rc.N`
mientras no es definitiva); cómo se numeran y se publican está en [docs/PUBLICAR.md](docs/PUBLICAR.md).

## [Sin publicar]

Lo que se vaya haciendo después de la última versión va aquí, y pasa a su versión cuando se publica.

## [0.1.0-alpha.1] — primera versión pública

Primera versión que se comparte. Ya se usa a diario, pero es **alpha**: puede fallar y cambiar de un día para otro.

### Voz y conversación
- Conversación por voz que se puede interrumpir; se despierta con «Nova» o con un atajo de teclado.
- Voces de Piper con **ajuste por voz** (estilo y velocidad) y catálogo de España, México y Argentina.
- Lo que dice en voz alta se normaliza: fechas, horas, unidades y dinero pasan a palabras («5 km/h» → «5 kilómetros por hora»).
- La música baja sola mientras te habla y vuelve medio segundo después de que termina.
- Búsqueda web que contrasta varias fuentes: da el consenso, señala en qué discrepan y puede detallar las otras fuentes sin buscar de nuevo.

### Música
- Controla el reproductor que elijas (pausa, siguiente, anterior…); «pon música» suena en tu reproductor y, si este no deja ponerle una canción, usa el interno y lo dice.

### Ventana
- Rediseño: navegación abajo, cabeceras iguales en todas las páginas y estados vacíos con explicación.
- Panel de **Control** editable directamente (arrastrar, ocultar, diseños, deshacer).
- Modo mini con subtítulos que se adapta al tamaño mínimo que acepta Hyprland.
- Asistente de primer uso con barra de progreso.

### Órdenes locales
- Rutinas (modos) que se ejecutan sin gastar tokens; una frase solo las activa si va rodeada de palabras de cortesía.
- Cada orden resuelta sin el modelo muestra por qué: «⚡ orden local · …».

### Fiabilidad y diagnóstico
- `./run.sh --report`: un archivo con todo lo necesario para entender un fallo (claves tapadas).
- Los temporizadores y las preferencias se guardan de forma atómica, con candado y copia de seguridad.
- Actualizaciones por **versiones** (etiquetas), con canal estable y de desarrollo.

[Sin publicar]: https://github.com/AGU4PANEL4/Nova/compare/v0.1.0-alpha.1...HEAD
[0.1.0-alpha.1]: https://github.com/AGU4PANEL4/Nova/releases/tag/v0.1.0-alpha.1
