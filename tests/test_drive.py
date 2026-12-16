import unittest
from types import SimpleNamespace
from skynet.drive import Drive


class Tests(unittest.TestCase):
    def test_tree(self):
        d = Drive(
            SimpleNamespace(
                items={
                    1: dict(folder=["Fotos"], name="a.jpg", kind="file", size=10),
                    2: dict(folder=["Fotos"], name="a.jpg", kind="file", size=20),
                }
            )
        )
        try:
            self.assertEqual(d.readdir("/", 0), [".", "..", "Fotos"])
            self.assertEqual(d.getattr("/fotos/a.jpg")["st_size"], 10)
            self.assertEqual(len(d.readdir("/Fotos", 0)), 4)
        finally:
            d.close()

    def test_root_paths_and_access(self):
        import os

        d = Drive(SimpleNamespace(items={1: dict(folder=["Fotos"], name="a.jpg", kind="file", size=10)}))
        try:
            for path in ("/", "", "\\", b"/"):
                self.assertEqual(d.readdir(path, 0), [".", "..", "Fotos"])
            self.assertEqual(d.access("/Fotos/", os.R_OK), 0)
            self.assertEqual(d.access("/", os.W_OK), 0)
            self.assertEqual(d.access("/Fotos/a.jpg", os.W_OK), 0)
            self.assertTrue(d.getattr("/Fotos/a.jpg")["st_mode"] & 0o200)
            self.assertEqual(d.getattr("/")["st_mtime"], d.getattr("/")["st_mtime"])
        finally:
            d.close()

    def test_mkdir_confirmed_and_failed(self):
        import asyncio, threading, errno

        loop = asyncio.new_event_loop()
        t = threading.Thread(target=loop.run_forever)
        t.start()

        class Client:
            async def request(self, op, path):
                assert op == "mkdir"
                if path.endswith("Falla"):
                    raise RuntimeError("test")

        d = Drive(SimpleNamespace(items={}, loop=loop, client=Client()))
        try:
            self.assertEqual(d.mkdir("/Prueba", 0o755), 0)
            self.assertEqual(d.mkdir("/prueba/Sub", 0o755), 0)
            self.assertIn("Sub", d.readdir("/Prueba", 0))
            with self.assertRaises(OSError) as e:
                d.mkdir("/PRUEBA", 0o755)
            self.assertEqual(e.exception.errno, errno.EEXIST)
            with self.assertRaises(OSError):
                d.mkdir("/Falla", 0o755)
            self.assertNotIn("/Falla", d.nodes)
            with self.assertRaises(OSError):
                d.open("/Prueba", 2)
        finally:
            d.close()
            loop.call_soon_threadsafe(loop.stop)
            t.join()
            loop.close()

    def test_remote_folder_persistence(self):
        import asyncio
        from skynet.drive import publish_folder
        from skynet.storage import collect
        from tests.test_storage import Client

        class Writer(Client):
            async def send_message(self, channel, text, **kw):
                channel.messages.append(
                    SimpleNamespace(id=len(channel.messages) + 1, message=text, document=False)
                )

        c = SimpleNamespace(id=5, messages=[])
        s = SimpleNamespace(messages=[])
        client = Writer()

        async def run():
            await publish_folder(client, c, s, "/Prueba")
            await publish_folder(client, c, s, "/prueba")
            await publish_folder(client, c, s, "/Prueba/Sub")
            self.assertEqual(len(s.messages), 2)
            data = await collect(client, c, s)
            self.assertEqual(data[-2]["folder"], ["Prueba"])
            with self.assertRaises(FileNotFoundError):
                await publish_folder(client, c, s, "/Missing/Sub")

        asyncio.run(run())

    def test_remove_confirmed_and_failed(self):
        import asyncio, threading, errno

        loop = asyncio.new_event_loop()
        t = threading.Thread(target=loop.run_forever)
        t.start()

        class Client:
            async def request(self, op, path, folder):
                assert op == "trash"
                if path.endswith("fail.txt"):
                    raise RuntimeError("network")

        d = Drive(
            SimpleNamespace(
                items={
                    1: dict(folder=["A"], name="ok.txt", kind="file", size=5),
                    2: dict(folder=[], name="fail.txt", kind="file", size=5),
                },
                loop=loop,
                client=Client(),
            )
        )
        try:
            with self.assertRaises(OSError) as e:
                d.rmdir("/A")
            self.assertEqual(e.exception.errno, errno.ENOTEMPTY)
            with self.assertRaises(OSError):
                d.unlink("/fail.txt")
            self.assertIn("/fail.txt", d.nodes)
            import io

            d.handles[77] = io.BytesIO(b"hello")
            d.unlink("/A/ok.txt")
            self.assertNotIn("/A/ok.txt", d.nodes)
            self.assertEqual(d.read("/A/ok.txt", 5, 0, 77), b"hello")
            d.release("/A/ok.txt", 77)
            d.rmdir("/A")
            self.assertNotIn("/A", d.nodes)
        finally:
            d.close()
            loop.call_soon_threadsafe(loop.stop)
            t.join()
            loop.close()


