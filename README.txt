SKYNET Cloud Drive 0.22.1 — Corrección del panel

- En 0.22.0 el panel fallaba cada segundo al medir la caché y la tarjeta "Cola de subida" y
  "Pendientes locales" dejaban de actualizarse. Corregido (lo detectaron las pruebas en Windows).

SKYNET Cloud Drive 0.22.0 — Más simple: sin disco T:

El disco virtual T: era la parte que más fallaba (Windows espera respuestas inmediatas y cada
acción era un viaje a Telegram). Desde esta versión SKYNET es un explorador de tu nube:

- Subir archivos, Subir carpeta (con todas sus subcarpetas) o arrastrar archivos y carpetas a la
  ventana. Se suben a la carpeta que estás viendo.
- Progreso claro: "Subiendo 12 de 340 · foto.jpg", porcentaje y velocidad; aviso junto al reloj
  al terminar. Se puede cancelar en Transferencias.
- Si se corta (internet, cierre, cancelación), sube la misma carpeta otra vez: lo que ya está en
  Telegram se salta y continúa donde quedó.
- La tarjeta "Disco virtual (T:)" pasa a ser "Cola de subida". Se quitan el botón de montar y la
  opción "Montar T: al conectar".
- Navegar, descargar, vista previa, papelera y actualizaciones siguen igual. Los pendientes que
  quedaron de T: se terminan de subir solos.
- Corrección para Windows: una lectura del índice pedida justo después de guardar algo podía
  saltarse (el reloj de Windows avanza a saltos de ~15 ms) y la app no veía su último cambio.

SKYNET Cloud Drive 0.21.3 — Copias de miles de archivos

Diagnóstico (registros del 16 y 17-dic): al copiar miles de archivos a T:, cada archivo hacía 3
publicaciones en Telegram (documento, registro en SKYNET System y edición del texto) y leía el
índice 2 veces. Telegram frenó la cuenta: esperas de 9 s en cada lectura y una de 27 minutos.

- Un solo mensaje por archivo: el texto del documento ya es su registro (lo entienden todas las
  versiones). 3 veces menos peticiones.
- Las subidas pendientes leen el índice como mucho cada 60 s (antes, 2 veces por archivo), y las
  del disco T: usan el índice que ya tiene el disco (se recarga cada 20 s).
- Ritmo de envío: un documento por segundo como mínimo entre uno y otro; si Telegram pide esperar,
  se espacian más (hasta 8 s) y luego vuelven a acelerar solos.
- Progreso visible: "Subiendo pendientes: 125 de 6506 · archivo.jpg" abajo y en la tarjeta
  Transferencias; "Pendientes locales" muestra el ritmo y el tiempo que falta
  ("· 40/min · faltan ~2.7 h"); al terminar, aviso junto al reloj.
- Actualizar con subidas en curso: pregunta "¿Actualizar de todos modos?" (los pendientes se
  retoman solos al volver a abrir).

SKYNET Cloud Drive 0.21.2 — La actualización automática espera a que SKYNET se cierre

- Corrección: en 0.21.0/0.21.1 el instalador se lanzaba a los 8 s fijos; si SKYNET seguía
  cerrándose (desmontando T:), el instalador la encontraba abierta y se cancelaba sin avisar.
  Ahora espera a que el proceso de SKYNET termine de verdad (hasta 2 min) y luego instala.
- Registro de cada actualización en actualizacion.log y actualizacion-instalador.log
  (%LOCALAPPDATA%\SkynetCloudDrive).
- Las preguntas de la app tienen botones "Sí" y "No" (antes "Yes" y "No").
- Esta versión hay que instalarla a mano una vez (la 0.21.0/0.21.1 traen el lanzador viejo).

SKYNET Cloud Drive 0.21.1 — El panel muestra lo que hace el disco T:

- Al copiar a T: o desde T:, la tarjeta Transferencias y la barra "Transferencia actual" dicen
  qué está pasando: "Creando carpeta…", "Subiendo…", "Renombrando…", "Enviando a la papelera…"
  y "Leyendo de T: … · X MB/s" (antes solo se veían las subidas con progreso).
- "Pendientes locales" se actualiza cada 2 s (antes 5 s).

