"""Shared storage protocol v2. Legacy captions remain readable.

0.16.0: optional local SQLite message cache (IndexCache). collect() replays the
same messages as before, but only fetches messages newer than the last one seen.
A full reconciliation (to notice messages deleted directly in Telegram) runs on
connect and on "Recargar archivos".
"""

import json, sqlite3, threading, asyncio, logging
from .core import MARK, FOLDER, parse  # noqa: F401 (FOLDER se re-exporta)

SYSTEM_TITLE = "SKYNET System"
RECORD = "SKYNET_INDEX_V2:"
RENAME = "SKYNET_RENAME_V1:"
TRASH = "SKYNET_TRASH_V1:"
PROTOCOL_MARK = "SKYNET_PROTOCOL_V1:"
# Protocol level written by this version:
#   3 = index v2 + rename + trash records
#   4 = 0.18.0: rename across folders (move); replaced versions go to trash
#   5 = 0.19.0: files larger than 2 GB stored in parts (SKYNET_MULTI_V1)
PROTOCOL = 5
MULTI = "SKYNET_MULTI_V1:"
PART_MARK = "SKYNET_PART_V1:"  # texto de cada trozo mientras se sube (no se lista como archivo)


class ProtocolTooNew(RuntimeError):
    pass


def ensure_writable(client):
    """Refuse remote writes when another device requires a newer protocol."""
    required = getattr(client, "skynet_required", 0) or 0
    if required > PROTOCOL:
        raise ProtocolTooNew(
            f"Otro equipo usa una versión más nueva de SKYNET (protocolo {required}). "
            "Actualiza esta instalación antes de modificar archivos; la lectura sigue disponible."
        )


def protocol_record(level=PROTOCOL):
    return PROTOCOL_MARK + json.dumps({"min": int(level)}, separators=(",", ":"))


def protocol_level(text):
    try:
        if not text.startswith(PROTOCOL_MARK):
            return None
        level = json.loads(text[len(PROTOCOL_MARK) :])["min"]
        return level if type(level) is int and level > 0 else None
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def _epoch(date):
    """Fecha de un mensaje de Telegram (datetime) como segundos; 0 si no hay."""
    try:
        return int(date.timestamp()) if date is not None else 0
    except (AttributeError, ValueError, OverflowError, OSError):
        return 0


FLOOD_PATIENCE = 60  # 0.20.1: segundos que una lectura del índice espera si Telegram pide pausa


