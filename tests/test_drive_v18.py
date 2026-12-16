"""0.18.0: disco T: con lectura por partes, escritura diferida, edición, guardado tipo Office y mover."""

import asyncio, errno, hashlib, os, tempfile, threading, time, unittest
from pathlib import Path
from types import SimpleNamespace as NS

from skynet import drive as D
from skynet.drive import Drive, BLOCK


class Parent:
    """Simula al proceso principal: responde a los pedidos del disco como lo haría con Telegram."""

    def __init__(self, contents):
        self.contents = dict(contents)  # id -> bytes
        self.calls = []
        self.next_id = 100
        self.fail = set()

    async def request(self, op, *args):
        self.calls.append((op,) + args)
        if op == "blocks":
            i, offset, count, part = args
            data = self.contents[i][offset : offset + count * BLOCK]
            with open(part, "r+b") as f:
                f.seek(offset)
                f.write(data)
            return len(data)
        if op in ("upload", "replace"):
            path, local = args[0], args[1]
            if path in self.fail:
                raise RuntimeError("sin red")
            data = Path(local).read_bytes()
            self.next_id += 1
            self.contents[self.next_id] = data
            parts = path.strip("/").split("/")
            return self.next_id, dict(
                kind="file",
                name=parts[-1],
                folder=parts[:-1],
                size=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
            )
        if op in ("trash", "rename", "mkdir"):
            if args[0] in self.fail:
                raise RuntimeError("sin red")
            return None
        raise ValueError(op)

    def ops(self, name):
        return [c for c in self.calls if c[0] == name]


def meta(name, data, folder=()):
    return dict(
        kind="file", name=name, folder=list(folder), size=len(data), sha256=hashlib.sha256(data).hexdigest()
    )


