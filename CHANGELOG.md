# Historial de cambios

Aquí se anota lo que trae cada versión de Nova. Las versiones siguen [SemVer](https://semver.org/lang/es/) (`MAYOR.MENOR.PARCHE`, con `-alpha.N` / `-beta.N` / `-rc.N`
mientras no es definitiva).

## [Sin publicar]

Lo que se vaya haciendo después de la última versión va aquí, y pasa a su versión cuando se publica.

- **Nova en el celular (misma Wi-Fi):** una API local con **HTTPS** y vinculación por **QR de un solo uso** (clave distinta y revocable por celular) para manejar desde el navegador del teléfono los temporizadores, recordatorios, notas, archivos (PC ↔ celular, en dos carpetas acotadas), portapapeles y búsquedas. Apagada por defecto: Ajustes → Celular, o `./run.sh --companion` para probarla sin abrir Nova; `--pair`, `--devices`, `--revoke ID` y `--send-to-phone ARCHIVO`. Solo acepta direcciones de tu red local (y Tailscale, para usarlo fuera de casa más adelante). No puede ejecutar comandos ni leer tu disco. Toda la referencia y la seguridad en `docs/CELULAR.md`; la API está pensada para que una app Android la use tal cual. `GET /api/sync` entrega la agenda completa con las próximas veces de cada recordatorio (para que la app programe sus propias alarmas). **Siempre activo (servicio):** `./run.sh --companion-service on` (o Ajustes → Celular) deja el servidor como servicio de usuario de systemd: la página funciona aunque Nova esté cerrada (ver y crear temporizadores, recordatorios y notas, archivos, portapapeles, búsquedas), sin ventana ni voz; respeta el modo privado de Nova (ahora compartido entre procesos con un archivo que caduca si ese Nova se cierra) y las sincronizaciones de avisos al celular usan un candado de archivo para no programar nada doble.
- **Pestaña «Archivos» en Nova** (Enviar / Recibidos): arrastra o elige archivos para el celular, y ve, abre y borra lo que recibes (con papelera y «Borrar todo»). Al arrastrar un archivo a Nova, arriba sale «📱 Enviar al celular» y abajo siguen las conversiones; al elegir una, una ventana pide el nombre y la carpeta (por defecto los del original) y permite mandar el resultado al celular. La ventana de Convertir también tiene ahora carpeta y «mandar al celular».
- **Archivos entre el PC y el celular sin carpetas:** en el celular, **Compartir → Nova** desde cualquier app manda el archivo al PC (espera en cola si no hay Wi-Fi), y en el PC llega con una notificación con botón «Abrir» (o se abre solo / abre su carpeta: `COMPANION_ON_RECEIVE`). Del PC al celular: arrastrar a Ajustes → Avisos al celular, `./run.sh --send-to-phone ARCHIVO…` (ahora acepta varios) o «Abrir con → Enviar al celular» en el gestor de archivos (`./run.sh --send-menu on`); en la app aparece solo en «Recibidos del PC» y se abre con un toque. El PC también avisa por ntfy si lo tienes. La app móvil necesita la versión `app-v1.1.0` o posterior.
- **Los avisos llegan al celular con el PC apagado:** al crear un recordatorio o temporizador, Nova lo deja **programado en el servidor de ntfy** (cabecera `delay`) y es el servidor quien lo entrega a su hora, aunque el PC esté apagado, suspendido o Nova cerrada. Vale también para los recordatorios que se repiten (se programan las veces que caigan en los próximos ~3 días y se van reponiendo cada vez que Nova o el PC estén encendidos). Cancelar, posponer, mover o deshacer cancelan el aviso programado; cuando suena en el PC ya no se manda un segundo aviso al celular. Límites de ntfy: de 10 s a 3 días de antelación. No sirve con el servidor directo en el propio PC (`NTFY_LOCAL`). Se apaga con `PHONE_SCHEDULE=0` o en Ajustes → Avisos al celular. Ojo: el texto espera en el servidor de ntfy hasta su hora. Los temporizadores solo se mandan al celular si `PHONE_TIMERS=1`. Compruébalo con tu servidor: `./run.sh --phone-test` (manda un aviso a 30 s y otro que cancela). Además se corrige el texto de la pestaña Recordatorios (decía que todo suena con Nova cerrada).
- **Volver a la versión anterior:** Ajustes → Actualizaciones → «Volver a la versión anterior» (solo aparece si se puede y no borra cambios tuyos). Además, si una versión recién instalada no llega a abrirse **dos veces seguidas**, el tercer arranque vuelve solo a la anterior y te lo cuenta; ese commit no se vuelve a ofrecer. La red de seguridad (`bootguard.py`) solo usa la librería estándar para funcionar aunque lo demás esté roto.
- **Calibrar el nombre con tu voz:** Ajustes → Nombre y detector → «Calibrar mi voz» (o `./run.sh --wake-calibrate`): dices el nombre 5 veces, ves cómo lo escribe Whisper y aprende esas variantes (nunca palabras corrientes). Y «Frases ignoradas» muestra las últimas 20 y por qué se descartaron, sin tener que usar `--debug` (solo en memoria).
- **Deshacer por voz:** «deshaz eso», «eso no», «cancela lo último»… revierte la última acción de los últimos 15 minutos: temporizador, recordatorio, nota (o su borrado), volumen, brillo y pausa/siguiente de la música. Lo que no se puede revertir de verdad no se anota; Nova lo dice en vez de fingir.
- **Modo privado:** «modo privado» (o «por media hora»), «no guardes esto», «sal del modo privado», «olvida esta conversación». Dentro no se guarda la conversación (al salir se olvida lo hablado), ni la memoria, ni el registro, ni capturas de seguimiento, ni el portapapeles. Lo que pides expresamente (notas, recordatorios, temporizadores) sí se guarda. Hay un indicador 🔒 en la ventana. No sobrevive a reiniciar Nova.
- **Historial del portapapeles (solo en memoria):** «¿qué he copiado?», «pega lo anterior», «copia el segundo del historial», y el modelo puede buscar («¿qué copié sobre el pedido?») pero nunca escribir. No anota lo que venga de un gestor de contraseñas ni lo que parezca una clave. `CLIP_HISTORY=0` lo apaga.
- **Latencia con consejos:** `./run.sh --latency` ahora termina con «qué podrías cambiar», apoyado en tus tiempos reales (modelo de Whisper, `STT_BACKEND`, `SILENCE_SECS`, proveedor, voz); con menos de 5 turnos no aconseja nada.

