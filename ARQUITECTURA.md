# SKYNET Cloud Drive — Arquitectura (0.19.2)

```
app.py              Punto de entrada: registros, instancia única, verifica Qt y abre la interfaz.
updater.py          Instalación, actualizaciones por ZIP (con manifest.json) y restauración.
skynet/
  core.py           Validación de nombres, SHA-256, descarga verificada.
  storage.py        Protocolo en Telegram (índice v2, renombrar, papelera, protocolo mínimo)
                    e índice local SQLite (IndexCache).
  drive.py          Disco T: (WinFsp, proceso aislado): lectura por bloques (Stream), escritura
                    diferida (staged → upload/replace), mover; publicación remota y cola de
                    reintento de Pendientes. Dos canales con el proceso principal: normal y
                    "bulk" (subidas), para que una subida larga no frene las lecturas.
  controller.py     Lógica sin interfaz: conexión, escaneo, subir/descargar, papelera,
                    montaje, actualizaciones. Los diálogos los instala la interfaz.
  ui_qt.py          Interfaz PySide6 (QtApp hereda de Controller).
tests/              Pruebas automáticas (pruebas.bat o: python -m unittest discover -s tests -t .)
```

## Reglas
- La lógica nueva va en `controller.py`, `storage.py` o `drive.py`, con pruebas; `ui_qt.py` solo dibuja y llama.
- Toda escritura remota pasa por `ensure_writable()` (protocolo mínimo).
- Nunca sobrescribir en Telegram ni en disco local sin verificación (SHA-256 / tamaño).
- Cada versión: subir `VERSION` en `skynet/__init__.py` y `version.json` (una prueba lo verifica).

## Datos locales (%LOCALAPPDATA%\SkynetCloudDrive)
`account.session` (sesión Telegram, protégela), `api.json`, `indice.sqlite`, `settings.json`,
`Pendientes\`, `CacheDisco\`, `CacheMiniaturas\`, `Backup\`, registros `*.log`.

## Protocolo en SKYNET System (nivel 5 desde 0.19.0)
- `SKYNET_INDEX_V2:` archivo → mensaje del canal; `SKYNET_RENAME_V1:` renombrar o mover (0.18: entre carpetas);
- `SKYNET_TRASH_V1:` papelera/restaurar (`reason: "version"` = versión anterior reemplazada);
- `SKYNET_PROTOCOL_V1:` versión mínima; versiones con protocolo menor quedan en solo lectura.
- `SKYNET_MULTI_V1:` archivo de más de 2 GB: lista de mensajes (trozos de 1900 MiB) + `part_sha`; el id del primer trozo identifica el archivo. Mientras suben, los trozos llevan `SKYNET_PART_V1:`.

## Subidas (0.19.2)
- `_send_document` registra cada subida (`active_uploads`, `cancel_uploads`) y mantiene Windows despierto
  (`core.keep_awake`). Si la subida viene de Pendientes y se cancela, borra la carpeta.
- Archivos de más de 10 MB: `_upload_range` envía `SaveBigFilePartRequest` de 512 KiB con 8 trabajadores
  sobre el mismo cliente y luego `send_file(InputFileBig)`. Clientes no invocables (pruebas) usan `send_file`.
- Trozos (>2 GB): se leen del archivo original; los confirmados se anotan en `Pendientes/<id>/trozos.json`
  (`{size, sha256, parts: {n: {id, sha}}}`) y se reutilizan si el SHA del trozo coincide y el mensaje existe.
- `ruta.json` guarda `sha256` + `firma` [tamaño, mtime_ns] para no recalcular el SHA en cada intento.
- El reintento de pendientes corre en segundo plano (`Controller.retrying`), después del montaje de T:.