class DriveV18(unittest.TestCase):
    def setUp(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever)
        self.thread.start()
        self.tmp = Path(tempfile.mkdtemp())
        self.drives = []

    def tearDown(self):
        for d in self.drives:
            d.close()
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join()
        self.loop.close()

    def make(self, files, persistent=True):
        """files: {id: (ruta, bytes)}"""
        items, contents = {}, {}
        for i, (path, data) in files.items():
            parts = path.strip("/").split("/")
            items[i] = meta(parts[-1], data, parts[:-1])
            contents[i] = data
        parent = Parent(contents)
        app = NS(
            items=items,
            loop=self.loop,
            client=parent,
            recovery_root=str(self.tmp / "Pendientes"),
            persistent_root=str(self.tmp / "CacheDisco") if persistent else None,
            cache_root=None,
        )
        d = Drive(app)
        self.drives.append(d)
        return d, parent

    def wait(self, cond, timeout=5):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.02)
        return False

    def flush(self, d):
        d.flush_ready(idle=0)
        self.assertTrue(self.wait(lambda: not d.staged), d.staged)

    # ------------------------------------------------------------- lectura
    def test_partial_read_downloads_only_needed_blocks(self):
        data = os.urandom(10 * BLOCK + 123)
        d, parent = self.make({1: ("/video.mp4", data)})
        fh = d.open("/video.mp4", os.O_RDONLY)  # abre al instante: no descarga nada todavía
        self.assertEqual(parent.ops("blocks"), [])
        self.assertEqual(
            d.read("/video.mp4", 4096, 5 * BLOCK + 10, fh), data[5 * BLOCK + 10 : 5 * BLOCK + 4106]
        )
        first = parent.ops("blocks")
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0][2], 5 * BLOCK)  # empieza en el bloque pedido
        self.assertEqual(first[0][3], 1 + D.READ_AHEAD)  # más la lectura anticipada
        d.read("/video.mp4", 4096, 6 * BLOCK, fh)  # ya estaba (lectura anticipada)
        self.assertEqual(len(parent.ops("blocks")), 1)
        self.assertEqual(d.read("/video.mp4", 200, 10 * BLOCK, fh), data[10 * BLOCK :])  # final del archivo
        d.release("/video.mp4", fh)

    def test_complete_file_verified_and_reused_from_persistent_cache(self):
        data = os.urandom(3 * BLOCK + 7)
        d, parent = self.make({1: ("/a.bin", data)})
        fh = d.open("/a.bin", os.O_RDONLY)
        out = b"".join(d.read("/a.bin", BLOCK, o, fh) for o in range(0, len(data), BLOCK))
        self.assertEqual(out, data)
        d.release("/a.bin", fh)
        key = hashlib.sha256(data).hexdigest()
        shared = self.tmp / "CacheDisco" / (key + ".bin")
        # la copia aparece y un instante después su marca de verificado: esperar ambas
        self.assertTrue(self.wait(lambda: shared.exists() and D.is_marked_verified(shared)))
        # nuevo montaje, otro nombre, mismo contenido: no descarga
        d2, parent2 = self.make({9: ("/copia.bin", data)})
        fh = d2.open("/copia.bin", os.O_RDONLY)
        self.assertEqual(d2.read("/copia.bin", 50, 0, fh), data[:50])
        d2.release("/copia.bin", fh)
        self.assertEqual(parent2.ops("blocks"), [])

    def test_corrupt_download_detected(self):
        data = os.urandom(BLOCK + 5)
        d, parent = self.make({1: ("/x.bin", data)}, persistent=False)
        parent.contents[1] = b"Z" + data[1:]  # Telegram devolvería otro contenido
        fh = d.open("/x.bin", os.O_RDONLY)
        d.read("/x.bin", len(data), 0, fh)
        stream = next(iter(d.streams.values()))
        self.assertTrue(self.wait(lambda: stream.error == "hash"))
        with self.assertRaises(OSError):
            d.read("/x.bin", 10, 0, fh)

    # ----------------------------------------------------------- escritura
    def test_new_file_uploaded_after_close_and_temp_files_never_uploaded(self):
        d, parent = self.make({})
        fh = d.create("/nuevo.txt", 0o644)
        d.write("/nuevo.txt", b"hola", 0, fh)
        d.release("/nuevo.txt", fh)
        lock = d.create("/~$nuevo.txt", 0o644)  # archivo de bloqueo de Office
        d.release("/~$nuevo.txt", lock)
        d.unlink("/~$nuevo.txt")
        self.flush(d)
        self.assertEqual([c[1] for c in parent.ops("upload")], ["/nuevo.txt"])
        self.assertEqual(parent.ops("trash"), [])
        self.assertEqual(d.nodes["/nuevo.txt"][0], 101)

    def test_edit_existing_file_creates_new_version(self):
        d, parent = self.make({1: ("/Docs/notas.txt", b"linea 1\n")})
        fh = d.open("/Docs/notas.txt", os.O_RDWR)  # editar sin truncar: copia local completa
        self.assertEqual(d.read("/Docs/notas.txt", 100, 0, fh), b"linea 1\n")
        d.write("/Docs/notas.txt", b"linea 2\n", 8, fh)
        d.release("/Docs/notas.txt", fh)
        self.flush(d)
        (op, path, local, replaces) = parent.ops("replace")[0]
        self.assertEqual((path, replaces), ("/Docs/notas.txt", 1))
        self.assertEqual(parent.contents[101], b"linea 1\nlinea 2\n")

    def test_office_save_pattern(self):
        """Word: escribe ~WRD0000.tmp, renombra el original a ~WRL0001.tmp, el temporal al original y borra ~WRL."""
        d, parent = self.make({1: ("/Docs/informe.docx", b"v1")})
        fh = d.create("/Docs/~WRD0000.tmp", 0o644)
        d.write("/Docs/~WRD0000.tmp", b"v2 completo", 0, fh)
        d.release("/Docs/~WRD0000.tmp", fh)
        d.rename("/Docs/informe.docx", "/Docs/~WRL0001.tmp")  # remoto
        d.rename("/Docs/~WRD0000.tmp", "/Docs/informe.docx")  # local, sin subir el temporal
        d.unlink("/Docs/~WRL0001.tmp")  # versión anterior a la papelera
        self.flush(d)
        self.assertEqual(
            [c[1:] for c in parent.ops("rename")], [("/Docs/informe.docx", "/Docs/~WRL0001.tmp")]
        )
        self.assertEqual([c[1] for c in parent.ops("trash")], ["/Docs/~WRL0001.tmp"])
        self.assertEqual([c[1] for c in parent.ops("upload")], ["/Docs/informe.docx"])
        self.assertEqual(sorted(d.readdir("/Docs", 0)), [".", "..", "informe.docx"])

    def test_replace_by_rename_over_existing(self):
        """Programas que guardan con 'reemplazar archivo' (MoveFileEx/ReplaceFile)."""
        d, parent = self.make({1: ("/a.txt", b"viejo")})
        fh = d.create("/a.txt.tmp", 0o644)
        d.write("/a.txt.tmp", b"nuevo", 0, fh)
        d.release("/a.txt.tmp", fh)
        d.rename("/a.txt.tmp", "/a.txt")
        self.flush(d)
        self.assertEqual([c[1:] for c in parent.ops("replace")][0][0], "/a.txt")
        self.assertEqual(parent.ops("replace")[0][3], 1)
        self.assertEqual(parent.ops("upload"), [])

    def test_truncate_on_create_of_existing_file(self):
        d, parent = self.make({1: ("/a.txt", b"contenido anterior")})
        fh = d.create("/A.TXT", 0o644)  # sobrescribir (CREATE_ALWAYS)
        d.write("/a.txt", b"x", 0, fh)
        d.release("/a.txt", fh)
        self.assertEqual(parent.ops("blocks"), [])  # no hace falta descargar lo anterior
        self.flush(d)
        self.assertEqual(parent.contents[101], b"x")

    def test_failed_upload_stays_visible_until_app_uploads_it(self):
        """0.19.1: si la subida falla, el archivo sigue en T: (copia local) y no desaparece."""
        import json

        d, parent = self.make({1: ("/a.txt", b"v1")})
        parent.fail.add("/a.txt")
        fh = d.open("/a.txt", os.O_WRONLY | os.O_TRUNC)
        d.write("/a.txt", b"v2", 0, fh)
        d.release("/a.txt", fh)
        d.flush_ready(idle=0)
        self.assertTrue(self.wait(lambda: d.staged["/a.txt"]["state"] == "failed"))
        self.assertIn("/a.txt", d.nodes)
        fh = d.open("/a.txt", os.O_RDONLY)
        self.assertEqual(d.read("/a.txt", 10, 0, fh), b"v2")  # se sigue pudiendo abrir
        d.release("/a.txt", fh)
        pend = list((self.tmp / "Pendientes").glob("*/ruta.json"))
        self.assertEqual(len(pend), 1)
        info = json.loads(pend[0].read_text())
        self.assertEqual((info["reemplaza"], info["fallido"]), (1, True))
        d.flush_ready(idle=0)  # el disco no lo reintenta por su cuenta (lo hace la app)
        self.assertEqual(len(parent.ops("replace")), 1)
        # la app lo sube desde Pendientes: la sincronización muestra la versión de Telegram
        import shutil

        shutil.rmtree(pend[0].parent)
        d.apply_items({5: meta("a.txt", b"v2")})
        self.assertEqual(d.nodes["/a.txt"][0], 5)
        self.assertEqual(d.staged, {})

    # ---------------------------------------------------------------- mover
    def test_move_between_folders(self):
        d, parent = self.make({1: ("/A/x.txt", b"1"), 2: ("/B/y.txt", b"2")})
        d.rename("/A/x.txt", "/B/x.txt")
        self.assertIn("/B/x.txt", d.nodes)
        self.assertEqual(d.nodes["/B/x.txt"][1]["folder"], ["B"])
        d.rename("/B", "/A/B")
        self.assertIn("/A/B/y.txt", d.nodes)
        with self.assertRaises(OSError) as e:
            d.rename("/A", "/A/B/A")
        self.assertEqual(e.exception.errno, errno.EINVAL)

    def test_live_sync_keeps_local_work(self):
        d, parent = self.make({1: ("/a.txt", b"1")})
        fh = d.create("/local.txt", 0o644)
        d.release("/local.txt", fh)
        d.apply_items({2: meta("de_otro_equipo.txt", b"zz", ["Nueva"])})
        self.assertIn("/Nueva/de_otro_equipo.txt", d.nodes)
        self.assertNotIn("/a.txt", d.nodes)  # se borró en otro equipo
        self.assertIn("/local.txt", d.nodes)  # lo que aún no sube se conserva