SKYNET Cloud Drive 0.21.0 — Actualizaciones automáticas

- La versión instalada (.exe) busca versiones nuevas en GitHub al abrir y cada 6 horas (también
  con el botón Actualizaciones). Si hay una, pregunta; al aceptar la descarga, verifica su
  huella SHA-256, desmonta T:, se cierra, se instala en silencio y se vuelve a abrir sola.
- No actualiza si hay una subida en curso: avisa y espera a que termine.
- Las versiones las arma GitHub Actions en Windows (SKYNET.exe + instalador + SHA256SUMS.txt) y
  las publica en https://github.com/boomcheladas2-tech/skynet-cloud-drive/releases
- Incluye todo lo de 0.20.1 (sin "error de E/S" al copiar muchos archivos a T:).

Primera vez: instala SKYNET-Setup-0.21.0.exe desde la página de Releases (encima de la 0.20.0).
Desde ahí, las siguientes llegan solas.

SKYNET Cloud Drive 0.20.1 — Sin "error de E/S" al copiar muchos archivos a T:

Diagnóstico (registros del 16-dic, 11:53): al copiar la carpeta de WizTree a T: cada archivo
leía el índice de Telegram por separado (decenas de lecturas a la vez). Telegram respondió
"espera N segundos" (FloodWait) y en ese momento fallaron el renombrado DES → DISEÑO
(error 0x8007045D) y los reintentos de 37 pendientes.

Correcciones:
- Las lecturas del índice se agrupan: si varias operaciones lo piden a la vez, se hace una
  sola lectura y todas la usan (sin perder lo que cada una acaba de escribir).
- Si Telegram pide esperar (hasta 60 s), SKYNET espera y sigue, en vez de fallar.
- Crear, renombrar y borrar en T: esperan hasta 75 s (antes 10) a que Telegram confirme.
- Una pausa de Telegram ya no cuenta como intento fallido de los pendientes ni los retrasa
  horas; se retoman en el siguiente ciclo.

Instalación .exe: descomprime este ZIP, ejecuta instalador\construir.bat y luego
dist\SKYNET-Setup-0.20.1.exe (instala encima; conserva todo).

SKYNET Cloud Drive 0.20.0 — Varias conexiones y versión instalable (.exe)

Actualización (instalación actual con Python): Actualizaciones → seleccionar el ZIP sin extraer.

1) Subidas por varias conexiones
- Los archivos de más de 10 MB se suben por la conexión principal y 4 conexiones extra con
  Telegram a la vez (unas 24 partes de 512 KiB en vuelo). Usan la misma sesión: no se pide
  iniciar sesión otra vez. Si una conexión extra se cae, sus partes siguen por la principal;
  si no se pueden abrir, la subida usa solo la principal, como en 0.19.2.
- Para desactivarlo (diagnóstico): variable de entorno SKYNET_UNA_CONEXION=1.

2) Versión instalable (SKYNET.exe + instalador)
- Carpeta instalador\: SKYNET.spec (PyInstaller), SKYNET.iss (Inno Setup 6) y construir.bat.
- Cómo generarla en Windows:
  a. Descomprime este ZIP en una carpeta propia (por ejemplo Documentos\SKYNET-fuente).
  b. (Opcional, para el instalador) instala Inno Setup 6: https://jrsoftware.org/isdl.php
  c. Doble clic en instalador\construir.bat (la primera vez descarga librerías; tarda).
  d. Resultado: dist\SKYNET\SKYNET.exe y, con Inno Setup, dist\SKYNET-Setup-0.20.0.exe.
- El instalador: solo para tu usuario (sin administrador), acceso directo en el escritorio y el
  menú Inicio, opción "Abrir SKYNET al iniciar Windows", desinstalador, y aviso con enlace si
  falta WinFsp. Pide cerrar SKYNET antes de instalar.
- Usa la misma carpeta de datos (%LOCALAPPDATA%\SkynetCloudDrive): conserva la sesión de
  Telegram, la configuración, Pendientes y la caché.
- La versión .exe se actualiza ejecutando el instalador nuevo (el menú Actualizaciones lo
  indica). La instalación con Python sigue funcionando con ZIP; no uses las dos a la vez.