class PersistentCacheTests(unittest.TestCase):
    def test_prune_preserves_pending_and_active_link(self):
        import tempfile, os
        from pathlib import Path
        from skynet.drive import prune_cache

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / ("a" * 64 + ".bin")
            b = root / ("b" * 64 + ".bin")
            a.write_bytes(b"abc")
            b.write_bytes(b"def")
            os.utime(a, (1, 1))
            pinned = root / "active"
            os.link(a, pinned)
            pending = root / "Pendientes"
            pending.mkdir()
            (pending / "file").write_bytes(b"keep")
            prune_cache(root, 3, b)
            self.assertFalse(a.exists())
            self.assertTrue(b.exists())
            self.assertEqual(pinned.read_bytes(), b"abc")
            self.assertEqual((pending / "file").read_bytes(), b"keep")


class PendingRetryTests(unittest.TestCase):
    """0.16.0: cola de reintento de Pendientes."""

    def setUp(self):
        import tempfile
        from unittest import mock
        from skynet import drive as D

        patcher = mock.patch.object(D, "RESILIENCE_WINDOW", 0)  # corte "permanente": sin esperar 1 h
        patcher.start()
        self.addCleanup(patcher.stop)
        from pathlib import Path

        self.root = Path(tempfile.mkdtemp()) / "Pendientes"
        self.root.mkdir()
        self.c = SimpleNamespace(id=5, messages=[])
        self.s = SimpleNamespace(id=6, messages=[])

        class Client:
            uploads = 0
            fail = False

            def iter_messages(self, entity, reverse=False, **kw):
                async def gen():
                    for m in entity.messages if reverse else list(reversed(entity.messages)):
                        yield m

                return gen()

            async def send_message(self, entity, text, **kw):
                entity.messages.append(
                    SimpleNamespace(id=len(entity.messages) + 1, message=text, document=None)
                )
                return entity.messages[-1]

            async def send_file(self, entity, path, caption, progress_callback=None, **kw):
                if self.fail:
                    raise ConnectionError("sin red")
                self.uploads += 1
                size = Path(path).stat().st_size
                entity.messages.append(
                    SimpleNamespace(
                        id=len(entity.messages) + 1, message=caption, document=SimpleNamespace(size=size)
                    )
                )
                return entity.messages[-1]

            async def edit_message(self, entity, i, text, **kw):
                entity.messages[i - 1].message = text

        self.client = Client()

    def pending(self, path, data, age=3600, **extra):
        import json, os, time, uuid

        d = self.root / uuid.uuid4().hex
        (d / "data").mkdir(parents=True)
        f = d / "data" / path.rsplit("/", 1)[-1]
        f.write_bytes(data)
        (d / "ruta.json").write_text(json.dumps(dict(path=path, **extra)))
        t = time.time() - age
        os.utime(f, (t, t))
        os.utime(d / "data", (t, t))
        return d

    def run_retry(self, **kw):
        import asyncio
        from skynet.drive import retry_pending

        return asyncio.run(retry_pending(self.client, self.c, self.s, self.root, lambda a, b: None, **kw))

    def names(self):
        import asyncio
        from skynet.storage import collect

        return sorted(
            "/".join(m["folder"] + [m["name"]])
            for m in asyncio.run(collect(self.client, self.c, self.s)).values()
        )

    def test_upload_dedupe_and_conflict(self):
        a = self.pending("/Docs/a.txt", b"uno")
        self.assertEqual(self.run_retry()["subidos"], 1)
        self.assertFalse(a.exists())
        b = self.pending("/Docs/a.txt", b"uno")
        r = self.run_retry()
        self.assertEqual(r["ya_estaban"], 1)
        self.assertFalse(b.exists())
        self.assertEqual(self.client.uploads, 1)
        self.pending("/Docs/a.txt", b"otro contenido")
        r = self.run_retry()
        self.assertEqual(r["renombrados"], 1)
        self.assertEqual(self.names(), ["Docs/a (recuperado 1).txt", "Docs/a.txt"])

    def test_backoff_and_mount_rules(self):
        import json, time
        from skynet.drive import pending_ready, mark_failed

        d = self.pending("/x.bin", b"abc")
        self.client.fail = True
        r = self.run_retry()
        self.assertEqual(r["fallidos"], 1)
        info = json.loads((d / "ruta.json").read_text())
        self.assertEqual(info["intentos"], 1)
        self.assertGreater(info["proximo"], time.time())
        self.assertEqual(pending_ready(self.root), [])  # espera antes del próximo intento
        self.assertEqual(len(pending_ready(self.root, now=info["proximo"] + 1)), 1)
        self.assertEqual(
            pending_ready(self.root, now=info["proximo"] + 1, inflight={str(d)}), []
        )  # subida en curso
        fresh = self.pending("/nuevo.bin", b"zz", age=0)
        mounted = time.time() - 60
        self.assertNotIn(
            fresh, [x[0] for x in pending_ready(self.root, mounted_since=mounted)]
        )  # escrito con T: montado
        mark_failed(fresh)
        self.assertIn(
            fresh, [x[0] for x in pending_ready(self.root, mounted_since=mounted)]
        )  # fallido: ya se puede
        self.client.fail = False
        r = self.run_retry(now=info["proximo"] + 1)
        self.assertEqual(r["subidos"], 2)

    def test_empty_file_is_cleaned_up(self):
        """0.19.1: un pendiente vacío (p. ej. una copia rechazada al empezar) se borra solo.
        0.19.2: lo borra la revisión de pendientes, sin contarlo como intento fallido."""
        d = self.pending("/vacio.txt", b"")
        self.assertEqual(self.run_retry()["fallidos"], 0)
        from skynet.drive import pending_ready

        self.assertEqual(pending_ready(self.root), [])
        self.assertFalse(d.exists())


class LogRotationTests(unittest.TestCase):
    def test_rotate(self):
        import tempfile
        from pathlib import Path
        from skynet.core import rotate_log

        p = Path(tempfile.mkdtemp()) / "app.log"
        for i in range(5):
            p.write_bytes(bytes([65 + i]) * 20)
            self.assertTrue(rotate_log(p, 10, 3))
        self.assertFalse(p.exists())
        self.assertEqual(sorted(x.name for x in p.parent.iterdir()), ["app.log.1", "app.log.2", "app.log.3"])
        self.assertEqual(p.with_name("app.log.1").read_bytes()[:1], b"E")
        p.write_bytes(b"x")
        self.assertFalse(rotate_log(p, 10, 3))
