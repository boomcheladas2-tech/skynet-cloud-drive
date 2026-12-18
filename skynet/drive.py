"""Verified reads, new files, directories and metadata-only renames."""

import sys, os, errno, stat, tempfile, threading, time, asyncio, logging, concurrent.futures, subprocess
from pathlib import Path
from .core import safe_name, FOLDER, MARK, LIMIT, PART, MAX_FILE, part_ranges, digest, rotate_log, keep_awake
from .storage import (
    collect,
    rename_plan,
    RENAME,
    path_of,
    folded,
    ensure_writable,
    ProtocolTooNew,
    trash_record,
    encode_multi,
    PART_MARK,
)
import json, shutil, uuid, random, re, itertools

from . import VERSION


def configure_disk_log(path):
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s [%(process)d] %(levelname)s %(message)s"))
    logger = logging.getLogger("skynet.disk")
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    logger.propagate = False
    return logger, handler


CACHE_LIMIT = 2 * 1024**3


def cache_key(meta):
    h = meta.get("sha256", "")
    return h if len(h) == 64 and all(c in "0123456789abcdef" for c in h) else None


def prune_cache(root, limit=CACHE_LIMIT, keep=None):
    """Only evict verified-cache objects, never staged uploads."""
    entries = []
    for p in root.glob("*.bin"):
        try:
            if not cache_key({"sha256": p.stem}) or not p.is_file():
                continue
            st = p.stat()
            entries.append((st.st_mtime, st.st_size, p))
        except OSError:
            pass
    total = sum(e[1] for e in entries)
    for _, size, p in sorted(entries):
        if total <= limit:
            break
        if p == keep:
            continue
        try:
            p.unlink()
            total -= size
            p.with_suffix(".ok").unlink(missing_ok=True)
        except OSError:
            pass  # Windows may have an active reader.


BLOCK = 1 << 20  # 1 MiB: tamaño de bloque compatible con las descargas parciales de Telegram
READ_AHEAD = 2  # bloques extra pedidos en cada lectura (lectura anticipada)
MAX_RPC_BLOCKS = 8
FLUSH_IDLE = 2.0  # segundos sin escrituras antes de subir un archivo cerrado
SYNC_INTERVAL = 30.0


def verified_marker(path):
    return path.with_suffix(".ok")


def mark_verified(path):
    """Guarda tamaño y fecha del archivo ya verificado, para no recalcular su SHA-256 al reutilizarlo."""
    try:
        st = path.stat()
        verified_marker(path).write_text(json.dumps([st.st_size, st.st_mtime_ns]), encoding="utf-8")
    except OSError:
        pass


def is_marked_verified(path):
    try:
        st = path.stat()
        return json.loads(verified_marker(path).read_text(encoding="utf-8")) == [st.st_size, st.st_mtime_ns]
    except (OSError, ValueError):
        return False