Validación: 96 pruebas simuladas (Linux). La construcción del .exe y las conexiones extra con
Telegram real no se pudieron probar aquí: requieren Windows y tu cuenta.

SKYNET Cloud Drive 0.19.3 — Logo nuevo

Actualización: Actualizaciones → seleccionar el ZIP sin extraer.
- Logo nuevo (nube con disco) en la ventana, la barra de tareas (ya no aparece el de
  Python), la bandeja junto al reloj y el acceso directo del escritorio (este se actualiza
  una sola vez al abrir; si Windows sigue mostrando el anterior, reinicia el Explorador o el PC).
- El título de la ventana muestra la versión real.

SKYNET Cloud Drive 0.19.2 — Subidas rápidas, cancelables y que se reanudan

Actualización: Actualizaciones → seleccionar el ZIP sin extraer. Instálala cuando no haya
ninguna subida en curso.

- Arranque rápido: la app ya no queda "ocupada" mientras sube pendientes. Primero monta T:
  y luego sube los pendientes en segundo plano (antes una ISO de 8 GB bloqueaba la app y
  el montaje de T: durante horas).
- Subidas más rápidas: el archivo se envía en partes de 512 KiB, 8 a la vez, en lugar de una
  tras otra. Se instala además cryptg (cifrado en C para Telethon). La velocidad final
  depende de tu internet de subida.
- Ya no se copian trozos de 1,9 GB a la carpeta temporal: se leen directo del archivo.
- Centro de transferencias (menú Transferencias o botón "Ver / cancelar"): muestra la subida
  en curso y los pendientes, con "Cancelar subida actual", "Descartar seleccionado",
  "Reintentar ahora" y "Abrir carpeta". Cancelar/descartar borra la copia local y lo que
  alcanzó a subirse a Telegram.
- Reanudar: si un archivo grande se corta (red, cierre de la app, apagado), el siguiente
  intento continúa desde el último trozo de 1,9 GB confirmado (anotado en trozos.json).
- El SHA-256 de un pendiente se calcula una sola vez (antes se recalculaban los 8 GB en
  cada intento).
- Limpieza automática: pendientes vacíos (también los marcados "vacio" por versiones
  anteriores), carpetas de Pendientes incompletas y sin datos, y trozos temporales viejos.
- Windows no entra en suspensión mientras hay una subida (la pantalla sí puede apagarse).
- Al salir con una subida en curso, la app avisa que se retomará al volver a abrirla.
Validación: 90 pruebas simuladas (Linux). Windows/Telegram real pendiente.

SKYNET Cloud Drive 0.19.1 — Subidas que sobreviven a cortes de red

Actualización: Actualizaciones → seleccionar el ZIP sin extraer.
Diagnóstico (registros del 5-dic): la ISO de 8 GB subía bien hasta que el PC perdió la
red a las 10:15 (WinError 64/1231). Telethon se rindió tras 5 intentos y SKYNET nunca
volvió a conectarse; por eso fallaron la subida, los reintentos y la segunda copia.

Correcciones:
- Reconexión automática: si se pierde la conexión con Telegram, la app vuelve a conectar
  sola (cada 30 s) y avisa "Sin conexión… reconectando" / "Conexión restablecida".
- Subidas resistentes: si la red se cae a mitad, se espera hasta 1 hora a que vuelva y se
  repite SOLO el trozo que falló (no los 8 GB). También respeta las esperas que pida
  Telegram (FloodWait) en vez de abortar.
- Un archivo cuya subida falló SIGUE VISIBLE en T: (desde la copia local) y se puede abrir;
  la app lo reintenta desde Pendientes y, al terminar, T: muestra la versión de Telegram.
- Pendientes vacíos (como el intento de las 9:52 con 0.18) se borran solos.
- Menos ruido en disco.log cuando no hay red.

Tus dos copias de la ISO en Pendientes: no hace falta copiarla otra vez. Al actualizar,
la app sube una (puede tardar) y, como la otra es idéntica (mismo SHA-256), la borra sola.

SKYNET Cloud Drive 0.19.0 — Archivos de más de 2 GB