## [0.1.0-alpha.2] — 2026-12-14

Palabra de activación más fiable, recordatorios que no inventan, avisos al terminar, copia de seguridad, el convertidor de archivos y un instalador más cuidadoso.

### Palabra de activación más fiable
- **Ya no se activa sola:** el nombre cuenta solo **al empezar** la frase («Nova, qué hora es», «oye Nova…») o **al terminarla** («apaga la luz, Nova»), no a mitad de una conversación ajena o de la tele. Si prefieres el comportamiento anterior: Ajustes → Nombre y detector, o `WAKE_POSITION=anywhere`.
- **Funciona cuando Whisper lo escribe distinto:** «Noa», «Nuova», «Nobá» o «Nueva, …» se entienden como el nombre si traen una orden detrás (nunca solos, y palabras como «novia» o «Nueva York» no cuentan). Ajustable con `WAKE_FUZZY` y `WAKE_FUZZY_MIN`.
- **Whisper ya no «lee» su propia instrucción:** con ruido o silencio a veces «transcribía» la frase de contexto que lleva el nombre y Nova contestaba «Dime.» sin que dijeras nada. Ahora se descarta, igual que los trozos que Whisper marca como silencio, y un «Nova» suelto dentro de un clip de más de 3 s (ruido) se ignora.
- **Detector Vosk con seguridad:** si el detector duda y Whisper no escribió el nombre, ya no se acepta como orden (`WAKE_MIN_CONF`). Con `--debug` se imprime por qué se ignoró cada frase (🔕), para afinar con datos.

