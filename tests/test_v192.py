"""0.19.2: subida rápida en paralelo, cancelar, reanudar trozos, limpieza de Pendientes y arranque."""

import asyncio, json, os, sys, tempfile, time, types, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

try:
    import telethon  # noqa: F401
except ImportError:  # entorno de pruebas sin Telethon: módulos mínimos
    for name in ("telethon", "telethon.tl", "telethon.tl.functions", "telethon.tl.functions.channels"):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules["telethon"].TelegramClient = object
    sys.modules["telethon"].errors = NS(FloodWaitError=Exception)
    sys.modules["telethon.tl.functions.channels"].CreateChannelRequest = object
if "telethon.tl.functions.upload" not in sys.modules:
    try:
        import telethon.tl.functions.upload  # noqa: F401
    except ImportError:
        up = sys.modules["telethon.tl.functions.upload"] = types.ModuleType("telethon.tl.functions.upload")
        ty = sys.modules["telethon.tl.types"] = types.ModuleType("telethon.tl.types")

        class SaveBigFilePartRequest:
            def __init__(self, file_id, file_part, file_total_parts, bytes):
                self.file_id, self.file_part, self.file_total_parts, self.bytes = (
                    file_id,
                    file_part,
                    file_total_parts,
                    bytes,
                )

        class InputFileBig:
            def __init__(self, id, parts, name):
                self.id, self.parts, self.name = id, parts, name

        class DocumentAttributeFilename:
            def __init__(self, file_name):
                self.file_name = file_name

        up.SaveBigFilePartRequest = SaveBigFilePartRequest
        ty.InputFileBig = InputFileBig
        ty.DocumentAttributeFilename = DocumentAttributeFilename

os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp())
from skynet import core, drive as D
from skynet.controller import Controller
from skynet.storage import collect, PART_MARK

SMALL = 2 * D.BLOCK


class FastTelegram:
    """Telegram simulado que acepta la subida por partes (client(SaveBigFilePartRequest))."""

    def __init__(self):
        self.c = NS(id=5, messages=[])
        self.s = NS(id=6, messages=[])
        self.parts = {}
        self.blobs = {}
        self.deleted = []
        self.inflight = self.max_inflight = 0
        self.saved = 0
        self.fail_on_doc = None  # número de trozo cuyo envío falla por "red"
        self.sent_docs = 0

    async def __call__(self, req):
        self.inflight += 1
        self.max_inflight = max(self.max_inflight, self.inflight)
        await asyncio.sleep(0.001)
        self.inflight -= 1
        self.parts.setdefault(req.file_id, {})[req.file_part] = req.bytes
        self.saved += 1
        return True

    def iter_messages(self, ch, reverse=False, **kw):
        async def gen():
            for m in ch.messages if reverse else list(reversed(ch.messages)):
                yield m

        return gen()

    async def send_message(self, ch, text, **kw):
        ch.messages.append(NS(id=self._next(), message=text, document=None))

    def _next(self):
        return max([m.id for m in self.c.messages + self.s.messages] + self.deleted + [0]) + 1

    async def send_file(self, ch, handle, caption, progress_callback=None, attributes=None, **kw):
        if self.fail_on_doc and caption.startswith(PART_MARK):
            if json.loads(caption[len(PART_MARK) :])["n"] == self.fail_on_doc:
                raise ConnectionError("sin red")
        if isinstance(handle, str):
            data = Path(handle).read_bytes()
        else:
            got = self.parts.pop(handle.id)
            assert sorted(got) == list(range(handle.parts)), "faltan partes"
            data = b"".join(got[n] for n in range(handle.parts))
            assert attributes and attributes[0].file_name == handle.name
        self.sent_docs += 1
        i = self._next()
        self.blobs[i] = data
        ch.messages.append(NS(id=i, message=caption, document=NS(size=len(data))))
        return ch.messages[-1]

    async def edit_message(self, ch, i, text, **kw):
        next(m for m in ch.messages if m.id == i).message = text

    async def delete_messages(self, ch, ids, revoke=True):
        self.deleted += list(ids)
        ch.messages[:] = [m for m in ch.messages if m.id not in ids]

    async def get_messages(self, ch, ids):
        return next((m for m in ch.messages if m.id == ids), None)