Actualización: Actualizaciones → seleccionar el ZIP sin extraer.
IMPORTANTE: al conectar, 0.19.0 registra el protocolo 5. Otro PC con una versión anterior
quedará en solo lectura hasta actualizarlo (y no vería los archivos grandes).

- Archivos de hasta ~49 GB (antes 2 GB): se suben en trozos de 1900 MiB, cada uno un
  documento del canal, sin Telegram Premium. En T: y en la aplicación se ven como un solo
  archivo. Ejemplo: una ISO de 8 GB = 5 trozos.
- El índice del archivo se publica solo cuando TODOS los trozos están confirmados; si la
  subida falla a mitad, se borran los trozos subidos (no queda basura oculta en el canal)
  y la copia local queda en Pendientes para el reintento automático.
- Abrir desde T: por partes funciona igual: cada bloque se pide al trozo que lo contiene.
- Descargar une los trozos y verifica el SHA-256 del archivo completo.
- Papelera, mover, renombrar, restaurar y "Eliminar definitivamente" tratan el archivo
  como uno solo (al borrar se eliminan todos sus trozos).
- Mientras se sube, cada trozo se prepara en la carpeta temporal de Windows (C:):
  se necesita ~2 GB libres extra además del tamaño del archivo.
Validación: 69 pruebas simuladas (Linux), con trozos pequeños. Windows/Telegram real pendiente.

PRUEBA RECOMENDADA EN WINDOWS
 1. Actualizar; el título debe decir 0.19.0.
 2. Copiar la ISO de 8 GB a T: (o subirla desde la app). La barra de progreso debe avanzar
    hasta el final (puede tardar bastante según tu conexión de subida).
 3. En Telegram, el canal "SKYNET Cloud Drive" debe tener 5 documentos nuevos; en la app,
    un solo archivo "....iso" de 8,1 GB.
 4. Descargarla desde la app a otra carpeta y comparar: clic derecho → Propiedades → mismo tamaño.
 5. Abrirla desde T: (doble clic monta la ISO en Windows): debe abrir sin descargarla completa.
 6. Si algo falla: aplicacion.log y disco.log.

SKYNET Cloud Drive 0.18.4 — Papelera rediseñada

Actualización: Actualizaciones → seleccionar el ZIP sin extraer.
- Barra superior: buscador, filtros con conteo (Todos, Versiones anteriores, Archivos,
  Carpetas) y orden (Más recientes, Nombre, Tamaño).
- Cuadrícula agrupada por fecha (Hoy, Ayer, Esta semana, Anteriores) con miniaturas que
  llenan el cuadro y etiqueta "Versión anterior".
- Panel de detalle a la derecha: vista previa grande, ruta original, tamaño, fecha de
  borrado y caducidad; Restaurar (principal), Guardar una copia…, Eliminar definitivamente.
  Doble clic en un elemento = restaurar.
- Barra inferior con resumen y "Vaciar papelera" aparte, en rojo.
- Miniaturas más nítidas en toda la app: se usa la miniatura más grande que ofrece
  Telegram (las ya guardadas se vuelven a pedir una vez).
Sin cambios de protocolo ni de datos.

SKYNET Cloud Drive 0.18.3 — Corrección: miniaturas y botones de la papelera

Actualización: Actualizaciones → seleccionar el ZIP sin extraer.
- Corregido: con la papelera (u otra ventana) abierta, la aplicación dejaba de procesar sus
  eventos internos. Por eso no aparecían las miniaturas y los botones Restaurar, Eliminar,
  Guardar una copia y Vaciar no respondían (la app seguía "ocupada").
- Nueva prueba automática de este caso (tests/test_controller.py, EventQueueTests).
Nota: una imagen sin miniatura en Telegram y de más de 4 MB muestra el ícono genérico
(no se descarga completa solo para la vista previa).

SKYNET Cloud Drive 0.18.2 — Corrección: papelera y lista de archivos

Actualización: Actualizaciones → seleccionar el ZIP sin extraer.
- Corregido: la papelera no abría. Causa: desde 0.17.0 la función que muestra tamaños
  ("1.2 MB") perdió una marca al reorganizar el código; también podía impedir que se
  dibujara la lista de archivos y la vista previa.