### Pulido del día a día
- **Avisa al terminar:** tras una acción hecha (temporizador, nota, música, ventanas, rutinas…) Nova lo dice y pregunta «¿algo más?» en vez de quedarse callada escuchando; si no dijo nada, al menos «Listo.». Se elige en Ajustes → Ventana y opciones (o `FOLLOWUP_MODE` en `.env`): **voz** (la frase), **sonido** (un «ding» corto) u **off**. Un «no, gracias», «nada más» o «así está bien» justo después **cierra la conversación** al instante; sin que ella lo haya preguntado, esas frases no cierran nada.
- **Recordatorios sin inventar:** si falta la hora o el día, Nova **pregunta** en vez de poner uno cualquiera («mañana comprar pan» ya no se crea a las 9:00). Además aparece una **tarjeta «¿A qué hora?»** en pantalla (día y hora con un toque) y, si contestas por voz, se quita sola.
- **Posponer y mover recordatorios:** por voz («pospón el de las 5 diez minutos», «pospón eso» = el último que sonó, «cámbialo a las 6», «muévelo al viernes») y con un botón **+10 min** en cada recordatorio de la pestaña. La notificación de escritorio de un recordatorio lleva el botón **Posponer** (`SNOOZE_MINUTES`, 10 por defecto).
- **Celular:** la pestaña Recordatorios dice si los avisos llegan también al celular (ntfy) y cómo activarlo. Siguen llegando aunque Nova esté cerrada.
- **Latencia medida:** `./run.sh --latency` (y una sección en `--report`) muestra cuánto tarda cada etapa de un turno (oír, esperar al modelo, empezar a hablar, total) y cuál pesa más. Solo se guardan tiempos, nunca lo que dijiste.
- **Copia de seguridad en un archivo:** Ajustes → Ventana y opciones → «Copia de seguridad», o `./run.sh --export [ruta]` / `--import copia.zip`. Guarda notas, recordatorios, memoria, rutinas, disparadores, vigilancias, ciudad, preferencias de la ventana y ajustes; **las claves y el tema del celular no van** salvo que lo pidas (`--with-keys`). Al restaurar, lo de antes queda aparte y tus claves actuales no se borran; solo se aceptan archivos conocidos y válidos.
- Los selectores de cada grupo (Timers/Recordatorios, Notas/Memoria…) son **más grandes** y cómodos de pulsar.

### Recordatorios y nuevo aspecto del convertidor
- **Barra de abajo más compacta:** en vez de siete botones, **cuatro grupos** (Chat · Tiempo · Sistema · Personal) y, dentro de cada uno, un selector pequeño para pasar entre sus páginas parecidas (Timers/Recordatorios, Control/Vigía, Notas/Memoria), con el número de pendientes de cada una. Una función nueva entra en el grupo al que se parece, sin amontonar la barra.
- **Los recordatorios se programan a la hora de pared** (`--on-calendar` de systemd) y no «dentro de N segundos»: si el equipo se suspende por la noche, un recordatorio de las 9:00 suena a las 9:00, no 8 horas más tarde. Siguen sonando con Nova cerrada.
- **Página de Recordatorios:** los recordatorios tienen su propio sitio y se ven **con la fecha y la hora a la que se activan** («Hoy · 18:30», «Mañana · 09:00», «Lun 14 dic»), agrupados por día, no como una cuenta atrás. Se añaden escribiendo una frase («mañana 9:30 llamar al banco», «en 2 horas…», «todos los lunes 9:00…») y se ve al momento cuándo sonará. Los Timers vuelven a ser solo cuentas atrás; Notas, solo notas y listas. «Recuérdame…» por voz crea un recordatorio de verdad (con su hora exacta) y «¿qué tengo pendiente?» lo cuenta con fecha y hora.
- **Capa de arrastrar rehecha:** panel de cristal que sube suave, borde discontinuo animado, baldosas de color por formato que aparecen una tras otra, iluminación al tocar y destello al confirmar.
- **Ventana de Convertir rehecha** con el mismo estilo: tarjetas, baldosas de formato, insignias de color por archivo y botón con degradado.