class Base(unittest.TestCase):
    def setUp(self):
        patches = [
            mock.patch.object(core, "PART", SMALL),
            mock.patch.object(D, "PART", SMALL),
            mock.patch.object(D, "LIMIT", SMALL),
            mock.patch.object(core, "MAX_FILE", 25 * SMALL),
            mock.patch.object(D, "MAX_FILE", 25 * SMALL),
            mock.patch.object(D, "RESILIENCE_WINDOW", 0),
            mock.patch.object(D, "FAST_PART", 64 * 1024),
            mock.patch.object(D, "FAST_MIN", 100 * 1024),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.t = FastTelegram()
        self.root = Path(tempfile.mkdtemp())

    def pending(self, path, data, age=3600, **extra):
        d = self.root / os.urandom(8).hex()
        (d / "data").mkdir(parents=True)
        f = d / "data" / path.rsplit("/", 1)[-1]
        f.write_bytes(data)
        (d / "ruta.json").write_text(json.dumps(dict(path=path, **extra)))
        t = time.time() - age
        os.utime(f, (t, t))
        os.utime(d / "data", (t, t))
        return d, f

    def publish(self, path, local, progress=None):
        return asyncio.run(
            D.publish_file(self.t, self.t.c, self.t.s, path, local, progress or (lambda a, b: None))
        )


class FastUploadTests(Base):
    def test_single_file_in_parallel_parts(self):
        data = os.urandom(SMALL - 1000)  # bajo el límite: un solo documento
        f = self.root / "video.mp4"
        f.write_bytes(data)
        seen = []
        i, meta = self.publish("/video.mp4", f, lambda a, b: seen.append((a, b)))
        self.assertEqual(self.t.blobs[i], data)
        self.assertGreater(self.t.max_inflight, 1)  # varias partes a la vez
        self.assertEqual(seen[-1], (len(data), len(data)))
        self.assertEqual(asyncio.run(collect(self.t, self.t.c, self.t.s))[i]["sha256"], meta["sha256"])

    def test_multipart_without_temporary_copies(self):
        data = os.urandom(5 * D.BLOCK + 77)
        f = self.root / "w.iso"
        f.write_bytes(data)
        with mock.patch.object(D.tempfile, "mkdtemp", side_effect=AssertionError("copia temporal")):
            i, meta = self.publish("/w.iso", f)
        self.assertEqual(len(meta["parts"]), 3)
        self.assertEqual(b"".join(self.t.blobs[j] for j in meta["parts"]), data)

    def test_small_file_uses_normal_upload(self):
        f = self.root / "nota.txt"
        f.write_bytes(b"hola")
        i, _ = self.publish("/nota.txt", f)
        self.assertEqual(self.t.saved, 0)
        self.assertEqual(self.t.blobs[i], b"hola")


class CancelTests(Base):
    def test_cancel_pending_upload_cleans_everything(self):
        d, f = self.pending("/ISO/w.iso", os.urandom(5 * D.BLOCK))

        def progress(a, b):
            if a > SMALL:  # ya hay un trozo completo en Telegram
                self.assertEqual(len(D.active_uploads()), 1)
                D.cancel_uploads(d)

        with self.assertRaises(D.UploadCancelled):
            self.publish("/ISO/w.iso", f, progress)
        self.assertFalse(d.exists())  # copia local descartada
        self.assertEqual(self.t.c.messages, [])  # trozos borrados del canal
        self.assertEqual(self.t.s.messages, [])
        self.assertEqual(D.active_uploads(), [])

    def test_cancel_from_drive_hides_file_in_T(self):
        drive = D.Drive.__new__(D.Drive)
        drive.lock = __import__("threading").RLock()
        gone = self.root / "ya-no-existe"
        entry = {"directory": gone, "state": "uploading"}
        drive.staged = {"/a.iso": entry}
        drive.nodes = {"/a.iso": (None, {})}
        future = NS(result=lambda: (_ for _ in ()).throw(RuntimeError("Subida cancelada")))
        drive.uploaded("/a.iso", entry, future)
        self.assertEqual(drive.staged, {})
        self.assertEqual(drive.nodes, {})

    def test_retry_counts_cancelled(self):
        d, f = self.pending("/b.bin", os.urandom(SMALL // 2))
        original = D._send_single

        async def cancelled(*a, **k):
            D.cancel_uploads()
            return await original(*a, **k)

        with mock.patch.object(D, "_send_single", cancelled):
            r = asyncio.run(D.retry_pending(self.t, self.t.c, self.t.s, self.root, lambda a, b: None))
        self.assertEqual(r.get("cancelados"), 1)
        self.assertFalse(d.exists())


class ResumeTests(Base):
    def test_resume_from_last_confirmed_part(self):
        data = os.urandom(5 * D.BLOCK + 9)
        d, f = self.pending("/ISO/w.iso", data)
        self.t.fail_on_doc = 3
        r = asyncio.run(D.retry_pending(self.t, self.t.c, self.t.s, self.root, lambda a, b: None))
        self.assertEqual(r["fallidos"], 1)
        state = json.loads((d / D.RESUME_FILE).read_text())
        self.assertEqual(sorted(state["parts"]), ["1", "2"])
        self.assertEqual(len(self.t.c.messages), 2)  # los dos trozos confirmados se conservan
        self.t.fail_on_doc = None
        before = self.t.sent_docs
        info = json.loads((d / "ruta.json").read_text())
        r = asyncio.run(
            D.retry_pending(self.t, self.t.c, self.t.s, self.root, lambda a, b: None, now=info["proximo"] + 1)
        )
        self.assertEqual(r["subidos"], 1)
        self.assertEqual(self.t.sent_docs - before, 1)  # solo el trozo 3
        files = asyncio.run(collect(self.t, self.t.c, self.t.s))
        (meta,) = files.values()
        self.assertEqual(b"".join(self.t.blobs[j] for j in meta["parts"]), data)
        self.assertFalse(d.exists())

    def test_changed_file_does_not_reuse_parts(self):
        data = os.urandom(5 * D.BLOCK)
        d, f = self.pending("/w.iso", data)
        (d / D.RESUME_FILE).write_text(
            json.dumps({"size": len(data), "sha256": "0" * 64, "parts": {"1": {"id": 99, "sha": "x"}}})
        )
        r = asyncio.run(D.retry_pending(self.t, self.t.c, self.t.s, self.root, lambda a, b: None))
        self.assertEqual(r["subidos"], 1)
        self.assertEqual(self.t.sent_docs, 3)

    def test_discard_deletes_uploaded_parts(self):
        d, f = self.pending("/w.iso", os.urandom(5 * D.BLOCK))
        self.t.fail_on_doc = 2
        asyncio.run(D.retry_pending(self.t, self.t.c, self.t.s, self.root, lambda a, b: None))
        self.assertEqual(len(self.t.c.messages), 1)
        self.assertEqual(asyncio.run(D.discard_pending(self.t, self.t.c, d)), "descartado")
        self.assertEqual(self.t.c.messages, [])
        self.assertFalse(d.exists())

    def test_sha_is_computed_once(self):
        d, f = self.pending("/w.iso", os.urandom(5 * D.BLOCK))
        self.t.fail_on_doc = 1
        calls = []
        real = D.digest
        with mock.patch.object(D, "digest", lambda p: calls.append(p) or real(p)):
            asyncio.run(D.retry_pending(self.t, self.t.c, self.t.s, self.root, lambda a, b: None))
            self.t.fail_on_doc = None
            info = json.loads((d / "ruta.json").read_text())
            asyncio.run(
                D.retry_pending(
                    self.t, self.t.c, self.t.s, self.root, lambda a, b: None, now=info["proximo"] + 1
                )
            )
        self.assertEqual(len(calls), 1)
        self.assertFalse(d.exists())


class PendingTests(Base):
    def test_empty_and_marked_vacio_are_removed(self):
        a, _ = self.pending("/a.iso", b"", estado="vacio")
        b, _ = self.pending("/b.txt", b"x")
        ready = D.pending_ready(self.root)
        self.assertFalse(a.exists())
        self.assertEqual([x[0] for x in ready], [b])

    def test_broken_folders(self):
        old_empty = self.root / "roto1"
        (old_empty / "data").mkdir(parents=True)
        old_data = self.root / "roto2"
        (old_data / "data").mkdir(parents=True)
        (old_data / "data" / "x.bin").write_bytes(b"importante")
        new_empty = self.root / "roto3"
        (new_empty / "data").mkdir(parents=True)
        t = time.time() - 2 * D.STALE_BROKEN
        for d in (old_empty, old_data):
            os.utime(d, (t, t))
        D.pending_ready(self.root)
        self.assertFalse(old_empty.exists())
        self.assertTrue(old_data.exists())  # tiene datos: nunca se borra solo
        self.assertTrue(new_empty.exists())  # puede estar creándose ahora

    def test_list_and_retry_now(self):
        d, _ = self.pending("/a.txt", b"abc", proximo=time.time() + 600, intentos=2)
        (row,) = D.pending_list(self.root)
        self.assertEqual((row["path"], row["size"], row["state"]), ("/a.txt", 3, "esperando reintento"))
        self.assertEqual(D.retry_now(self.root), 1)
        self.assertEqual(D.pending_list(self.root)[0]["state"], "en cola")
        self.assertEqual([x[0] for x in D.pending_ready(self.root)], [d])

    def test_clean_stale_parts(self):
        tmp = Path(tempfile.mkdtemp())
        old = tmp / "skynet-trozos-viejo"
        old.mkdir()
        (old / "w.iso.parte01").write_bytes(b"1234")
        t = time.time() - 3600
        os.utime(old, (t, t))
        fresh = tmp / "skynet-trozos-nuevo"
        fresh.mkdir()
        with mock.patch.object(D.tempfile, "gettempdir", lambda: str(tmp)):
            self.assertEqual(D.clean_stale_parts(), 4)
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())


class AppTests(unittest.TestCase):
    def test_keep_awake_nests(self):
        calls = []
        with mock.patch.object(core, "_set_awake", calls.append):
            with core.keep_awake():
                with core.keep_awake():
                    pass
                self.assertEqual(calls, [True])
        self.assertEqual(calls, [True, False])

    def test_retry_waits_for_mount_and_does_not_block(self):
        s = NS(
            channel=NS(id=1),
            busy=False,
            retrying=False,
            retry_after=0,
            mount_auto=True,
            mount_attempted=False,
            disk_active=lambda: False,
            status=NS(set=lambda m: None),
        )
        Controller.retry_tick(s)
        self.assertFalse(s.retrying)  # T: todavía no se montó: espera
        self.assertFalse(s.busy)

    def test_requirements_include_cryptg(self):
        text = (Path(__file__).resolve().parents[1] / "requirements.txt").read_text()
        self.assertIn("cryptg", text)


if __name__ == "__main__":
    unittest.main()