- Nueva prueba automática que recorre todas las pantallas con un Qt simulado
  (tests/test_ui_smoke.py) para detectar este tipo de error antes de entregar.
Sin cambios de protocolo ni de datos.

SKYNET Cloud Drive 0.18.1 — Papelera con miniaturas

Actualización: desde 0.18.0 (o 0.17.0), Actualizaciones → seleccionar el ZIP sin extraer.
- La papelera se muestra en cuadrícula con la miniatura de cada imagen o video, el nombre
  y debajo "Versión anterior" o la fecha en que se borró. Al pasar el mouse se ve la ruta
  completa, el tamaño y la fecha. Las miniaturas cargan en segundo plano y usan la misma
  caché que la vista principal (las ya vistas aparecen al instante).
- Otros tipos (PDF, Word, carpetas…) muestran su ícono.
Sin cambios de protocolo ni de datos.

SKYNET Cloud Drive 0.18.0 — Fase 3: T: como un disco de verdad

Actualización: desde 0.17.0, elegir Actualizaciones y seleccionar el ZIP sin extraer.
IMPORTANTE: al conectar, 0.18.0 registra el protocolo 4 en SKYNET System. Si usas SKYNET
en otro PC con una versión anterior, ese PC quedará en solo lectura hasta actualizarlo.
El índice local se reconstruye una vez (la primera conexión tarda un poco más).

Novedades del disco T:
- Abrir por partes: los archivos abren al instante y se descargan solo los bloques que se
  leen (1 MiB, con lectura anticipada). Se acabaron los errores al abrir archivos grandes.
  Al completarse, el archivo se verifica con su SHA-256 y queda en caché sin volver a
  calcularlo en cada uso.
- Editar y guardar: Word, Excel, Bloc de notas, etc. pueden guardar en T:. Cada guardado
  sube una NUEVA VERSIÓN; la anterior pasa a la papelera como "versión anterior".
- Escritura diferida: un archivo se sube 2 s después de cerrarse. Los temporales de Office
  (~$..., ~WRD..., ~WRL...) se resuelven en el PC y no llegan a Telegram.
- Mover entre carpetas (arrastrar en el Explorador dentro de T:).
- Cambios en vivo: T: y la aplicación muestran cada 30-60 s lo subido o borrado desde otro equipo.
- Una subida larga ya no frena las lecturas de otros archivos (canales separados).
- Fechas y atributos que Windows intenta fijar al copiar se aceptan (antes daban error).

Novedades de la aplicación
- Clic derecho → "Mover a…".
- Papelera: fecha de cada elemento, marca de "versión anterior", "Guardar una copia…",
  "Vaciar papelera" y restaurar carpetas con su contenido.
- Configuración → Papelera: eliminar definitivamente tras 30 o 90 días (por defecto: Nunca).
Pendiente para más adelante: archivos de más de 2 GB (cambio grande de protocolo).
Validación: 60 pruebas simuladas (Linux). Windows/WinFsp/Office/Telegram real pendiente.

PLAN DE PRUEBAS 0.18.0 EN WINDOWS (archivos de prueba, conserva originales)
 1. Actualizar desde 0.17.0; el título debe decir 0.18.0 y pruebas.bat debe dar OK.
 2. Montar T:. Abrir un video o PDF grande (más de 200 MB): debe empezar a abrir
    en pocos segundos, sin error.
 3. Abrir un .docx de prueba en T: con Word, cambiar algo, Guardar y cerrar Word.
    Esperar unos segundos: en la app debe verse una sola copia del documento y, en la
    Papelera, la anterior marcada "versión anterior". Reabrir el .docx: debe tener el cambio.
 4. Igual con un .xlsx en Excel y con un .txt en el Bloc de notas.
 5. Arrastrar un archivo de T:\Carpeta1 a T:\Carpeta2: debe moverse (no copiarse).
 6. Copiar a T: un archivo que ya existe y elegir "Reemplazar": versión nueva + anterior en papelera.
 7. Desmontar T:. En la app: clic derecho → Mover a…; Papelera → Guardar una copia… de
    una versión anterior; restaurar una carpeta con archivos dentro.
 8. Si tienes Telegram en el celular, subir algo con SKYNET desde otro PC (si lo hay)
    y comprobar que aparece solo en menos de 1 minuto.
 9. Cortar internet, guardar un cambio en un .txt de T:, reconectar: debe subirse solo.