class IndexCache:
    """Local copy of the relevant Telegram messages (id, text, has_document)."""

    def __init__(self, path):
        self.path = str(path)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        try:
            with self.lock, self.db:
                self.db.execute("PRAGMA journal_mode=WAL")
                cols = [r[1] for r in self.db.execute("PRAGMA table_info(msgs)")]
                if cols and "date" not in cols:  # índice de 0.16/0.17: se reconstruye con fechas
                    self.db.execute("DROP TABLE msgs")
                    self.db.execute("DROP TABLE IF EXISTS synced")
                self.db.execute(
                    "CREATE TABLE IF NOT EXISTS msgs (chan INTEGER NOT NULL, id INTEGER NOT NULL, "
                    "text TEXT NOT NULL, doc INTEGER NOT NULL, date INTEGER NOT NULL DEFAULT 0, "
                    "PRIMARY KEY (chan, id))"
                )
                self.db.execute(
                    "CREATE TABLE IF NOT EXISTS synced (chan INTEGER PRIMARY KEY, full INTEGER NOT NULL)"
                )
                self.db.execute("PRAGMA quick_check").fetchone()
        except Exception:
            self.db.close()  # en Windows el archivo no se puede borrar con la conexión abierta
            raise

    def close(self):
        with self.lock:
            self.db.close()

    def last_id(self, chan):
        with self.lock:
            row = self.db.execute("SELECT MAX(id) FROM msgs WHERE chan=?", (chan,)).fetchone()
        return row[0] or 0

    def has_full(self, chan):
        with self.lock:
            return self.db.execute("SELECT 1 FROM synced WHERE chan=?", (chan,)).fetchone() is not None

    async def sync(self, client, entity, full=False):
        """Trae de Telegram los mensajes nuevos del canal.

        0.20.1: las sincronizaciones de un canal van de a una. Si mientras esperabas turno empezó otra
        (y por tanto ve todo lo que escribiste antes de pedir esta), se usa esa. Así una copia de muchos
        archivos a T: ya no dispara decenas de lecturas del historial a la vez, que Telegram frena con
        FloodWait; y si Telegram pide esperar unos segundos, se espera en lugar de fallar."""
        chan = entity.id
        # 0.21.4: se cuentan las lecturas en vez de comparar relojes (en Windows el reloj avanza a saltos
        # de ~15 ms y una lectura pedida justo después de escribir se daba por hecha sin hacerla)
        lock = self._sync_lock(chan)
        asked = self._started.get(chan, 0)
        async with lock:
            if not full and self._started.get(chan, 0) > asked and self.has_full(chan):
                return  # empezó otra lectura después de que pidieras esta: ya ve tus cambios
            self._started[chan] = self._started.get(chan, 0) + 1
            await self._sync_now(client, entity, chan, full)

    def _sync_lock(self, chan):
        loop = asyncio.get_running_loop()
        locks = self.__dict__.setdefault("_locks", {})
        self.__dict__.setdefault("_started", {})
        key = (id(loop), chan)
        if key not in locks:
            locks[key] = asyncio.Lock()
        return locks[key]

    async def _sync_now(self, client, entity, chan, full):
        if not full and not self.has_full(chan):
            full = True
        waited = 0
        while True:
            rows = []
            kw = {} if full else {"min_id": self.last_id(chan)}
            try:
                async for m in client.iter_messages(entity, **kw):
                    rows.append(
                        (
                            chan,
                            m.id,
                            m.message or "",
                            1 if m.document else 0,
                            _epoch(getattr(m, "date", None)),
                        )
                    )
                break
            except Exception as error:
                seconds = getattr(error, "seconds", None)
                if seconds is None or waited + seconds > FLOOD_PATIENCE:
                    raise
                logging.info("Telegram pide esperar %s s para leer el índice", seconds)
                await asyncio.sleep(seconds + 1)
                waited += seconds + 1
        with self.lock, self.db:
            if full:
                self.db.execute("DELETE FROM msgs WHERE chan=?", (chan,))
                self.db.execute("INSERT OR REPLACE INTO synced VALUES (?,1)", (chan,))
            self.db.executemany("INSERT OR REPLACE INTO msgs VALUES (?,?,?,?,?)", rows)

    def rows(self, chan):
        with self.lock:
            return self.db.execute(
                "SELECT id, text, doc, date FROM msgs WHERE chan=? ORDER BY id", (chan,)
            ).fetchall()

    def forget(self, chan, ids):
        with self.lock, self.db:
            self.db.executemany("DELETE FROM msgs WHERE chan=? AND id=?", [(chan, i) for i in ids])

    def invalidate(self):
        with self.lock, self.db:
            self.db.execute("DELETE FROM msgs")
            self.db.execute("DELETE FROM synced")


def path_of(meta):
    return tuple(meta["folder"] + [meta["name"]])


def folded(path):
    return tuple(x.casefold() for x in path)


def existing_dirs(data):
    """Carpetas existentes (explícitas o implícitas por las rutas de archivos), en minúsculas."""
    dirs = {()}
    for m in data.values():
        folder = folded(m["folder"])
        for j in range(1, len(folder) + 1):
            dirs.add(folder[:j])
        if m["kind"] == "folder":
            dirs.add(folded(path_of(m)))
    return dirs