if __name__ == "__main__":
    unittest.main()


class DownloadBlocksTests(unittest.TestCase):
    """Proceso principal: descarga de un rango con Telethon (iter_download)."""

    def test_range_written_at_offset(self):
        data = os.urandom(3 * BLOCK + 99)

        class Client:
            def __init__(self):
                self.kw = None

            async def get_messages(self, channel, ids):
                return NS(document=NS(size=len(data)))

            def iter_download(self, document, offset, limit, chunk_size, request_size, file_size):
                self.kw = dict(offset=offset, limit=limit, chunk_size=chunk_size, request_size=request_size)

                async def gen():
                    pos = offset
                    for _ in range(limit):
                        chunk = data[pos : pos + chunk_size]
                        if not chunk:
                            return
                        yield chunk
                        pos += chunk_size

                return gen()

        part = Path(tempfile.mkdtemp()) / "parcial.bin"
        part.write_bytes(b"\0" * len(data))
        client = Client()
        n = asyncio.run(D.download_blocks(client, None, 1, {"size": len(data)}, 2 * BLOCK, 4, part))
        self.assertEqual(n, BLOCK + 99)
        self.assertEqual(part.read_bytes()[2 * BLOCK :], data[2 * BLOCK :])
        self.assertEqual(client.kw, dict(offset=2 * BLOCK, limit=2, chunk_size=BLOCK, request_size=BLOCK))
        for bad in ((5, 1), (BLOCK * 9, 1), (0, 0), (0, 99)):
            with self.assertRaises(ValueError):
                asyncio.run(D.download_blocks(client, None, 1, {"size": len(data)}, bad[0], bad[1], part))