10. Si algo falla: aplicacion.log, disco.log e instalacion.log.

0.17.0 — Fase 4: calidad del código

Actualización: desde 0.16.0, elegir Actualizaciones y seleccionar el ZIP sin extraer.
Requisito: tener 0.16.0 instalada (su actualizador es el que acepta carpetas nuevas).

Cambios (sin cambios de funciones, protocolo, sesión ni datos):
- Código organizado en el paquete skynet/ (ver ARQUITECTURA.md). app.py queda como
  punto de entrada pequeño. Los antiguos core.py, storage.py y drive.py sueltos se
  eliminan solos al actualizar.
- Interfaz Tk de recuperación eliminada: Qt (PySide6) es obligatorio. Si faltara,
  SKYNET muestra un aviso y iniciar.bat lo reinstala.
- La lógica (Controller) está separada de la interfaz (QtApp), sin reemplazos globales frágiles.
- Código formateado automáticamente: de líneas de hasta 400+ caracteres con ";" a una
  instrucción por línea. Verificado que el programa resultante es idéntico (mismo AST).
- Revisión automática (ruff) sin errores; configuración en pyproject.toml.
- 42 pruebas (antes 33) en tests/; pruebas.bat las ejecuta en tu PC.

PLAN DE PRUEBAS 0.17.0 EN WINDOWS
 1. Actualizar desde 0.16.0; el título debe decir 0.17.0.
 2. En %LOCALAPPDATA%\SkynetCloudDrive\Program debe existir la carpeta skynet y ya
    no deben estar core.py, storage.py ni drive.py sueltos.
 3. Doble clic en pruebas.bat (en esa carpeta Program): deben pasar todas ("OK").
 4. Repetir del plan 0.16.0 los pasos 3 a 11 (conectar, subir, carpeta, T:, pendientes,
    recargar, abrir, cerrar y volver a abrir).
 5. Configuración → Restaurar versión anterior: debe volver a 0.16.0; luego actualizar
    otra vez a 0.17.0.
 6. Si algo falla: aplicacion.log, disco.log e instalacion.log.

0.16.0 — Fase 1: robustez

Actualización: desde 0.15.4, elegir Actualizaciones y seleccionar el ZIP sin extraer.

Novedades:
- Índice local (indice.sqlite): ya no se relee todo Telegram en cada operación; solo los
  mensajes nuevos. Lectura completa al conectar y con "Recargar archivos" (detecta
  documentos borrados directamente en Telegram). Si el índice se daña, se recrea solo.
- Una sola instancia: abrir SKYNET dos veces muestra un aviso en lugar de duplicar sesión y disco.
- Pendientes con reintento automático (cada 30 s se revisa; espera 1 min, 5 min, 15 min,
  1 h, 6 h entre intentos). Si el archivo ya está en Telegram con el mismo SHA-256 solo se
  limpia la copia local; si el nombre está ocupado por otro contenido se sube como
  "nombre (recuperado N)". Con T: montado solo se reintentan copias de antes del montaje
  o marcadas como fallidas, para no subir un archivo que Windows aún está escribiendo.
- Versión de protocolo: SKYNET System registra el protocolo mínimo (3). Si otro equipo
  exige uno más nuevo, esta versión queda en solo lectura en vez de dañar el índice.
- Registros rotativos: aplicacion.log y disco.log rotan al iniciar al pasar 5 MB (3 copias).
- Actualizador: acepta paquetes con manifest.json y carpetas, necesario para 0.17.0.
Validación: 33 pruebas simuladas (Linux). Windows/WinFsp/Telegram real pendiente.