class Stream:
    """Copia local parcial de un archivo remoto, completada por bloques bajo demanda."""

    def __init__(self, i, meta, part, target):
        self.i = i
        self.meta = meta
        self.part = part
        self.target = target
        self.size = meta["size"]
        self.blocks = max(1, -(-self.size // BLOCK))
        self.have = set()
        self.lock = threading.Lock()
        self.complete = False
        self.error = None


class Reader:
    def __init__(self, path=None, stream=None):
        self.path = path
        self.stream = stream
        self.file = None
        self.lock = threading.Lock()

    def read(self, drive, size, offset):
        if self.stream is not None and not self.stream.complete:
            drive.ensure(self.stream, offset, size)
        with self.lock:
            if self.file is None:
                self.file = open(self.path if self.stream is None else self.stream.part, "rb")
            self.file.seek(offset)
            return self.file.read(size)

    def close(self):
        with self.lock:
            if self.file is not None:
                self.file.close()
                self.file = None


class Drive:
    """Sistema de archivos de T: (proceso aislado). 0.18.0: lectura por partes, edición y mover."""

    def __init__(self, app, live=False):
        self.app = app
        self.lock = threading.RLock()
        self.cache = tempfile.TemporaryDirectory(prefix="skynet-drive-", dir=getattr(app, "cache_root", None))
        self.handles = {}
        self.seq = 0
        self.closing = False
        self.created = time.time()
        self.creating = set()
        self.writers = {}
        self.staged = {}
        self.streams = {}
        self.recovery = Path(getattr(app, "recovery_root", Path(self.cache.name) / "pending"))
        self.recovery.mkdir(parents=True, exist_ok=True)
        self.persistent = Path(app.persistent_root) if getattr(app, "persistent_root", None) else None
        if self.persistent:
            self.persistent.mkdir(parents=True, exist_ok=True)
            prune_cache(self.persistent)
        self.nodes = self.build(app.items)
        self.stop = threading.Event()
        if getattr(app, "loop", None) is not None and getattr(app, "client", None) is not None:
            threading.Thread(target=self.flusher, daemon=True).start()
            if live:
                threading.Thread(target=self.syncer, daemon=True).start()

    # ------------------------------------------------------------------ árbol
    @staticmethod
    def build(items):
        nodes = {"/": None}

        def add_dirs(parts):
            for j in range(1, len(parts) + 1):
                nodes.setdefault("/" + "/".join(parts[:j]), None)

        taken = {"/"}
        for i, m in sorted(items.items()):
            parts = m["folder"][:]
            add_dirs(parts)
            if m["kind"] == "folder":
                add_dirs(parts + [m["name"]])
                taken.update(p.casefold() for p in nodes)
                continue
            base = "/" + "/".join(parts + [m["name"]])
            name = base
            n = 0
            taken.update(p.casefold() for p in nodes)
            while name.casefold() in taken:
                n += 1
                name = base + f" ({i}-{n})"
            nodes[name] = (i, dict(m))
            taken.add(name.casefold())
        return nodes

    def add_dirs(self, parts):
        for j in range(1, len(parts) + 1):
            self.nodes.setdefault("/" + "/".join(parts[:j]), None)

    def apply_items(self, items):
        """Cambios en vivo (otro equipo, la app o el celular). Lo que aún está en preparación se conserva."""
        with self.lock:
            nodes = self.build(items)
            for path, entry in list(self.staged.items()):
                if entry["state"] == "failed" and not entry["directory"].exists():
                    self.staged.pop(path)  # la app terminó de subirlo desde Pendientes
                    continue
                if entry.get("replaces") is not None:
                    for p, node in list(nodes.items()):
                        if node is not None and node[0] == entry["replaces"]:
                            nodes.pop(p)
                existing = next((p for p in nodes if p.casefold() == path.casefold()), None)
                if existing is not None and existing != path:
                    nodes.pop(existing)
                parts = path.strip("/").split("/")
                for j in range(1, len(parts)):
                    nodes.setdefault("/" + "/".join(parts[:j]), None)
                nodes[path] = (-1, {"size": 0, "name": parts[-1]})
            self.nodes = nodes

    def resolve(self, path):
        if isinstance(path, bytes):
            path = path.decode("utf-8")
        path = path.replace("\\", "/").rstrip("/") or "/"
        with self.lock:
            if path in self.nodes:
                return path
            for p in self.nodes:
                if p.casefold() == path.casefold():
                    return p
        raise OSError(errno.ENOENT, "No existe")

    @staticmethod
    def split(path):
        if isinstance(path, bytes):
            path = path.decode("utf-8")
        parent, _, name = path.replace("\\", "/").rstrip("/").rpartition("/")
        try:
            safe_name(name)
        except ValueError as e:
            raise OSError(errno.EINVAL, str(e)) from e
        return parent or "/", name

    def find(self, path):
        """Ruta existente con la misma escritura en minúsculas, o None."""
        key = path.casefold()
        return next((p for p in self.nodes if p.casefold() == key), None)

    # ---------------------------------------------------------- atributos/listado
    def getattr(self, path, fh=None):
        path = self.resolve(path)
        node = self.nodes[path]
        t = self.created
        if path in self.staged:
            st = self.staged[path]["file"].stat()
            return dict(
                st_mode=stat.S_IFREG | 0o644,
                st_nlink=1,
                st_size=st.st_size,
                st_ctime=t,
                st_mtime=st.st_mtime,
                st_atime=st.st_mtime,
            )
        return dict(
            st_mode=(stat.S_IFDIR | 0o755) if node is None else (stat.S_IFREG | 0o644),
            st_nlink=2 if node is None else 1,
            st_size=0 if node is None else node[1]["size"],
            st_ctime=t,
            st_mtime=t,
            st_atime=t,
        )

    def access(self, path, mode):
        self.resolve(path)
        return 0

    def readdir(self, path, fh):
        path = self.resolve(path)
        if self.nodes[path] is not None:
            raise OSError(errno.ENOTDIR, "No es carpeta")
        prefix = path.rstrip("/") + "/"
        with self.lock:
            return [".", ".."] + sorted(
                p[len(prefix) :]
                for p in self.nodes
                if p.startswith(prefix) and p != path and "/" not in p[len(prefix) :]
            )

    # ---------------------------------------------------------------- lectura
    def rpc(self, op, *args, timeout=120):
        future = asyncio.run_coroutine_threadsafe(self.app.client.request(op, *args), self.app.loop)
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise

    def stream_for(self, i, m):
        """Copia local verificada (payload.bin) o un Stream que la completa por bloques."""
        key = cache_key(m) or str(i)
        with self.lock:
            dest = Path(self.cache.name) / key
            dest.mkdir(exist_ok=True)
            target = dest / "payload.bin"
            if target.exists():
                return target, None
            shared = self.persistent / (key + ".bin") if self.persistent and cache_key(m) else None
            if shared is not None and shared.exists():
                try:
                    if shared.stat().st_size == m["size"] and is_marked_verified(shared):
                        os.link(shared, target)
                        os.utime(shared, None)
                        mark_verified(shared)
                        return target, None
                except OSError:
                    if target.exists():
                        return target, None
            stream = self.streams.get(key)
            if stream is None:
                part = dest / "parcial.bin"
                with open(part, "wb") as f:
                    f.truncate(m["size"])
                stream = self.streams[key] = Stream(i, dict(m), part, target)
            return target, stream

    def ensure(self, stream, offset, size):
        """Descarga (si falta) el rango pedido más una lectura anticipada."""
        if stream.error is not None:
            raise OSError(errno.EIO, "Descarga fallida")
        if size <= 0 or offset >= stream.size:
            return
        first = offset // BLOCK
        last = min(stream.blocks - 1, (offset + size - 1) // BLOCK)
        with stream.lock:
            while True:
                missing = [b for b in range(first, last + 1) if b not in stream.have]
                if not missing:
                    break
                start = missing[0]
                end = min(stream.blocks - 1, max(last, start) + READ_AHEAD, start + MAX_RPC_BLOCKS - 1)
                count = 1
                while start + count <= end and start + count not in stream.have:
                    count += 1
                try:
                    self.rpc("blocks", stream.i, start * BLOCK, count, str(stream.part), timeout=180)
                except Exception as e:
                    logging.exception("Bloques %s-%s del archivo %s", start, start + count - 1, stream.i)
                    raise OSError(errno.EIO, "Descarga parcial fallida") from e
                stream.have.update(range(start, start + count))
            if len(stream.have) == stream.blocks and not stream.complete:
                threading.Thread(target=self.finish_stream, args=(stream,), daemon=True).start()

    def finish_stream(self, stream):
        """Verifica el archivo completo (SHA-256) y lo pasa a la caché verificada."""
        with stream.lock:
            if stream.complete:
                return
            expected = stream.meta.get("sha256")
            try:
                if stream.part.stat().st_size != stream.size or (
                    expected and digest(stream.part) != expected
                ):
                    stream.error = "hash"
                    logging.error("Archivo %s: contenido descargado no coincide con su SHA-256", stream.i)
                    return
                if not stream.target.exists():
                    os.link(stream.part, stream.target)
                stream.complete = True
            except OSError:
                logging.exception("No se pudo completar la caché del archivo %s", stream.i)
                return
        key = cache_key(stream.meta)
        if self.persistent and key:
            shared = self.persistent / (key + ".bin")
            try:
                if not shared.exists():
                    os.link(stream.target, shared)
                mark_verified(shared)
                prune_cache(self.persistent, CACHE_LIMIT, shared)
            except OSError:
                logging.info("Cache persistente no disponible")

    def full_local(self, i, m):
        """Archivo remoto completo y verificado en disco (necesario para editarlo)."""
        target, stream = self.stream_for(i, m)
        if stream is None:
            return target
        self.ensure(stream, 0, stream.size)
        self.finish_stream(stream)
        if not stream.complete:
            raise OSError(errno.EIO, "No se pudo verificar el archivo")
        return stream.target

    def open(self, path, flags):
        if self.closing:
            raise OSError(errno.EIO, "Disco cerrándose")
        writing = flags & (os.O_WRONLY | os.O_RDWR | os.O_TRUNC | getattr(os, "O_APPEND", 0))
        if writing and not flags & os.O_TRUNC:
            with self.lock:
                resolved = self.resolve(path)
                node = self.nodes[resolved]
                need = node if node is not None and node[0] > 0 and resolved not in self.staged else None
            if need is not None:
                self.full_local(*need)  # descarga completa para editar, sin bloquear el resto de T:
        with self.lock:
            resolved = self.resolve(path)
            node = self.nodes[resolved]
            if node is None:
                raise OSError(errno.EISDIR, "Carpeta")
            if writing:
                return self.open_for_write(resolved, node, bool(flags & os.O_TRUNC))
            if resolved in self.staged:
                self.seq += 1
                self.handles[self.seq] = Reader(path=self.staged[resolved]["file"])
                return self.seq
        i, m = node
        target, stream = self.stream_for(i, m)
        with self.lock:
            self.seq += 1
            self.handles[self.seq] = Reader(path=target) if stream is None else Reader(stream=stream)
            return self.seq

    def read(self, path, size, offset, fh):
        with self.lock:
            handle = self.handles[fh]
        if isinstance(handle, Reader):
            return handle.read(self, size, offset)
        with self.lock:  # archivo en preparación abierto para escritura
            handle.seek(offset)
            return handle.read(size)

    # --------------------------------------------------------------- escritura
    def new_staging(self, path, replaces=None, previous=None):
        directory = self.recovery / uuid.uuid4().hex
        (directory / "data").mkdir(parents=True)
        target = directory / "data" / path.rsplit("/", 1)[-1]
        entry = {
            "file": target,
            "directory": directory,
            "replaces": replaces,
            "previous": previous,
            "state": "writing",
            "open": 0,
            "since": time.monotonic(),
        }
        self.write_route(path, entry)
        return entry

    @staticmethod
    def write_route(path, entry):
        info = {"path": path}
        if entry.get("replaces") is not None:
            info["reemplaza"] = entry["replaces"]
        tmp = entry["directory"] / "ruta.tmp"
        tmp.write_text(json.dumps(info), encoding="utf-8")
        os.replace(tmp, entry["directory"] / "ruta.json")

    def open_for_write(self, path, node, truncate):
        """Se llama con self.lock tomado."""
        entry = self.staged.get(path)
        if entry is not None:
            if entry["state"] == "uploading":
                raise OSError(errno.EBUSY, "Subida en curso; reintenta en unos segundos")
            f = open(entry["file"], "r+b", buffering=0)
            if truncate:
                f.truncate(0)
        else:
            i, m = node
            source = None if truncate else self.full_local(i, m)
            entry = self.new_staging(path, replaces=i, previous=(path, node))
            if source is not None:
                shutil.copyfile(source, entry["file"])
            else:
                entry["file"].touch()
            f = open(entry["file"], "r+b", buffering=0)
            self.staged[path] = entry
            self.nodes[path] = (-1, {"size": 0, "name": path.rsplit("/", 1)[-1]})
        entry["state"] = "writing"
        entry["open"] += 1
        self.seq += 1
        self.writers[self.seq] = path
        self.handles[self.seq] = f
        return self.seq

    def create(self, path, mode, fi=None):
        if self.closing:
            raise OSError(errno.EIO, "Disco cerrándose")
        parent, name = self.split(path)
        with self.lock:
            parent = self.resolve(parent)
            if self.nodes[parent] is not None:
                raise OSError(errno.ENOTDIR, "No es carpeta")
            path = parent.rstrip("/") + "/" + name
            existing = self.find(path)
            if existing is not None:
                if self.nodes[existing] is None:
                    raise OSError(errno.EISDIR, "Carpeta")
                return self.open_for_write(existing, self.nodes[existing], True)
            entry = self.new_staging(path)
            entry["file"].touch()
            self.staged[path] = entry
            self.nodes[path] = (-1, {"size": 0, "name": name})
            entry["open"] = 1
            self.seq += 1
            self.writers[self.seq] = path
            self.handles[self.seq] = open(entry["file"], "r+b", buffering=0)
            return self.seq

    def write(self, path, data, offset, fh):
        with self.lock:
            if fh not in self.writers:
                raise OSError(errno.EBADF, "Abierto solo para lectura")
            if offset < 0 or offset + len(data) > MAX_FILE:
                raise OSError(errno.EFBIG, "Archivo demasiado grande (máximo ~49 GB)")
            f = self.handles[fh]
            f.seek(offset)
            return f.write(data)

    def flush(self, path, fh):
        with self.lock:
            if fh in self.writers:
                os.fsync(self.handles[fh].fileno())
        return 0

    def fsync(self, path, datasync, fh):
        return self.flush(path, fh)

    def truncate(self, path, length, fh=None):
        if not 0 <= length <= MAX_FILE:
            raise OSError(errno.EFBIG, "Archivo demasiado grande (máximo ~49 GB)")
        with self.lock:
            if fh in self.writers:
                self.handles[fh].truncate(length)
                return 0
            resolved = self.resolve(path)
            node = self.nodes[resolved]
            if node is None:
                raise OSError(errno.EISDIR, "Carpeta")
            fh = self.open_for_write(resolved, node, length == 0)
            try:
                self.handles[fh].truncate(length)
            finally:
                self.release(resolved, fh)
        return 0

    def release(self, path, fh):
        with self.lock:
            handle = self.handles.pop(fh)
            if fh not in self.writers:
                handle.close()
                return 0
            path = self.writers.pop(fh)
            try:
                os.fsync(handle.fileno())
            finally:
                handle.close()
            entry = self.staged.get(path)
            if entry is not None:
                entry["open"] = max(0, entry["open"] - 1)
                if entry["open"] == 0:
                    entry["state"] = "ready"
                    entry["since"] = time.monotonic()
        return 0

    def flusher(self):
        """Sube los archivos cerrados tras FLUSH_IDLE segundos sin cambios (escritura diferida)."""
        while not self.stop.wait(0.5):
            try:
                self.flush_ready()
            except Exception:
                logging.exception("Escritura diferida")

    def flush_ready(self, idle=FLUSH_IDLE):
        now = time.monotonic()
        with self.lock:
            # 0.19.2: subida fallida que el usuario descartó desde la app: deja de mostrarse en T:
            for p in [
                p for p, e in self.staged.items() if e["state"] == "failed" and not e["directory"].exists()
            ]:
                self.staged.pop(p)
                self.nodes.pop(p, None)
            ready = [
                (p, e) for p, e in self.staged.items() if e["state"] == "ready" and now - e["since"] >= idle
            ]
            for _, e in ready:
                e["state"] = "uploading"
        for path, entry in ready:
            if entry["replaces"] is not None:
                coro = self.app.client.request("replace", path, str(entry["file"]), entry["replaces"])
            else:
                coro = self.app.client.request("upload", path, str(entry["file"]))
            future = asyncio.run_coroutine_threadsafe(coro, self.app.loop)
            future.add_done_callback(lambda f, p=path, e=entry: self.uploaded(p, e, f))

    def uploaded(self, path, entry, future):
        try:
            i, m = future.result()
        except Exception:
            if not entry["directory"].exists():
                # 0.19.2: el usuario canceló la subida; la copia local ya se borró
                logging.info("Subida cancelada: %s", path)
                with self.lock:
                    if self.staged.get(path) is entry:
                        self.staged.pop(path)
                        self.nodes.pop(path, None)
                return
            logging.exception("Subida no confirmada; copia local: %s", entry["directory"])
            mark_failed(entry["directory"])
            # 0.19.1: el archivo sigue visible en T: (desde la copia local) mientras la app lo reintenta.
            with self.lock:
                if self.staged.get(path) is entry:
                    entry["state"] = "failed"
            return
        with self.lock:
            if self.staged.get(path) is entry:
                self.staged.pop(path)
                self.nodes[path] = (i, m)
        shutil.rmtree(entry["directory"], ignore_errors=True)

    def drop_staged(self, path):
        """Descarta localmente un archivo en preparación (con self.lock tomado)."""
        entry = self.staged.pop(path)
        self.nodes.pop(path, None)
        shutil.rmtree(entry["directory"], ignore_errors=True)
        return entry

    # ----------------------------------------------------------- carpetas/mover
    def mkdir(self, path, mode):
        if self.closing:
            raise OSError(errno.EIO, "Disco cerrándose")
        parent, name = self.split(path)
        with self.lock:
            parent = self.resolve(parent)
            if self.nodes[parent] is not None:
                raise OSError(errno.ENOTDIR, "No es carpeta")
            path = parent.rstrip("/") + "/" + name
            key = path.casefold()
            if key in self.creating or self.find(path) is not None:
                raise OSError(errno.EEXIST, "Ya existe")
            self.creating.add(key)
        try:
            self.rpc("mkdir", path, timeout=METADATA_TIMEOUT + 3)
            with self.lock:
                self.nodes[path] = None
            return 0
        except Exception as e:
            logging.exception("Creación de carpeta no confirmada: %s", path)
            raise OSError(errno.EIO, "Carpeta no confirmada; recarga y verifica Telegram") from e
        finally:
            with self.lock:
                self.creating.discard(key)

    def rename(self, old, new):
        if self.closing:
            raise OSError(errno.EIO, "Disco cerrándose")
        parent, name = self.split(new)
        with self.lock:
            old = self.resolve(old)
            if old == "/":
                raise OSError(errno.EACCES, "No se puede renombrar raíz")
            parent = self.resolve(parent)
            if self.nodes[parent] is not None:
                raise OSError(errno.ENOTDIR, "No es carpeta")
            new = parent.rstrip("/") + "/" + name
            if new == old:
                return 0
            if new.casefold().startswith(old.casefold() + "/"):
                raise OSError(errno.EINVAL, "No se puede mover una carpeta dentro de sí misma")
            affected = {p: v for p, v in self.nodes.items() if p == old or p.startswith(old + "/")}
            staged_inside = [p for p in affected if p in self.staged]
            if any(self.staged[p]["state"] == "uploading" for p in staged_inside):
                raise OSError(errno.EBUSY, "Subida en curso; reintenta en unos segundos")
            if staged_inside and len(affected) > 1:
                raise OSError(errno.EBUSY, "Hay archivos de esta carpeta preparándose para subir")
            target = next(
                (p for p in self.nodes if p.casefold() == new.casefold() and p not in affected), None
            )
            replaced = None
            if target is not None:
                if self.nodes[target] is None or affected[old] is None:
                    raise OSError(errno.EEXIST, "Ya existe")
                if target in self.staged:
                    if self.staged[target]["state"] == "uploading" or self.staged[target]["open"]:
                        raise OSError(errno.EBUSY, "El destino se está guardando")
                    dropped = self.drop_staged(target)
                    replaced = dropped["replaces"]
                    target_previous = dropped.get("previous")
                else:
                    replaced = self.nodes[target][0]
                    target_previous = (target, self.nodes[target])
            if old in self.staged:
                # Archivo todavía local (p. ej. el temporal que Word renombra al guardar): cambio solo local.
                entry = self.staged.pop(old)
                self.nodes.pop(old)
                if entry.get("previous") and entry["replaces"] is not None:
                    old_path, node = entry["previous"]
                    if self.find(old_path) is None:
                        self.nodes[old_path] = node  # la versión remota sigue en su sitio
                entry["replaces"] = replaced
                entry["previous"] = target_previous if target is not None else None
                if target is not None:
                    self.nodes.pop(target, None)
                self.write_route(new, entry)
                self.staged[new] = entry
                self.nodes[new] = (-1, {"size": 0, "name": name})
                if entry["state"] == "ready":
                    entry["since"] = time.monotonic()
                return 0
            for p, node in affected.items():
                if node is not None and tuple(p.strip("/").split("/")) != path_of(node[1]):
                    raise OSError(errno.EINVAL, "Nombre remoto ambiguo")
        # Operaciones remotas fuera del bloqueo (pueden tardar unos segundos).
        try:
            if target is not None and replaced is not None and target not in self.staged:
                if self.find(target) is not None:
                    self.rpc("trash", target, False, timeout=METADATA_TIMEOUT + 3)
                    with self.lock:
                        self.nodes.pop(target, None)
            self.rpc("rename", old, new, timeout=METADATA_TIMEOUT + 3)
        except Exception as e:
            logging.exception("Renombrado/movimiento no confirmado: %s -> %s", old, new)
            raise OSError(errno.EIO, "Cambio no confirmado; vuelve a montar para verificar") from e
        with self.lock:
            for p in affected:
                self.nodes.pop(p, None)
            for p, node in affected.items():
                dest = new + p[len(old) :]
                if node is not None:
                    i, m = node
                    parts = dest.strip("/").split("/")
                    node = (i, dict(m, folder=parts[:-1], name=parts[-1]))
                self.nodes[dest] = node
        return 0

    def remove(self, path, folder=False):
        if self.closing:
            raise OSError(errno.EIO, "Disco cerrándose")
        with self.lock:
            path = self.resolve(path)
            if path == "/":
                raise OSError(errno.EACCES, "Raíz protegida")
            node = self.nodes[path]
            if folder != (node is None):
                raise OSError(errno.ENOTDIR if folder else errno.EISDIR, "Tipo incorrecto")
            if folder and any(p.startswith(path + "/") for p in self.nodes):
                raise OSError(errno.ENOTEMPTY, "Solo carpetas vacías")
            replaced = None
            if path in self.staged:
                entry = self.staged[path]
                if entry["state"] == "uploading" or entry["open"]:
                    raise OSError(errno.EBUSY, "Archivo en uso o subiendo")
                replaced = self.drop_staged(path)["replaces"]
                if replaced is None:
                    return 0  # nunca llegó a Telegram (p. ej. archivos ~$ de Office)
            elif node is not None and tuple(path.strip("/").split("/")) != path_of(node[1]):
                raise OSError(errno.EINVAL, "Nombre remoto ambiguo")
        try:
            self.rpc("trash", path, folder, timeout=METADATA_TIMEOUT + 3)
        except Exception as e:
            logging.exception("Papelera no confirmada")
            raise OSError(errno.EIO, "Operación no confirmada; vuelve a montar") from e
        with self.lock:
            self.nodes.pop(path, None)
        return 0

    def unlink(self, path):
        return self.remove(path)

    def rmdir(self, path):
        return self.remove(path, True)

    def statfs(self, path):
        usage = shutil.disk_usage(self.cache.name)
        return dict(
            f_bsize=4096,
            f_frsize=4096,
            f_blocks=usage.total // 4096,
            f_bfree=usage.free // 4096,
            f_bavail=usage.free // 4096,
            f_files=len(self.nodes),
            f_ffree=0,
        )

    def syncer(self):
        while not self.stop.wait(SYNC_INTERVAL):
            try:
                self.apply_items(self.rpc("items", timeout=60))
            except Exception:
                logging.info("Sincronización en vivo no disponible ahora")

    def close(self):
        self.stop.set()
        self.closing = True
        for f in self.handles.values():
            try:
                f.close()
            except OSError:
                pass
        self.cache.cleanup()


def mount(app):
    import refuse._refactor as refactor

    refactor.sys = sys
    import refuse.high as high

    if not hasattr(high, "sys"):
        high.sys = sys
    FUSE, Operations, FuseOSError = high.FUSE, high.Operations, high.FuseOSError
    drive = Drive(app, live=True)

    class Adapter(Operations):
        pass

    counts = {}
    count_lock = threading.Lock()

    def wrap(name):
        def call(self, *args):
            with count_lock:
                counts[name] = counts.get(name, 0) + 1
                trace = counts[name] <= 12
            if trace:
                logging.info("FUSE %s path=%r", name, args[0] if args else None)
            try:
                result = getattr(drive, name)(*args)
                if trace:
                    logging.info("FUSE %s OK", name)
                return result
            except OSError as e:
                if trace:
                    logging.info("FUSE %s errno=%s", name, e.errno)
                if e.errno not in (errno.ENOENT, errno.EAGAIN, errno.EROFS, errno.ENOTDIR, errno.EISDIR):
                    logging.exception("FUSE %s: error %s", name, e.errno)
                raise FuseOSError(e.errno or errno.EIO)
            except Exception:
                logging.exception("FUSE callback inesperado: %s", name)
                raise FuseOSError(errno.EIO)

        return call

    for name in (
        "getattr",
        "readdir",
        "open",
        "read",
        "release",
        "statfs",
        "access",
        "mkdir",
        "create",
        "write",
        "flush",
        "fsync",
        "truncate",
        "rename",
        "unlink",
        "rmdir",
    ):
        setattr(Adapter, name, wrap(name))

    def deny(self, *args):
        raise FuseOSError(errno.EROFS)

    def ignore(self, *args):
        return 0  # fechas y atributos no se guardan en Telegram; aceptarlos evita errores al copiar

    for name in ("setxattr", "removexattr"):
        setattr(Adapter, name, deny)
    for name in ("chmod", "chown", "utimens"):
        setattr(Adapter, name, ignore)
    logging.info("Montando T: con propietario del usuario actual (uid=-1, gid=-1)")
    try:
        FUSE(Adapter(), "T:", foreground=True, nothreads=False, uid=-1, gid=-1)
    finally:
        drive.close()


# 0.20.1: crear, renombrar o borrar en T: espera hasta 75 s (antes 10): si Telegram pide una pausa
# (FloodWait) al leer el índice, se espera en lugar de mostrar "error del dispositivo de E/S".
METADATA_TIMEOUT = 75
BULK_OPS = ("upload", "replace")  # 0.18.0: canal aparte para que una subida larga no frene las lecturas


def _child(items, pipe, logpath, cache_root, recovery_root, persistent_root, bulk=None):
    import logging, faulthandler
    from types import SimpleNamespace

    with open(logpath, "a", encoding="utf-8", buffering=1) as log:
        sys.stdout = sys.stderr = log
        faulthandler.enable(file=log)
        logging.basicConfig(
            stream=log,
            level=logging.INFO,
            format="%(asctime)s [%(process)d] %(levelname)s %(message)s",
            force=True,
        )
        logging.info("SKYNET %s: inicio del proceso de montaje (lectura por partes, edición, mover)", VERSION)
        loop = asyncio.new_event_loop()
        threading.Thread(target=loop.run_forever, daemon=True).start()
        rpc_lock = asyncio.Lock()
        bulk_lock = asyncio.Lock()

        class RemoteClient:
            async def get_messages(self, channel, ids):
                return ids

            async def request(self, op, *args):
                conn, lock = (bulk, bulk_lock) if bulk is not None and op in BULK_OPS else (pipe, rpc_lock)

                def request():
                    conn.send((op, args))
                    ok, detail = conn.recv()
                    if not ok:
                        raise RuntimeError(detail)
                    return detail

                async with lock:
                    return await asyncio.to_thread(request)

            async def download_media(self, msg, file, progress_callback=None):
                return await self.request("download", msg, file)

        try:
            mount(
                SimpleNamespace(
                    items=items,
                    client=RemoteClient(),
                    channel=None,
                    loop=loop,
                    cache_root=cache_root,
                    recovery_root=recovery_root,
                    persistent_root=persistent_root,
                )
            )
        except BaseException:
            logging.exception("Fallo de montaje")
            raise
        finally:
            logging.info("SKYNET %s: final del proceso de montaje", VERSION)
            pipe.close()
            if bulk is not None:
                bulk.close()
            loop.call_soon_threadsafe(loop.stop)


class MountHandle:
    def __init__(self, proc, thread, stopping):
        self.proc = proc
        self.thread = thread
        self.stopping = stopping

    def is_alive(self):
        return self.proc.is_alive() or self.thread.is_alive()

    def stop(self):
        # A folder RPC interrupted here may already have committed remotely; next mount refreshes index.
        self.stopping.set()
        if self.proc.is_alive():
            self.proc.terminate()


async def publish_folder(client, channel, system, path):
    parts = path.strip("/").split("/")
    for part in parts:
        safe_name(part)
    text = FOLDER + json.dumps(parts, ensure_ascii=True)
    if len(text) > 4000:
        raise ValueError("Ruta demasiado larga")
    existing = await collect(client, channel, system)
    ensure_writable(client)
    key = tuple(x.casefold() for x in parts)
    dirs = {()}
    for m in existing.values():
        folder = tuple(x.casefold() for x in m["folder"])
        full = folder + (m["name"].casefold(),)
        if full == key:
            if m["kind"] == "folder":
                return  # idempotent recovery after uncertain commit
            raise FileExistsError("Existe un archivo con ese nombre")
        for j in range(1, len(folder) + 1):
            dirs.add(folder[:j])
        if m["kind"] == "folder":
            dirs.add(full)
    if key in dirs:
        return
    if key[:-1] not in dirs:
        raise FileNotFoundError("Carpeta superior no disponible")
    await client.send_message(system, text, parse_mode=None)


# ------------------------------------------------------------------ 0.22.0: subir archivos y carpetas
def plan_upload(paths, folder):
    """Qué subir: carpetas (de padre a hijo) y archivos con su ruta en la nube, más los omitidos.

    paths son archivos o carpetas del PC; folder, la carpeta de la nube donde se sueltan."""
    folders, files, skipped = [], [], []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            base = list(folder) + [p.name]
            folders.append(base)
            for root, dirs, names in os.walk(p):
                dirs.sort(key=str.casefold)
                rel = list(Path(root).relative_to(p).parts)
                for d in dirs:
                    folders.append(base + rel + [d])
                for n in sorted(names, key=str.casefold):
                    files.append((Path(root) / n, base + rel + [n]))
        elif p.is_file():
            files.append((p, list(folder) + [p.name]))
        else:
            skipped.append((str(p), "no se encontró"))
    good_folders = []
    for parts in folders:
        try:
            for x in parts:
                safe_name(x)
            good_folders.append(parts)
        except ValueError:
            skipped.append(("/".join(parts), "nombre de carpeta no válido"))
    good_files = []
    for f, parts in files:
        try:
            for x in parts:
                safe_name(x)
            size = f.stat().st_size
        except (ValueError, OSError):
            skipped.append((str(f), "nombre no válido o sin acceso"))
            continue
        if size == 0:
            skipped.append((str(f), "archivo vacío"))
        elif size > MAX_FILE:
            skipped.append((str(f), "más de ~49 GB"))
        else:
            good_files.append((f, parts))
    return good_folders, good_files, skipped


async def upload_tree(client, channel, system, folders, files, progress=None, on_item=None, cancelled=None):
    """Crea las carpetas que falten y sube los archivos, leyendo el índice de Telegram una sola vez.

    Lo que ya existe en la nube se salta, así que repetir la misma subida continúa donde quedó."""
    cancelled = cancelled or (lambda: False)
    result = {"subidos": 0, "ya_estaban": 0, "carpetas": 0, "fallidos": 0}
    index = await collect(client, channel, system)
    ensure_writable(client)
    dirs = {()}
    for m in index.values():
        f = tuple(x.casefold() for x in m["folder"])
        for j in range(1, len(f) + 1):
            dirs.add(f[:j])
        if m["kind"] == "folder":
            dirs.add(f + (m["name"].casefold(),))
    for parts in folders:
        if cancelled():
            raise UploadCancelled()
        key = tuple(x.casefold() for x in parts)
        if key in dirs:
            continue
        if key[:-1] not in dirs:
            result["fallidos"] += 1
            continue
        text = FOLDER + json.dumps(parts, ensure_ascii=True)
        await _pace()
        await _resilient(
            client,
            "Carpeta " + "/".join(parts),
            lambda text=text: client.send_message(system, text, parse_mode=None),
        )
        _pace_ok()
        dirs.add(key)
        result["carpetas"] += 1
    for n, (local, parts) in enumerate(files, 1):
        if cancelled():
            raise UploadCancelled()
        if on_item:
            on_item(n, len(files), "/".join(parts))
        try:
            i, m = await publish_file(
                client, channel, system, "/" + "/".join(parts), local, progress, known=index
            )
            index[i] = m
            result["subidos"] += 1
        except FileExistsError:
            result["ya_estaban"] += 1
        except (UploadCancelled, ProtocolTooNew):
            raise
        except Exception:
            logging.exception("No se pudo subir %s", local)
            result["fallidos"] += 1
    return result


async def publish_rename(client, channel, system, old, new):
    old = old.strip("/").split("/")
    new = new.strip("/").split("/")
    data = await collect(client, channel, system)
    ensure_writable(client)
    ids = rename_plan(data, old, new)
    text = RENAME + json.dumps(
        dict(channel=channel.id, old=old, new=new, ids=ids), ensure_ascii=True, separators=(",", ":")
    )
    if len(text) > 4000:
        raise ValueError("Demasiados elementos para renombrar en una sola operación")
    await client.send_message(system, text, parse_mode=None)


async def publish_trash(client, channel, system, path=None, folder=False, restore_id=None):
    data, trash = await collect(client, channel, system, include_trash=True)
    ensure_writable(client)
    if restore_id is not None:
        if restore_id not in trash:
            raise FileNotFoundError("Elemento no disponible en papelera")
        i = restore_id
        m = trash[i]
        key = folded(path_of(m))
        if any(
            folded(path_of(v))[: len(key)] == key
            or (v["kind"] == "file" and key[: len(path_of(v))] == folded(path_of(v)))
            for v in data.values()
        ):
            raise FileExistsError("La ruta original está ocupada")
        action = "restore"
    else:
        parts = path.strip("/").split("/")
        for part in parts:
            safe_name(part)
        key = folded(parts)
        matches = [i for i, m in data.items() if folded(path_of(m)) == key]
        if len(matches) != 1:
            raise ValueError("Origen ausente o ambiguo")
        i = matches[0]
        if folder != (data[i]["kind"] == "folder"):
            raise ValueError("Tipo incorrecto")
        if any(j != i and folded(path_of(m))[: len(key)] == key for j, m in data.items()):
            raise ValueError("Carpeta no vacía o ruta ambigua")
        action = "trash"
    await client.send_message(system, trash_record(channel.id, i, action), parse_mode=None)
    active, deleted = await collect(client, channel, system, include_trash=True)
    if i not in (deleted if action == "trash" else active):
        raise RuntimeError("Cambio no confirmado en índice")


class UploadCancelled(Exception):
    """0.19.2: el usuario canceló la subida."""


_uploads_lock = threading.Lock()
_uploads = {}  # token -> {"name", "directory", "cancel"}
_upload_seq = itertools.count(1)


def _begin_upload(name, directory):
    token = next(_upload_seq)
    with _uploads_lock:
        _uploads[token] = {"name": name, "directory": str(directory) if directory else None, "cancel": False}
    return token


def _end_upload(token):
    with _uploads_lock:
        _uploads.pop(token, None)


def _is_cancelled(token):
    with _uploads_lock:
        u = _uploads.get(token)
        return bool(u and u["cancel"])


def active_uploads():
    """Subidas en curso: [{"name", "directory", "cancel"}]. Se puede llamar desde cualquier hilo."""
    with _uploads_lock:
        return [dict(u) for u in _uploads.values()]


def cancel_uploads(directory=None):
    """Marca para cancelar todas las subidas en curso, o solo la de una carpeta de Pendientes."""
    n = 0
    with _uploads_lock:
        for u in _uploads.values():
            if directory is None or u["directory"] == str(directory):
                u["cancel"] = True
                n += 1
    return n


def _pending_dir(local):
    """Carpeta de Pendientes a la que pertenece `local`, o None si es un archivo cualquiera del PC."""
    p = Path(local)
    if p.parent.name == "data" and (p.parent.parent / "ruta.json").is_file():
        return p.parent.parent
    return None


# 0.19.2: subida rápida. Las partes de 512 KiB se envían de a varias a la vez en lugar de una tras otra,
# y se leen directo del archivo (sin copiar trozos a la carpeta temporal).
# 0.20.0: además se abren varias conexiones con Telegram (como hacen los clientes oficiales), cada una
# con sus propias partes en vuelo. Si no se pueden abrir, se sube por la conexión principal.
FAST_PART = 512 * 1024
FAST_WORKERS = 8  # partes en vuelo por la conexión principal
FAST_CONNECTIONS = 4  # conexiones extra durante una subida grande
FAST_PER_CONNECTION = 4  # partes en vuelo por cada conexión extra
FAST_MIN = 10 * 1024 * 1024  # Telegram exige este método para archivos de más de 10 MB


def _fast_ok(client):
    return callable(client) and not os.environ.get("SKYNET_SUBIDA_SIMPLE")


async def _open_senders(client, count=None):
    """Conexiones extra al centro de datos de la cuenta, con la misma sesión (no pide iniciar sesión)."""
    count = FAST_CONNECTIONS if count is None else count
    if count <= 0 or os.environ.get("SKYNET_UNA_CONEXION"):
        return []
    try:
        from telethon.network import MTProtoSender

        session = client.session
        dc = await client._get_dc(session.dc_id)
    except Exception:
        logging.info("Conexiones extra no disponibles; se sube por la conexión principal", exc_info=True)
        return []
    senders = []
    for _ in range(count):
        sender = MTProtoSender(session.auth_key, loggers=client._log)
        try:
            await asyncio.wait_for(
                sender.connect(
                    client._connection(
                        dc.ip_address, dc.port, dc.id, loggers=client._log, proxy=client._proxy
                    )
                ),
                30,
            )
            senders.append(sender)
        except Exception:
            logging.info("No se pudo abrir una conexión extra con Telegram", exc_info=True)
            try:
                await sender.disconnect()
            except Exception:
                pass
            break
    if senders:
        logging.info("Subida con %s conexiones extra", len(senders))
    return senders


async def _close_senders(senders):
    for sender in senders:
        try:
            await sender.disconnect()
        except Exception:
            pass


async def _upload_range(client, local, start, length, name, step, cancelled, senders=()):
    """Sube los bytes [start, start+length) de `local` y devuelve el InputFileBig para enviarlo."""
    from telethon.tl.functions.upload import SaveBigFilePartRequest
    from telethon.tl.types import InputFileBig

    file_id = random.getrandbits(63)
    total = (length + FAST_PART - 1) // FAST_PART
    pending = iter(range(total))
    done = 0

    async def worker(sender):
        nonlocal done
        lane = {"sender": sender}

        async def call(req):
            s = lane["sender"]
            if s is None:
                return await client(req)
            try:
                return await client._call(s, req)
            except (ConnectionError, OSError, asyncio.TimeoutError):
                # la conexión extra se cayó: este trabajador sigue por la principal
                lane["sender"] = None
                logging.info("Conexión extra perdida; se continúa por la principal")
                raise

        with open(local, "rb") as f:
            for n in pending:  # iterador compartido: cada parte la toma un solo trabajador
                if cancelled and cancelled():
                    raise UploadCancelled()
                expected = min(FAST_PART, length - n * FAST_PART)
                f.seek(start + n * FAST_PART)
                data = f.read(expected)
                if len(data) != expected:
                    raise IOError("El archivo cambió mientras se subía")
                ok = await _resilient(
                    client,
                    f"Parte {n + 1}/{total} de {name}",
                    lambda n=n, data=data: call(SaveBigFilePartRequest(file_id, n, total, data)),
                )
                if not ok:
                    raise IOError("Telegram no confirmó una parte del archivo")
                done += len(data)
                if step:
                    step(done, length)

    lanes = [None] * FAST_WORKERS + [s for s in senders for _ in range(FAST_PER_CONNECTION)]
    tasks = [asyncio.ensure_future(worker(s)) for s in lanes[: max(1, total)]]
    try:
        await asyncio.gather(*tasks)
    except BaseException:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
    return InputFileBig(file_id, total, name)


async def _send_piece(client, channel, local, start, length, name, caption, step, cancelled):
    """Envía un documento con los bytes [start, start+length) de `local`.

    Sin subida rápida, `local` debe ser el archivo completo (start 0, length = su tamaño)."""

    def guarded(done, total):
        if cancelled and cancelled():
            raise UploadCancelled()
        if step:
            step(done, total)

    if _fast_ok(client) and length > FAST_MIN:
        from telethon.tl.types import DocumentAttributeFilename

        senders = await _open_senders(client)
        try:
            handle = await _upload_range(client, local, start, length, name, guarded, cancelled, senders)
        finally:
            await _close_senders(senders)
        await _pace()
        return await _resilient(
            client,
            "Envío de " + name,
            lambda: client.send_file(
                channel,
                handle,
                force_document=True,
                caption=caption,
                parse_mode=None,
                attributes=[DocumentAttributeFilename(name)],
            ),
        )
    await _pace()
    return await _resilient(
        client,
        "Subida de " + name,
        lambda: client.send_file(
            channel,
            str(local),
            force_document=True,
            caption=caption,
            parse_mode=None,
            progress_callback=guarded,
        ),
    )


async def _send_document(client, channel, system, parts, local, size, sha, progress):
    """Sube el documento, confirma el tamaño y publica su registro en SKYNET System.

    0.19.2: la subida se puede cancelar (cancel_uploads); si venía de Pendientes, su copia local se borra."""
    directory = _pending_dir(local)
    token = _begin_upload(parts[-1], directory)
    try:
        with keep_awake():
            if size > LIMIT:
                return await _send_multi(
                    client,
                    channel,
                    system,
                    parts,
                    local,
                    size,
                    sha,
                    progress,
                    lambda: _is_cancelled(token),
                    directory,
                )
            return await _send_single(
                client, channel, system, parts, local, size, sha, progress, lambda: _is_cancelled(token)
            )
    except UploadCancelled:
        if directory is not None:
            shutil.rmtree(directory, ignore_errors=True)
        raise
    finally:
        _end_upload(token)


async def _send_single(client, channel, system, parts, local, size, sha, progress, cancelled):
    meta = dict(name=parts[-1], folder=parts[:-1], size=size, sha256=sha)
    caption = MARK + json.dumps(meta, ensure_ascii=True)
    if len(caption) > 1000:
        raise ValueError("Ruta demasiado larga")
    msg = await _send_piece(client, channel, local, 0, size, parts[-1], caption, progress, cancelled)
    if getattr(getattr(msg, "document", None), "size", None) != size:
        raise ValueError("Tamaño remoto no confirmado")
    if cancelled():
        await client.delete_messages(channel, [msg.id], revoke=True)
        raise UploadCancelled()
    # 0.21.3: un solo mensaje por archivo. El texto del documento (SKYNET_FILE…) ya es su registro en el
    # índice (lo leen todas las versiones); antes se publicaba además un registro en SKYNET System y se
    # borraba el texto: 3 peticiones por archivo, y con miles de archivos Telegram frenaba la cuenta.
    _pace_ok()
    return msg.id, dict(meta, kind="file")


def _range_sha(local, start, length):
    """SHA-256 de un tramo del archivo (en un hilo aparte)."""
    import hashlib

    h = hashlib.sha256()
    with open(local, "rb") as src:
        src.seek(start)
        left = length
        while left:
            chunk = src.read(min(8 * 1024 * 1024, left))
            if not chunk:
                raise IOError("El archivo cambió mientras se subía")
            h.update(chunk)
            left -= len(chunk)
    return h.hexdigest()


def _cut(local, start, length, target):
    """Copia un trozo del archivo y devuelve su SHA-256 (en un hilo aparte)."""
    import hashlib

    h = hashlib.sha256()
    with open(local, "rb") as src, open(target, "wb") as out:
        src.seek(start)
        left = length
        while left:
            chunk = src.read(min(8 * 1024 * 1024, left))
            if not chunk:
                raise IOError("El archivo cambió mientras se subía")
            h.update(chunk)
            out.write(chunk)
            left -= len(chunk)
    return h.hexdigest()


RESILIENCE_WINDOW = 3600  # segundos que una subida espera a que vuelva la conexión


def _transient(error):
    """Errores de red o esperas de Telegram que merecen repetir la misma petición."""
    if isinstance(error, (FileNotFoundError, PermissionError, IsADirectoryError, NotADirectoryError)):
        return False
    if getattr(error, "seconds", None) is not None:  # FloodWait y similares
        return True
    return isinstance(error, (ConnectionError, OSError, asyncio.TimeoutError))


async def _ensure_connected(client, deadline):
    if not hasattr(client, "is_connected"):
        return
    while True:
        try:
            if client.is_connected():
                return
            await client.connect()
            if client.is_connected():
                return
        except Exception:
            logging.info("Esperando conexión con Telegram…")
        if time.monotonic() > deadline:
            raise ConnectionError("Sin conexión con Telegram")
        await asyncio.sleep(15)


# 0.21.3: ritmo de envío. Telegram frena (FloodWait de hasta ~30 min) a una cuenta que publica cientos de
# documentos seguidos. Se deja un intervalo mínimo entre documentos que crece si Telegram pide esperar
# y vuelve a bajar poco a poco cuando todo va bien.
PACE = {"min": 1.0, "max": 8.0, "interval": 1.0, "last": 0.0}


async def _pace():
    if PACE["min"] <= 0:  # ritmo desactivado (pruebas)
        return
    wait = PACE["last"] + PACE["interval"] - time.monotonic()
    if wait > 0:
        await asyncio.sleep(wait)
    PACE["last"] = time.monotonic()


def _pace_ok():
    PACE["interval"] = max(PACE["min"], PACE["interval"] * 0.95)


def _pace_flood():
    PACE["interval"] = min(PACE["max"], max(2.0, PACE["interval"] * 2))


async def _resilient(client, label, send, window=None):
    """0.19.1: repite una petición si se corta la red (hasta 1 h) o Telegram pide esperar.

    Con archivos en trozos se repite solo el trozo que falló, no la subida completa."""
    deadline = time.monotonic() + (RESILIENCE_WINDOW if window is None else window)
    attempt = 0
    while True:
        try:
            return await send()
        except Exception as error:
            if not _transient(error) or time.monotonic() > deadline:
                raise
            attempt += 1
            logging.warning("%s: %s; reintento %s", label, error, attempt)
            seconds = getattr(error, "seconds", None)
            if seconds is not None:
                _pace_flood()
            await asyncio.sleep(min(int(seconds) + 1, 900) if seconds is not None else min(60, 5 * attempt))
            await _ensure_connected(client, deadline)


RESUME_FILE = "trozos.json"


def _load_resume(directory, size, sha):
    if directory is None:
        return {}
    try:
        state = json.loads((Path(directory) / RESUME_FILE).read_text(encoding="utf-8"))
        if state.get("size") == size and state.get("sha256") == sha and isinstance(state.get("parts"), dict):
            return {int(n): v for n, v in state["parts"].items() if type(v.get("id")) is int}
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return {}


def _save_resume(directory, size, sha, done):
    if directory is None:
        return
    tmp = Path(directory) / "trozos.tmp"
    tmp.write_text(
        json.dumps({"size": size, "sha256": sha, "parts": {str(n): v for n, v in done.items()}}),
        encoding="utf-8",
    )
    os.replace(tmp, Path(directory) / RESUME_FILE)


async def _send_multi(
    client, channel, system, parts, local, size, sha, progress, cancelled=None, directory=None
):
    """0.19.0: archivo de más de 2 GB en trozos de 1900 MiB, cada uno un documento del canal.

    El registro SKYNET_MULTI_V1 se publica solo cuando todos los trozos están confirmados.
    0.19.2: si la subida viene de Pendientes y se corta, los trozos confirmados se anotan en
    trozos.json y el siguiente intento continúa desde ahí. Si se cancela (o no hay carpeta de
    Pendientes), se borran los trozos subidos para no dejar basura invisible en el canal.
    """
    cancelled = cancelled or (lambda: False)
    name = parts[-1]
    ranges = part_ranges(size)
    done = _load_resume(directory, size, sha)
    sent, shas = [], []
    fast = _fast_ok(client)
    scratch = None if fast else Path(tempfile.mkdtemp(prefix="skynet-trozos-"))
    try:
        for n, (start, length) in enumerate(ranges, 1):
            if cancelled():
                raise UploadCancelled()
            if fast:
                source, piece_sha = local, await asyncio.to_thread(_range_sha, local, start, length)
            else:
                source = scratch / f"{name}.parte{n:02d}"
                piece_sha = await asyncio.to_thread(_cut, local, start, length, source)
            previous = done.get(n)
            if previous and previous.get("sha") == piece_sha:
                try:
                    old = await client.get_messages(channel, ids=previous["id"])
                except Exception:
                    old = None
                if getattr(getattr(old, "document", None), "size", None) == length:
                    logging.info("Trozo %s/%s de %s ya estaba subido; se reanuda", n, len(ranges), name)
                    sent.append(previous["id"])
                    shas.append(piece_sha)
                    if progress:
                        progress(start + length, size)
                    continue
            done.pop(n, None)
            caption = PART_MARK + json.dumps(
                {"name": name, "n": n, "of": len(ranges), "sha256": piece_sha}, ensure_ascii=True
            )

            def step(sent_bytes, total, base=start):
                if progress:
                    progress(base + sent_bytes, size)

            msg = await _send_piece(
                client,
                channel,
                source,
                start if fast else 0,
                length,
                f"{name}.parte{n:02d}",
                caption,
                step,
                cancelled,
            )
            sent.append(msg.id)
            if getattr(getattr(msg, "document", None), "size", None) != length:
                raise ValueError(f"Tamaño remoto del trozo {n} no confirmado")
            shas.append(piece_sha)
            done[n] = {"id": msg.id, "sha": piece_sha}
            _save_resume(directory, size, sha, done)
            if not fast:
                source.unlink()
        if cancelled():
            raise UploadCancelled()
        meta = dict(name=name, folder=parts[:-1], size=size, sha256=sha, part_sha=shas)
        await _resilient(
            client,
            "Índice de " + name,
            lambda: client.send_message(system, encode_multi(channel.id, sent, meta), parse_mode=None),
        )
    except BaseException as error:
        keep = (
            {v["id"] for v in done.values()}
            if directory is not None and not isinstance(error, UploadCancelled)
            else set()
        )
        drop = [i for i in dict.fromkeys(sent + [v["id"] for v in done.values()]) if i not in keep]
        if keep:
            logging.info("%s: %s trozos confirmados se conservan para reanudar", name, len(keep))
        if drop:
            try:
                await client.delete_messages(channel, drop, revoke=True)
            except Exception:
                logging.exception("No se pudieron borrar los trozos incompletos: %s", drop)
        if isinstance(error, UploadCancelled) and directory is not None:
            (Path(directory) / RESUME_FILE).unlink(missing_ok=True)
        raise
    finally:
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)
    for i in sent:
        try:
            await client.edit_message(channel, i, "", parse_mode=None)
        except Exception:
            logging.exception("No se pudo limpiar el texto del trozo %s; índice confirmado", i)
    return sent[0], dict(meta, kind="file", parts=sent)


def _checked_parts(path, local):
    parts = path.strip("/").split("/")
    for part in parts:
        safe_name(part)
    size = Path(local).stat().st_size
    if not 0 < size <= MAX_FILE:
        raise ValueError("Archivo vacío o demasiado grande (máximo ~49 GB)")
    return parts, size


async def publish_file(client, channel, system, path, local, progress, sha=None, known=None):
    """known: índice ya leído (0.21.3), para no leerlo de Telegram en cada archivo de una copia grande."""
    parts, size = _checked_parts(path, local)
    existing = known if known is not None else await collect(client, channel, system)
    ensure_writable(client)
    key = tuple(x.casefold() for x in parts)
    for m in existing.values():
        full = tuple(x.casefold() for x in m["folder"] + [m["name"]])
        if full == key:
            raise FileExistsError("Ya existe; no se sobrescribe")
    if sha is None:
        sha = await asyncio.to_thread(digest, local)
    return await _send_document(client, channel, system, parts, local, size, sha, progress)


async def publish_replace(client, channel, system, path, local, progress, replaces, sha=None):
    """0.18.0: guarda una nueva versión de un archivo existente.

    La versión nueva toma la ruta; la anterior (replaces) pasa a la papelera con motivo
    "version", de donde se puede descargar o borrar. Si el contenido no cambió no sube nada.
    """
    parts, size = _checked_parts(path, local)
    data = await collect(client, channel, system)
    ensure_writable(client)
    key = folded(parts)
    matches = [i for i, m in data.items() if folded(path_of(m)) == key]
    if not matches:
        return await publish_file(client, channel, system, path, local, progress, sha)
    if matches != [replaces] or data[replaces]["kind"] != "file":
        raise FileExistsError("El archivo cambió en otro equipo; se conserva tu copia en Pendientes")
    if sha is None:
        sha = await asyncio.to_thread(digest, local)
    old = data[replaces]
    if old.get("sha256") == sha and old.get("size") == size:
        return replaces, dict(old)
    i, meta = await _send_document(client, channel, system, parts, local, size, sha, progress)
    await client.send_message(system, trash_record(channel.id, replaces, "trash", "version"), parse_mode=None)
    return i, meta


async def download_blocks(client, channel, i, meta, offset, count, part):
    """Descarga count bloques de 1 MiB desde offset y los escribe en part.

    0.19.0: en un archivo en trozos, cada tramo se pide al trozo que lo contiene."""
    size = meta["size"]
    if offset < 0 or offset % BLOCK or not 0 < count <= MAX_RPC_BLOCKS or offset >= size:
        raise ValueError("Rango inválido")
    end = min(offset + count * BLOCK, size)
    pieces = meta.get("parts")
    written = 0
    with open(part, "r+b") as f:
        f.seek(offset)
        pos = offset
        while pos < end:
            if pieces:
                k = pos // PART
                if k >= len(pieces):
                    raise ValueError("Rango fuera del archivo")
                message_id, base = pieces[k], k * PART
                piece_size = min(PART, size - base)
                stop = min(end, base + piece_size)
            else:
                message_id, base, piece_size, stop = i, 0, size, end
            msg = await client.get_messages(channel, ids=message_id)
            document = getattr(msg, "document", None)
            if document is None or getattr(document, "size", piece_size) != piece_size:
                raise ValueError("Documento remoto distinto del índice")
            need = stop - pos
            got = 0
            async for chunk in client.iter_download(
                document,
                offset=pos - base,
                limit=-(-need // BLOCK),
                chunk_size=BLOCK,
                request_size=BLOCK,
                file_size=piece_size,
            ):
                chunk = chunk[: need - got]
                f.write(chunk)
                got += len(chunk)
                if got >= need:
                    break
            if got != need:
                raise IOError(f"Descarga parcial incompleta: {got} de {need} bytes")
            written += got
            pos = stop
        f.flush()
        os.fsync(f.fileno())
    return written


def start_isolated(app):
    import multiprocessing
    from pathlib import Path

    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    bulk_parent, bulk_child = ctx.Pipe()
    items = dict(app.items)
    channel = app.channel
    client = app.client
    logpath = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "SkynetCloudDrive" / "disco.log"
    rotate_log(logpath)
    logger, handler = configure_disk_log(logpath)
    logger.info("SKYNET %s: solicitud de montaje, %d entradas", VERSION, len(items))
    persistent_root = logpath.parent / "CacheDisco"
    persistent_root.mkdir(parents=True, exist_ok=True)
    cache_root = tempfile.mkdtemp(prefix="skynet-mount-", dir=persistent_root)
    proc = ctx.Process(
        target=_child,
        args=(
            items,
            child,
            str(logpath),
            cache_root,
            str(logpath.parent / "Pendientes"),
            str(persistent_root),
            bulk_child,
        ),
        daemon=True,
    )
    try:
        proc.start()
    except Exception:
        logger.exception("No se pudo iniciar proceso de disco")
        logger.removeHandler(handler)
        handler.close()
        parent.close()
        child.close()
        bulk_parent.close()
        bulk_child.close()
        raise
    child.close()
    bulk_child.close()
    stopping = threading.Event()

    async def download(i, path):
        msg = await client.get_messages(channel, ids=i)
        await client.download_media(msg, file=path)

    def activity(text, nbytes=0):
        """0.21.1: muestra en el panel lo que está haciendo el disco T:."""
        report = getattr(app, "disk_activity", None)
        if report:
            try:
                report(text, nbytes)
            except Exception:
                logger.debug("Panel de actividad", exc_info=True)

    def leaf(path):
        return str(path).rstrip("/").rsplit("/", 1)[-1] or "T:"

    scans = {"last": 0.0}

    async def operation(op, args):
        if op == "download":
            i, path = args
            if i not in items:
                raise ValueError("Archivo desconocido")
            await download(i, path)
        elif op == "blocks":
            i, offset, count, part = args
            if i not in items or items[i].get("kind") != "file":
                raise ValueError("Archivo desconocido")
            part = Path(part).resolve()
            if not part.is_relative_to(Path(cache_root).resolve()):
                raise ValueError("Ruta local inválida")
            result = await download_blocks(client, channel, i, items[i], offset, count, part)
            activity(
                "Leyendo de T: " + items[i]["name"], max(0, min(count * BLOCK, items[i]["size"] - offset))
            )
            return result
        elif op == "items":
            await app.scan()
            items.clear()
            items.update(app.items)
            return dict(items)
        elif op == "replace":
            path, local, replaces = args
            activity("Guardando " + leaf(path))
            root = (logpath.parent / "Pendientes").resolve()
            local = Path(local).resolve()
            if not local.is_relative_to(root):
                raise ValueError("Ruta local inválida")
            inflight = getattr(app, "inflight_uploads", None)
            if inflight is None:
                inflight = app.inflight_uploads = set()
            inflight.add(str(local.parent.parent))
            try:
                i, m = await publish_replace(client, channel, app.system, path, local, app.transfer, replaces)
            finally:
                inflight.discard(str(local.parent.parent))
            items.pop(replaces, None)
            items[i] = m
            app.ui(lambda: app.status.set("Nueva versión guardada; la anterior está en la papelera"))
            try:
                await app.scan()
            except Exception:
                logger.exception("No se pudo recargar el índice")
            return i, m
        elif op == "upload":
            path, local = args
            activity("Subiendo " + leaf(path))
            root = (logpath.parent / "Pendientes").resolve()
            local = Path(local).resolve()
            if not local.is_relative_to(root):
                raise ValueError("Ruta local inválida")
            inflight = getattr(app, "inflight_uploads", None)
            if inflight is None:
                inflight = app.inflight_uploads = set()
            inflight.add(str(local.parent.parent))
            try:
                # 0.21.3: usa el índice que ya tiene el disco y recarga como mucho cada 20 s
                i, m = await publish_file(
                    client, channel, app.system, path, local, app.transfer, known=dict(items)
                )
            finally:
                inflight.discard(str(local.parent.parent))
            items[i] = m
            app.ui(lambda: app.status.set("Archivo guardado en Telegram"))
            if time.monotonic() - scans["last"] >= 20:
                scans["last"] = time.monotonic()
                try:
                    await app.scan()
                except Exception:
                    logger.exception("No se pudo recargar el índice")
            return i, m
        elif op in ("mkdir", "rename", "trash"):
            activity(
                (
                    "Creando carpeta "
                    if op == "mkdir"
                    else "Renombrando "
                    if op == "rename"
                    else "Enviando a la papelera "
                )
                + leaf(args[0])
            )
            if op == "rename":
                await publish_rename(client, channel, app.system, *args)
            elif op == "trash":
                await publish_trash(client, channel, app.system, *args)
            else:
                await publish_folder(client, channel, app.system, args[0])

            # Refresh UI asynchronously; a failed refresh must not undo a confirmed mkdir.
            async def refresh():
                try:
                    await app.scan()
                except Exception:
                    logger.exception("No se pudo recargar el índice")

            asyncio.create_task(refresh())
        else:
            raise ValueError("Operación desconocida")

    def serve(conn):
        """Atiende pedidos del proceso del disco por una conexión."""
        while proc.is_alive() or conn.poll():
            if not conn.poll(0.25):
                continue
            try:
                op, args = conn.recv()
            except EOFError:
                break
            future = asyncio.run_coroutine_threadsafe(operation(op, args), app.loop)
            try:
                # Subidas: hasta 4 h (archivos grandes con conexión lenta); el resto, pocos segundos/minutos.
                deadline = time.monotonic() + (
                    METADATA_TIMEOUT
                    if op in ("mkdir", "rename", "trash")
                    else 14400
                    if op in BULK_OPS
                    else 180
                )
                while not future.done():
                    if stopping.is_set() or not proc.is_alive() or time.monotonic() > deadline:
                        future.cancel()
                        raise TimeoutError("Operación cancelada o vencida")
                    time.sleep(0.05)
                result = future.result()
                conn.send((True, result))
            except Exception:
                future.cancel()
                if isinstance(sys.exc_info()[1], UploadCancelled) or (
                    future.done()
                    and not future.cancelled()
                    and isinstance(future.exception(), UploadCancelled)
                ):
                    logger.info("Subida cancelada por el usuario")
                    app.ui(lambda: app.status.set("Subida cancelada"))
                    conn.send((False, "Subida cancelada"))
                    continue
                if op == "items":  # sincronización en vivo: sin red falla cada 30 s; sin traza completa
                    logger.info("Sincronización en vivo no disponible: %s", sys.exc_info()[1])
                else:
                    logger.exception("Operación de disco: %s", op)
                if op in BULK_OPS:
                    app.ui(lambda: app.status.set("Subida no confirmada: revisa carpeta Pendientes"))
                conn.send((False, "Operación no confirmada"))

    def serve_bulk():
        try:
            serve(bulk_parent)
        except (EOFError, BrokenPipeError, OSError):
            pass
        finally:
            bulk_parent.close()

    def monitor():
        try:
            serve(parent)
        except (EOFError, BrokenPipeError, OSError):
            pass
        finally:
            parent.close()
            proc.join(timeout=5)
            logger.info(
                "SKYNET %s: proceso de disco finalizado; exitcode=%s; desmontaje solicitado=%s",
                VERSION,
                proc.exitcode,
                stopping.is_set(),
            )
            logger.removeHandler(handler)
            handler.close()
            if not proc.is_alive():
                import shutil

                shutil.rmtree(cache_root, ignore_errors=True)
            if not stopping.is_set() and proc.exitcode not in (0, None):
                app.ui(
                    lambda: app.fail("El disco se cerró. Consulta disco.log en la carpeta de configuración.")
                )
            else:
                app.ui(lambda: app.status.set("Disco desmontado"))
            app.ui(app.state)

    def probe():
        # Use the same Windows user and interpreter, in a disposable process.
        # A stuck filesystem cannot freeze Tk or the transfer worker.
        with open(logpath, "a", encoding="utf-8", buffering=1) as probe_log:

            def report(message):
                print(time.strftime("%Y-%m-%d %H:%M:%S"), "[probe]", message, file=probe_log, flush=True)

            def status(message):
                if not stopping.is_set() and proc.is_alive():

                    def report_ui():
                        if not stopping.is_set() and proc.is_alive():
                            app.disk_verified = message.startswith("Disco T: disponible")
                            app.status.set(message)

                    app.ui(report_ui)

            deadline = time.monotonic() + 12
            while proc.is_alive() and not stopping.is_set() and time.monotonic() < deadline:
                import ctypes

                if ctypes.windll.kernel32.GetLogicalDrives() & (1 << 19):
                    break
                time.sleep(0.25)
            else:
                report("T: no apareció en el plazo de montaje o el proceso terminó")
                status("T: no disponible; consulta disco.log")
                return
            try:
                # 0.20.0: en el ejecutable (.exe) no hay python.exe: el propio SKYNET.exe hace la prueba
                probe = (
                    [sys.executable, "--probar-raiz"]
                    if getattr(sys, "frozen", False)
                    else [
                        str(Path(sys.executable).with_name("python.exe")),
                        "-c",
                        "import os; print('ROOT_OK',len(os.listdir('T:/')))",
                    ]
                )
                result = subprocess.run(
                    probe,
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=10,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                report(
                    f"Lectura de raíz: exit={result.returncode} stdout={result.stdout.strip()!r} stderr={result.stderr.strip()!r}"
                )
                if result.returncode == 0 and ("ROOT_OK" in result.stdout or getattr(sys, "frozen", False)):
                    status("Disco T: disponible (lectura y escritura)")
                else:
                    status("T: montado, pero raíz inaccesible; consulta disco.log")
            except Exception as e:
                report(f"Error de prueba de raíz: {e!r}")
                status("T: no respondió a la prueba; consulta disco.log")

    t = threading.Thread(target=monitor, daemon=True)
    t.start()
    threading.Thread(target=serve_bulk, daemon=True).start()
    threading.Thread(target=probe, daemon=True).start()
    handle = MountHandle(proc, t, stopping)
    handle.cache_root = cache_root
    handle.started = time.time()
    return handle


# ---------------------------------------------------------------------------
# 0.16.0: cola de reintento para subidas pendientes (%LOCALAPPDATA%\SkynetCloudDrive\Pendientes)
RETRY_DELAYS = (60, 300, 900, 3600, 6 * 3600)


def _read_pending(directory):
    info = json.loads((directory / "ruta.json").read_text(encoding="utf-8"))
    if not isinstance(info, dict) or not isinstance(info.get("path"), str):
        raise ValueError("ruta.json inválido")
    files = [p for p in (directory / "data").iterdir() if p.is_file()]
    if len(files) != 1:
        raise ValueError("Se esperaba un archivo en data")
    return info, files[0]


def _write_pending(directory, info):
    tmp = directory / "ruta.tmp"
    tmp.write_text(json.dumps(info, ensure_ascii=True), encoding="utf-8")
    os.replace(tmp, directory / "ruta.json")


def mark_failed(directory):
    """El proceso del disco marca una subida fallida: ya puede reintentarse aunque T: siga montado."""
    try:
        directory = Path(directory)
        info, _ = _read_pending(directory)
        info["fallido"] = True
        _write_pending(directory, info)
    except Exception:
        logging.exception("No se pudo marcar pendiente: %s", directory)


STALE_BROKEN = 3600  # una carpeta de Pendientes incompleta se descarta tras 1 h (no tiene nada que subir)


def _drop_if_broken(d):
    """0.19.2: borra una carpeta de Pendientes sin ruta válida o sin datos, si no contiene nada con contenido."""
    try:
        if time.time() - d.stat().st_mtime < STALE_BROKEN:
            return False
        if any(p.is_file() and p.stat().st_size > 0 for p in (d / "data").glob("*")):
            return False  # tiene datos: se conserva para revisión manual
        shutil.rmtree(d, ignore_errors=True)
        logging.info("Pendiente incompleto descartado: %s", d)
        return True
    except OSError:
        return False


def pending_ready(root, now=None, inflight=(), mounted_since=None):
    """Pendientes listos para reintentar. Con T: montado, solo los anteriores al montaje o marcados como fallidos,
    para no subir un archivo que Windows todavía está escribiendo.

    0.19.2: de paso borra las copias vacías (también las que versiones anteriores marcaron "vacio")."""
    root = Path(root)
    now = time.time() if now is None else now
    ready = []
    if not root.is_dir():
        return ready
    for d in sorted(root.iterdir()):
        try:
            if not d.is_dir() or str(d) in inflight:
                continue
            try:
                info, f = _read_pending(d)
            except (OSError, ValueError):
                _drop_if_broken(d)
                continue
            if (
                mounted_since is not None
                and not info.get("fallido")
                and (d / "data").stat().st_mtime >= mounted_since - 5
            ):
                continue
            if f.stat().st_size == 0:
                shutil.rmtree(d, ignore_errors=True)
                logging.info("Pendiente vacío descartado: %s", d)
                continue
            if info.get("estado") == "vacio" or info.get("proximo", 0) > now:
                continue
            ready.append((d, info, f))
        except (OSError, ValueError):
            continue
    return ready


def pending_list(root, inflight=()):
    """0.19.2: pendientes para mostrar en la app: [{directory, path, size, state, next, attempts}]."""
    root = Path(root)
    out = []
    if not root.is_dir():
        return out
    uploading = {u["directory"] for u in active_uploads()} | {str(x) for x in inflight}
    for d in sorted(root.iterdir()):
        try:
            if not d.is_dir():
                continue
            info, f = _read_pending(d)
            size = f.stat().st_size
        except (OSError, ValueError):
            continue
        if str(d) in uploading:
            state = "subiendo"
        elif info.get("estado") == "vacio":
            state = "no se puede subir"
        elif info.get("proximo", 0) > time.time():
            state = "esperando reintento"
        else:
            state = "en cola"
        out.append(
            {
                "directory": str(d),
                "path": info["path"],
                "size": size,
                "state": state,
                "next": info.get("proximo"),
                "attempts": int(info.get("intentos", 0)),
            }
        )
    return out


def retry_now(root):
    """0.19.2: adelanta el próximo intento de todos los pendientes."""
    n = 0
    for d in Path(root).iterdir() if Path(root).is_dir() else ():
        try:
            info, _ = _read_pending(d)
            # Solo los que ya fallaron: un archivo que Windows aún está copiando a T: no se toca.
            if info.get("proximo") or info.get("fallido"):
                info.pop("proximo", None)
                _write_pending(d, info)
                n += 1
        except (OSError, ValueError):
            continue
    return n


async def discard_pending(client, channel, directory):
    """0.19.2: descarta un pendiente. Si se está subiendo, cancela la subida (que limpia todo sola);
    si no, borra los trozos que alcanzó a subir y su copia local."""
    directory = Path(directory)
    if cancel_uploads(directory):
        return "cancelando"
    resume = directory / RESUME_FILE
    if resume.is_file() and client is not None:
        try:
            state = json.loads(resume.read_text(encoding="utf-8"))
            ids = [v["id"] for v in state.get("parts", {}).values() if type(v.get("id")) is int]
            if ids:
                await client.delete_messages(channel, ids, revoke=True)
        except Exception:
            logging.exception("No se pudieron borrar los trozos de %s", directory)
    shutil.rmtree(directory, ignore_errors=True)
    return "descartado"


def clean_stale_parts(older_than=600):
    """0.19.2: borra trozos temporales que dejaron versiones anteriores al cerrarse a mitad de una subida."""
    freed = 0
    now = time.time()
    for d in Path(tempfile.gettempdir()).glob("skynet-trozos-*"):
        try:
            if not d.is_dir() or now - d.stat().st_mtime < older_than:
                continue
            freed += sum(p.stat().st_size for p in d.rglob("*") if p.is_file())
            shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue
    return freed


def _recovered_name(name, taken, n):
    stem, dot, ext = name.rpartition(".")
    if not stem:
        stem, dot, ext = name, "", ""
    return f"{stem} (recuperado {n}){dot}{ext}"


async def retry_pending(
    client, channel, system, root, progress, now=None, inflight=(), mounted_since=None, on_item=None
):
    """Sube los pendientes. Si el archivo ya está en Telegram (mismo SHA-256) solo limpia la copia local;
    si la ruta está ocupada por otro contenido, lo sube como 'nombre (recuperado N)'."""
    result = {"subidos": 0, "ya_estaban": 0, "renombrados": 0, "fallidos": 0}
    now = time.time() if now is None else now
    ready = pending_ready(root, now, inflight, mounted_since)
    index = {"data": None, "at": 0.0}  # 0.21.3: el índice se lee como mucho cada 60 s, no por cada archivo
    for n, (d, info, f) in enumerate(ready, 1):
        if on_item:
            try:
                on_item(n, len(ready), info.get("path", ""))
            except Exception:
                logging.debug("Aviso de progreso", exc_info=True)
        try:
            size = f.stat().st_size
            if size == 0:
                # 0.19.1: Telegram no guarda archivos vacíos; la copia no tiene nada que perder.
                shutil.rmtree(d, ignore_errors=True)
                result["fallidos"] += 1
                continue
            if not 0 < size <= MAX_FILE:
                info["estado"] = "vacio"
                _write_pending(d, info)
                result["fallidos"] += 1
                continue
            st = f.stat()
            firma = [st.st_size, st.st_mtime_ns]
            sha = info.get("sha256")
            if info.get("firma") != firma or not (isinstance(sha, str) and re.fullmatch("[0-9a-f]{64}", sha)):
                # 0.19.2: el SHA-256 de un archivo grande tarda; se guarda para no recalcularlo en cada intento
                sha = await asyncio.to_thread(digest, f)
                info["sha256"], info["firma"] = sha, firma
                _write_pending(d, info)
            parts = info["path"].strip("/").split("/")
            if index["data"] is None or time.monotonic() - index["at"] >= 60:
                index["data"], index["at"] = await collect(client, channel, system), time.monotonic()
            data = index["data"]
            ensure_writable(client)
            taken = {folded(path_of(m)): m for m in data.values()}
            existing = taken.get(folded(parts))
            if existing and existing.get("sha256") == sha:
                shutil.rmtree(d, ignore_errors=True)
                result["ya_estaban"] += 1
                continue
            replaces = info.get("reemplaza")
            owner = [i for i, m in data.items() if folded(path_of(m)) == folded(parts)]
            if type(replaces) is int and owner == [replaces]:
                # 0.18.0: edición guardada en T: que no alcanzó a subir: nueva versión del mismo archivo
                await publish_replace(
                    client, channel, system, "/" + "/".join(parts), f, progress, replaces, sha
                )
                index["data"] = None  # la versión anterior pasó a la papelera: se relee el índice
                shutil.rmtree(d, ignore_errors=True)
                result["subidos"] += 1
                continue
            if existing:
                n = 1
                while folded(parts[:-1] + [_recovered_name(parts[-1], taken, n)]) in taken:
                    n += 1
                parts = parts[:-1] + [_recovered_name(parts[-1], taken, n)]
                result["renombrados"] += 1
            i, m = await publish_file(
                client, channel, system, "/" + "/".join(parts), f, progress, sha, known=data
            )
            data[i] = m
            shutil.rmtree(d, ignore_errors=True)
            result["subidos"] += 1
        except UploadCancelled:
            result["cancelados"] = result.get("cancelados", 0) + 1
            shutil.rmtree(d, ignore_errors=True)
        except Exception as error:
            if getattr(error, "seconds", None) is not None:
                # 0.20.1: Telegram pidió una pausa; este y los demás se intentan en el próximo ciclo,
                # sin contarlo como intento fallido
                logging.info("Pendientes en pausa por FloodWait de %s s", error.seconds)
                break
            logging.exception("Reintento de pendiente fallido: %s", d)
            result["fallidos"] += 1
            try:
                info["intentos"] = int(info.get("intentos", 0)) + 1
                info["proximo"] = now + RETRY_DELAYS[min(info["intentos"], len(RETRY_DELAYS)) - 1]
                _write_pending(d, info)
            except Exception:
                logging.exception("No se pudo registrar el intento: %s", d)
            if isinstance(error, ProtocolTooNew):
                break
    return result