### Convertidor de archivos
- Nuevo atajo **Control → Convertir** y herramienta de voz («convierte el informe a PDF»): Word, Excel, PowerPoint, PDF e imágenes de un formato a otro, y varias imágenes en un solo PDF. Todo en tu equipo, sin subir nada a internet.
- Quitar la contraseña de PDF, Word, Excel y PowerPoint **solo con la contraseña correcta**; se escribe únicamente en la ventana (nunca por voz ni chat, no se guarda ni se registra) y se crea una copia, sin tocar el original.
- **Arrastrar un archivo sobre Nova** (modo mini o completo) enseña, con una pequeña animación, los formatos a los que se puede convertir; se suelta sobre uno y se convierte.
- Se puede **cambiar el nombre** del resultado antes de convertir, y lo ya convertido **sale de la lista**.
- La ventana de Convertir se ha rehecho (más limpia): formatos como pastillas, filas de archivos con su ✕, y **se cierra sola** al terminar bien (Nova avisa del resultado); si algo falla se queda abierta.
- Arreglado: copiar al portapapeles (traducir, «cópialo», reportes) fallaba con «Command '['wl-copy']' timed out» porque `wl-copy` se queda en segundo plano y Nova esperaba a que cerrara sus tuberías.
- **Conversión de PDF mucho más fiel** (Word y PowerPoint): tablas con bordes como tablas (celdas combinadas, colores de fondo, números a la derecha; en PowerPoint, tablas de PowerPoint), fotos con transparencia o giradas sin recuadro negro ni deformarse, varias fotos en la misma fila, fotos dentro de celdas, dibujos, logos y gráficas insertados como imagen, y títulos con su tamaño, letra y color. Usa `numpy` y `pillow` (ya eran dependencias) y `pdfimages` de poppler.
- Conversión de PDF, pulida con un documento real (formulario con cabecera de banda gris, tablas anchas y columnas con texto girado): se ignora lo que el PDF tiene **fuera de la página** (antes salía como tablas sueltas al principio), el **texto girado** (etiquetas verticales) se escribe girado y en su columna, las bandas de fondo con texto encima ya no se parten en trozos, y en Word las celdas llevan márgenes pequeños (no se parte el texto letra a letra) y nunca llevan estilo de título. En PowerPoint, una tabla con textos colocados a mano, o con columnas diminutas, se dibuja como fondo sin texto y cada texto queda en su sitio.
- PDF → Word, PowerPoint y odt ya no usan el importador de PDF de LibreOffice (sus archivos podían colgar al abrirlos): ahora los construye Nova con `python-docx` y `python-pptx` (párrafos, títulos, listas, tablas, imágenes). Nuevas dependencias: `python-docx`, `python-pptx`.
- El resultado nunca pisa archivos existentes. `./run.sh --doctor` comprueba LibreOffice y poppler.
- `install.sh` instala `poppler` y ofrece LibreOffice (opcional). Dependencias nuevas de Python: `pypdf`, `cryptography`, `msoffcrypto-tool`.
- `install.sh` solo instala los paquetes del sistema que **faltan**: si tus repositorios van por detrás de lo que tienes instalado, ya no intenta bajar de versión pipewire (ni rompe el sonido). Si aun así pacman falla por espejos atrasados, el instalador ofrece (con un Enter) refrescarlos (`cachyos-rate-mirrors` en CachyOS), actualizar el sistema y reintentar.
- El panel Control tiene un atajo más; el modelo ya no se presenta como «Garuda + Hyprland» sino «Arch + Hyprland».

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

[Sin publicar]: https://github.com/AGU4PANEL4/Nova/compare/v0.1.0-alpha.2...HEAD
[0.1.0-alpha.2]: https://github.com/AGU4PANEL4/Nova/compare/v0.1.0-alpha.1...v0.1.0-alpha.2
[0.1.0-alpha.1]: https://github.com/AGU4PANEL4/Nova/releases/tag/v0.1.0-alpha.1