PLAN DE PRUEBAS EN WINDOWS (usa archivos de prueba, conserva originales)
 1. Actualizar a 0.16.0 desde Actualizaciones; el título debe decir 0.16.0.
 2. Abrir SKYNET otra vez desde el acceso directo: debe aparecer el aviso de "ya está abierto".
 3. Conectar: debe aparecer %LOCALAPPDATA%\SkynetCloudDrive\indice.sqlite.
 4. Pulsar Recargar dos veces: la segunda vez debe ser notablemente más rápida que antes de 0.16.
 5. Subir un TXT pequeño desde la app; subirlo otra vez: debe avisar que se omitió.
 6. Crear carpeta "Prueba016"; crearla otra vez: debe rechazarla.
 7. Montar T:, copiar un TXT a T:\Prueba016 y confirmar que aparece en Telegram.
 8. Pendientes: con T: montado, desconectar internet, copiar otro TXT a T:, esperar el error;
    reconectar y esperar 1–2 minutos: debe subirse solo ("Pendientes: 1 subidos").
 9. Borrar un archivo de prueba directamente en Telegram, pulsar Recargar: debe desaparecer.
10. Abrir desde T: una imagen y un PDF pequeños.
11. Desmontar, cerrar SKYNET desde la bandeja, volver a abrir: debe conectar solo.
12. Si algo falla, envía aplicacion.log, disco.log e instalacion.log.

0.15.4 — Cyber Qt

Actualización: desde 0.15.3, elegir Actualizaciones y seleccionar el ZIP sin extraer.
Incluye la caché persistente y de miniaturas de 0.15.3, más estas correcciones:
- Subir desde la aplicación usa la misma ruta verificada que el disco T:. Ya no se
  crean duplicados (ignora mayúsculas/minúsculas). Si subes varios y alguno ya existe,
  se suben los demás y se informan los omitidos.
- El SHA-256 de archivos grandes al subir ya no congela la conexión con Telegram;
  tamaño remoto confirmado también desde la aplicación.
- Nueva carpeta desde la aplicación: rechaza nombres existentes y carpetas superiores inexistentes.
- Descargas a memorias USB FAT32/exFAT: copia exclusiva si no hay enlaces duros;
  nunca sobrescribe ni deja archivo parcial.
Sin cambios de protocolo ni sesión. Validación simulada en Linux; Windows/WinFsp/Telegram real pendiente.

0.15.2 — Cyber Qt

Actualización: desde 0.15.1, elegir Actualizaciones y seleccionar el ZIP sin extraer.
Cambios: iconografía SVG integrada, miniaturas remotas automáticas (una a la vez, memoria limitada), vista previa, gráfico de actividad medida, barra de estado, controles de vista y orden, diseño refinado. Miniaturas de video solo cuando Telegram las proporciona; imágenes sin miniatura se descargan automáticamente solo hasta 4 MiB y se verifican. No se generan velocidades ni cuotas ficticias. El gráfico refleja callbacks de transferencia registrados, no todo el tráfico de red.
Motor de almacenamiento y disco virtual conservados; solo cambia el identificador de versión del disco.
Qt instalado previamente no necesita volver a descargarse.
Validación: pruebas unitarias de motor/almacenamiento y compatibilidad del paquete con el actualizador 0.15.1; ejecución de Qt y fidelidad visual no verificadas en el entorno de construcción.

SKYNET Cloud Drive 0.14.0 — escritura experimental de archivos nuevos
Actualiza mediante ZIP sin extraer. Base: 0.11.0, conserva permisos uid=-1/gid=-1, lectura y mkdir.
Prueba primero con un TXT pequeño, conserva el original. La copia en Windows se completa localmente; la subida empieza al cerrar el archivo. Confirma el archivo en Telegram antes de desmontar o actualizar. No se garantiza la escritura desde Word/Excel. No se permite reemplazar, eliminar ni mover entre carpetas. Renombrar archivos y carpetas desde T: es experimental; cierra archivos y termina transferencias antes de renombrar. No se modifican documentos físicos de Telegram: el nombre virtual se guarda en el índice. Versiones anteriores no interpretan renombrados; no usarlas tras renombrar. Carpetas con muchos elementos o nombres ambiguos pueden rechazarse. Archivos vacíos y mayores de 2 GB no se publican.
Si la subida falla o se cierra la aplicación, busca la copia en %LOCALAPPDATA%\SkynetCloudDrive\Pendientes\<id>\data y la ruta en ruta.json. No hay reintento automático. Comprueba Telegram antes de volver a subir para evitar duplicados. Una copia parcial puede existir si se interrumpió la escritura local.
SHA-256 local registrado, tamaño remoto comprobado, índice confirmado; la comprobación de hash remoto ocurre al descargar, no al subir. La capacidad mostrada es la del disco local usado para caché. No probado en Windows ni Telegram real.

