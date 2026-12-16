import hashlib, json, re, tempfile, os, asyncio
from pathlib import Path

MARK = "SKYNET_DRIVE_V1:"
FOLDER = "SKYNET_FOLDER_V1:"
LIMIT = 2_000_000_000  # máximo de Telegram por documento (cuentas sin Premium)
# 0.19.0: archivos grandes en trozos. 1900 MiB queda bajo LIMIT y es múltiplo exacto de los bloques
# de 1 MiB de la lectura por partes, así un bloque nunca cruza de un trozo a otro.
PART = 1900 * 1024 * 1024
MAX_PARTS = 25
MAX_FILE = MAX_PARTS * PART  # ~49,8 GB


def part_ranges(size):
    """[(inicio, largo)] de cada trozo de un archivo de `size` bytes."""
    return [(off, min(PART, size - off)) for off in range(0, size, PART)]


def safe_name(name):
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or name[-1] in " ."
        or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
        or name.split(".")[0].upper()
        in {
            "CON",
            "PRN",
            "AUX",
            "NUL",
            *(f"COM{i}" for i in range(1, 10)),
            *(f"LPT{i}" for i in range(1, 10)),
        }
    ):
        raise ValueError("Nombre no válido para Windows")
    return name


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def parse(text, document):
    try:
        if document and text.startswith(MARK):
            m = json.loads(text[len(MARK) :])
            safe_name(m["name"])
            p = m.get("folder", [])
            if not isinstance(p, list):
                return None
            for x in p:
                safe_name(x)
            if type(m["size"]) is not int or m["size"] < 0 or not re.fullmatch("[0-9a-f]{64}", m["sha256"]):
                return None
            return dict(m, folder=p, kind="file")
        if text.startswith(FOLDER):
            p = json.loads(text[len(FOLDER) :])
            if not isinstance(p, list) or not p:
                return None
            for x in p:
                safe_name(x)
            return dict(folder=p[:-1], name=p[-1], kind="folder", size=0)
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return None


async def download_verified(client, msg, meta, dest, progress):
    """Descarga verificada. `msg` es un mensaje o, para archivos en trozos (0.19.0), la lista de sus mensajes."""
    target = Path(dest) / safe_name(meta["name"])
    if target.exists():
        raise FileExistsError("El archivo ya existe: " + target.name)
    fd, tmp = tempfile.mkstemp(prefix=".skynet-", dir=dest)
    os.close(fd)
    try:
        if isinstance(msg, (list, tuple)):
            ranges = part_ranges(meta["size"])
            if len(msg) != len(ranges) or any(m is None for m in msg):
                raise ValueError("Faltan trozos del archivo en Telegram")
            with open(tmp, "wb") as out:
                for m, (start, length) in zip(msg, ranges, strict=True):
                    if getattr(getattr(m, "document", None), "size", length) != length:
                        raise ValueError("Trozo con tamaño incorrecto")

                    def step(sent, total, base=start):
                        if progress:
                            progress(base + sent, meta["size"])

                    await client.download_media(m, file=out, progress_callback=step)
                    if out.tell() != start + length:
                        raise ValueError("Trozo incompleto")
        else:
            await client.download_media(msg, file=tmp, progress_callback=progress)
        if Path(tmp).stat().st_size != meta["size"] or await asyncio.to_thread(digest, tmp) != meta["sha256"]:
            raise ValueError("Integridad incorrecta")
        # Atomic no-overwrite publication on Windows and POSIX filesystems supporting hard links.
        try:
            os.link(tmp, target)
        except FileExistsError:
            raise
        except OSError:
            # 0.15.3: FAT32/exFAT (memorias USB) no admiten enlaces duros.
            # Copia exclusiva: nunca sobrescribe; si falla, no deja un archivo parcial.
            import shutil

            with open(tmp, "rb") as src, open(target, "xb") as out:
                try:
                    shutil.copyfileobj(src, out, 1024 * 1024)
                    out.flush()
                    os.fsync(out.fileno())
                except BaseException:
                    out.close()
                    target.unlink(missing_ok=True)
                    raise
        return target
    finally:
        Path(tmp).unlink(missing_ok=True)


def rotate_log(path, max_bytes=5 * 1024 * 1024, keep=3):
    """0.16.0: rota un registro al iniciar (seguro con varios procesos: nunca rota un archivo abierto)."""
    path = Path(path)
    try:
        if not path.is_file() or path.stat().st_size < max_bytes:
            return False
        for n in range(keep - 1, 0, -1):
            older = path.with_name(f"{path.name}.{n}")
            if older.exists():
                os.replace(older, path.with_name(f"{path.name}.{n + 1}"))
        os.replace(path, path.with_name(path.name + ".1"))
        extra = path.with_name(f"{path.name}.{keep + 1}")
        if extra.exists():
            extra.unlink()
        return True
    except OSError:
        return False


# 0.19.2: Windows no se suspende mientras haya una subida en curso (la pantalla sí puede apagarse).
_awake = {"n": 0}


def _set_awake(on):
    if os.name != "nt":
        return
    try:
        import ctypes

        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except Exception:
        pass


class keep_awake:
    """Contexto anidable. Se usa siempre desde el hilo del bucle de Telegram (el estado es por hilo)."""

    def __enter__(self):
        if _awake["n"] == 0:
            _set_awake(True)
        _awake["n"] += 1
        return self

    def __exit__(self, *exc):
        _awake["n"] -= 1
        if _awake["n"] == 0:
            _set_awake(False)
        return False