def rename_plan(data, old, new):
    """Elementos afectados al renombrar o mover (0.18.0) la ruta old a new."""
    from .core import safe_name

    if not old or not new:
        raise ValueError("Ruta vacía")
    for part in (*old, *new):
        safe_name(part)
    a, b = folded(old), folded(new)
    if len(b) > len(a) and b[: len(a)] == a:
        raise ValueError("No se puede mover una carpeta dentro de sí misma")
    if a[:-1] != b[:-1] and b[:-1] not in existing_dirs(data):
        raise FileNotFoundError("La carpeta de destino no existe")
    selected = {i for i, m in data.items() if folded(path_of(m))[: len(a)] == a}
    if not selected:
        raise FileNotFoundError("Origen no disponible")
    exact = [i for i in selected if folded(path_of(data[i])) == a]
    if len(exact) > 1 and any(data[i]["kind"] == "file" for i in exact):
        raise ValueError("Nombre ambiguo")
    if any(data[i]["kind"] == "file" for i in exact) and len(selected) > 1:
        raise ValueError("Origen ambiguo")
    if any(folded(path_of(m))[: len(b)] == b for i, m in data.items() if i not in selected):
        raise FileExistsError("El destino ya existe")
    return sorted(selected)


def apply_rename(data, text, channel_id):
    try:
        r = json.loads(text[len(RENAME) :])
        old = r["old"]
        new = r["new"]
        ids = r["ids"]
        if (
            r["channel"] != channel_id
            or not isinstance(old, list)
            or not isinstance(new, list)
            or not isinstance(ids, list)
            or any(type(i) is not int for i in ids)
        ):
            return
        from .core import safe_name

        if not old or not new:
            return
        if len(new) > len(old) and folded(new)[: len(old)] == folded(old):
            return  # una carpeta no puede quedar dentro de sí misma
        for part in old + new:
            safe_name(part)
        a = folded(old)
        for i in ids:
            if i not in data:
                continue
            m = data[i]
            path = path_of(m)
            if folded(path)[: len(a)] != a:
                continue
            dest = tuple(new) + path[len(a) :]
            data[i] = dict(m, folder=list(dest[:-1]), name=dest[-1])
    except (ValueError, TypeError, KeyError, AttributeError):
        return


def encode(channel_id, message_id, meta):
    return RECORD + json.dumps(
        {"channel": channel_id, "message": message_id, "meta": meta}, ensure_ascii=True, separators=(",", ":")
    )


def encode_multi(channel_id, message_ids, meta):
    return MULTI + json.dumps(
        {"channel": channel_id, "messages": list(message_ids), "meta": meta},
        ensure_ascii=True,
        separators=(",", ":"),
    )


def decode_multi(text, channel_id):
    """(id del primer trozo, meta con "parts") de un archivo grande, o None si el registro no es válido."""
    from .core import part_ranges, MAX_PARTS
    import re

    try:
        if not text.startswith(MULTI):
            return None
        r = json.loads(text[len(MULTI) :])
        ids = r["messages"]
        m = r["meta"]
        if r["channel"] != channel_id or not isinstance(ids, list) or not 2 <= len(ids) <= MAX_PARTS:
            return None
        if any(type(i) is not int or i <= 0 for i in ids) or len(set(ids)) != len(ids):
            return None
        shas = m.get("part_sha")
        validated = parse(MARK + json.dumps({k: v for k, v in m.items() if k != "parts"}), True)
        if not validated or len(part_ranges(validated["size"])) != len(ids):
            return None
        if not isinstance(shas, list) or len(shas) != len(ids):
            return None
        if not all(isinstance(x, str) and re.fullmatch("[0-9a-f]{64}", x) for x in shas):
            return None
        return ids[0], dict(validated, parts=ids)
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def decode(text, channel_id):
    try:
        if not text.startswith(RECORD):
            return None
        r = json.loads(text[len(RECORD) :])
        m = r["meta"]
        i = r["message"]
        if r["channel"] != channel_id or type(i) is not int or i <= 0:
            return None
        validated = parse(MARK + json.dumps(m), True)
        return (i, validated) if validated else None
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def apply_trash(data, trash, text, channel_id, date=0):
    try:
        r = json.loads(text[len(TRASH) :])
        i = r["id"]
        action = r["action"]
        if r["channel"] != channel_id or type(i) is not int or not i:
            return
        if action == "trash" and i in data:
            # 0.18.0: fecha de envío a la papelera y motivo ("version" = versión anterior reemplazada)
            trash[i] = dict(
                data.pop(i), trashed_at=date, reason=r.get("reason") if r.get("reason") == "version" else ""
            )
        elif action == "restore" and i in trash:
            m = trash[i]
            key = folded(path_of(m))
            if any(
                folded(path_of(v))[: len(key)] == key
                or (v["kind"] == "file" and key[: len(path_of(v))] == folded(path_of(v)))
                for v in data.values()
            ):
                return
            restored = dict(trash.pop(i))
            restored.pop("trashed_at", None)
            restored.pop("reason", None)
            data[i] = restored
    except (ValueError, TypeError, KeyError, AttributeError):
        return