0.14.0: papelera virtual, sin eliminación física de Telegram. Suprimir en SKYNET con T: desmontado o eliminar desde T: si Windows lo permite. Solo archivos y carpetas vacías explícitas; restaura desde la sección Papelera con T: desmontado. No hay vaciado definitivo ni caducidad. No usar versiones anteriores tras enviar elementos a papelera: no entienden los registros nuevos y pueden mostrarlos otra vez. La capacidad y modo de lectura de archivos existentes se conservan; Windows puede bloquear su eliminación directa. No probado con WinFsp ni Telegram real.

0.14.1: permisos de archivo compatibles con eliminación virtual; edición de contenido existente sigue bloqueada. Lecturas abiertas conservan su caché hasta desmontar. Botón Eliminar en la aplicación con T: desmontado.

0.14.2: borrado definitivo opcional de un archivo individual desde Papelera, con confirmación explícita y T: desmontado. Se solicita a Telegram eliminar el documento y se comprueba el resultado. Los registros históricos del índice permanecen; no es un borrado seguro de todos los metadatos o copias externas. Los documentos borrados directamente desde Telegram ya no reaparecen por registros huérfanos del índice. Pulsa Recargar archivos para actualizar la interfaz; desmonta y vuelve a montar T: para reconstruir su listado con el índice actualizado. No hay sincronización en tiempo real del disco montado, vaciado masivo, eliminación directa ni caducidad automática. No usar versiones anteriores después de operaciones de papelera. Mantén originales de prueba. Validación real en Windows/Telegram pendiente.

0.15.0 Cyber: interfaz renovada sobre Tk/ttk para no introducir dependencias adicionales en la actualización. Vista de cuadrícula paginada (96 elementos por página) o lista, iconos por tipo, buscador por nombre en carpeta actual, panel de detalles, vista previa de imágenes bajo demanda (hasta 20 MiB y 25 megapíxeles, descarga con SHA-256), menú contextual. Indicadores de tamaño lógico del índice activo, estado del proceso y verificación de raíz, caché temporal del montaje y número de directorios pendientes, progreso y velocidad aproximada de la última transferencia que informe progreso. No se promete cuota de Telegram ni velocidades fijas. No incorpora miniaturas automáticas de todos los archivos, previsualización de vídeo, sincronización en tiempo real ni Android. El protocolo y las operaciones del motor de almacenamiento se mantienen; solo se añadió telemetría para la interfaz. No hay cambios de sesión o credenciales. Las restricciones de las versiones anteriores siguen vigentes. Verificado con pruebas simuladas en Linux; WinFsp y Telegram real requieren prueba en Windows.

0.15.1 — Cyber Qt (experimental)
- Nueva interfaz PySide6, motor y protocolo de almacenamiento conservados.
- El instalador intenta instalar Qt en el entorno virtual existente. Si no puede
  descargarlo, arranca la interfaz de recuperación Tk, identificada en el título.
- Para volver temporalmente a la interfaz anterior: desde CMD, en Program,
  set SKYNET_LEGACY_UI=1
  .venv\Scripts\python.exe app.py
- No se verificó el renderizado Qt en el entorno de desarrollo: no dispone de
  PySide6 ni de acceso al repositorio de paquetes. Las pruebas del motor son
  simuladas; Windows/Telegram real requieren validación.
- No hay miniaturas de video, cuotas ficticias ni medición separada de latencia.

0.15.3: cache persistente de disco por SHA-256, verificacion al remontar, limite objetivo 2 GiB de objetos persistentes y 64 MiB de miniaturas Qt. Las copias fijadas por el montaje pueden elevar temporalmente el uso. La primera lectura sigue requiriendo descarga completa verificada. El explorador genera sus propias miniaturas, distintas de Qt. No se modifican Pendientes ni el formato remoto. Las miniaturas Qt sin miniatura remota no descargan imagen completa mientras T: esta activo. Cache local sin cifrado.