def trash_record(channel_id, message_id, action, reason=None):
    r = dict(channel=channel_id, id=message_id, action=action)
    if reason:
        r["reason"] = reason
    return TRASH + json.dumps(r, separators=(",", ":"))


class _Row:
    __slots__ = ("id", "message", "document", "date")

    def __init__(self, i, text, doc, date=0):
        self.id = i
        self.message = text
        self.document = bool(doc)
        self.date = date


async def _messages(client, entity, reverse, cache, full):
    """Yield messages from the local cache (after syncing) or directly from Telegram."""
    if cache is not None and getattr(entity, "id", None) is not None:
        await cache.sync(client, entity, full)
        rows = cache.rows(entity.id)
        for r in rows if reverse else reversed(rows):
            yield _Row(*r)
        return
    kw = {"reverse": True} if reverse else {}
    async for m in client.iter_messages(entity, **kw):
        yield m


async def collect(client, channel, system, include_trash=False, full=False):
    cache = getattr(client, "skynet_index", None)
    data = {}
    trash = {}
    documents = set()
    required = 0
    async for m in _messages(client, channel, False, cache, full):
        if m.document:
            documents.add(m.id)
        meta = parse(m.message or "", bool(m.document))
        if meta:
            data[m.id] = meta
    if system:
        async for m in _messages(client, system, True, cache, full):
            text = m.message or ""
            level = protocol_level(text)
            if level:
                required = max(required, level)
                continue
            if text.startswith(TRASH):
                date = getattr(m, "date", None)
                date = date if isinstance(date, int) else _epoch(date)
                apply_trash(data, trash, text, channel.id, date)
                continue
            if text.startswith(RENAME):
                apply_rename(data, text, channel.id)
                continue
            if text.startswith(MULTI):
                row = decode_multi(text, channel.id)
                if row and all(j in documents for j in row[1]["parts"]) and row[0] not in trash:
                    data[row[0]] = row[1]
                continue
            row = decode(text, channel.id)
            if row and row[0] in documents and row[0] not in trash:
                data[row[0]] = row[1]
            else:
                meta = parse(text, False)
                if meta and meta["kind"] == "folder":
                    data[-m.id] = meta
    try:
        client.skynet_required = required
    except AttributeError:
        pass
    return (data, trash) if include_trash else data


async def purge_file(client, channel, system, message_id):
    """Only explicitly trashed documents can be permanently removed."""
    await purge_files(client, channel, system, [message_id])


async def purge_files(client, channel, system, message_ids):
    """0.18.0: borrado definitivo de varios archivos de la papelera (vaciar papelera)."""
    ids = sorted(set(message_ids))
    if not ids:
        return
    active, trash = await collect(client, channel, system, include_trash=True)
    for message_id in ids:
        if message_id in active or message_id not in trash:
            raise ValueError("El archivo ya no está en la papelera. Recarga antes de continuar.")
        if message_id <= 0 or trash[message_id]["kind"] != "file":
            raise ValueError("Solo se permite el borrado definitivo de archivos individuales.")
    ensure_writable(client)
    # 0.19.0: un archivo grande se borra con todos sus trozos.
    messages = sorted({j for i in ids for j in trash[i].get("parts", [i])})
    for start in range(0, len(messages), 100):
        await client.delete_messages(channel, messages[start : start + 100], revoke=True)
    cache = getattr(client, "skynet_index", None)
    if cache is not None and getattr(channel, "id", None) is not None:
        cache.forget(channel.id, messages)
    active, trash = await collect(client, channel, system, include_trash=True, full=True)
    if any(i in active or i in trash for i in ids):
        raise RuntimeError("Telegram no confirmó el borrado. Comprueba el canal antes de reintentar.")
