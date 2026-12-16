"""0.17.0: pruebas del Controller (lógica sin interfaz)."""

import sys, types, asyncio, tempfile, os, hashlib, unittest
from pathlib import Path
from types import SimpleNamespace as NS

try:
    import telethon  # noqa: F401
except ImportError:  # entorno de pruebas sin Telethon: módulos mínimos
    for name in ("telethon", "telethon.tl", "telethon.tl.functions", "telethon.tl.functions.channels"):
        sys.modules[name] = types.ModuleType(name)
    sys.modules["telethon"].TelegramClient = object
    sys.modules["telethon"].errors = NS(FloodWaitError=Exception)
    sys.modules["telethon.tl.functions.channels"].CreateChannelRequest = object
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp())
from skynet import controller, core
from skynet.controller import Controller
from skynet.storage import collect, IndexCache


class Client:
    def __init__(self, index=None):
        self.skynet_index = index

    def iter_messages(self, ch, reverse=False, min_id=0, **kw):
        async def gen():
            ms = [m for m in ch.messages if m.id > min_id]
            for m in ms if reverse else list(reversed(ms)):
                yield m

        return gen()

    async def send_message(self, ch, text, **kw):
        ch.messages.append(NS(id=len(ch.messages) + 1, message=text, document=None))

    async def send_file(self, ch, path, caption, progress_callback=None, **kw):
        size = Path(path).stat().st_size
        ch.messages.append(NS(id=len(ch.messages) + 1, message=caption, document=NS(size=size)))
        return ch.messages[-1]

    async def edit_message(self, ch, i, text, **kw):
        ch.messages[i - 1].message = text


def fake(cached=False):
    ch = NS(id=7, messages=[])
    sy = NS(id=8, messages=[])
    index = IndexCache(Path(tempfile.mkdtemp()) / "i.sqlite") if cached else None
    s = NS(
        client=Client(index), channel=ch, system=sy, items={}, transfer=lambda a, b: None, ui=lambda f: None
    )

    async def scan(full=False):
        s.items = await collect(s.client, ch, sy, full=full)

    s.scan = scan
    return s


class ControllerTests(unittest.TestCase):
    def check_upload(self, cached):
        s = fake(cached)
        d = Path(tempfile.mkdtemp())
        f = d / "a.txt"
        f.write_text("hola")
        g = d / "b.txt"
        g.write_text("x")
        asyncio.run(Controller.send(s, [str(f)], ["Docs"]))
        self.assertEqual([m["name"] for m in s.items.values()], ["a.txt"])
        with self.assertRaises(FileExistsError) as e:
            asyncio.run(Controller.send(s, [str(f), str(g)], ["Docs"]))
        self.assertIn("Subidos: 1", str(e.exception))
        h = d / "A2.TXT"
        h.write_text("otro")
        asyncio.run(Controller.send(s, [str(f)], ["Otra"]))
        self.assertEqual(len(s.items), 3)

    def test_upload_dedup(self):
        self.check_upload(False)

    def test_upload_dedup_with_index(self):
        self.check_upload(True)

    def test_folder(self):
        s = fake(True)
        asyncio.run(Controller.create_folder(s, "Fotos", []))
        asyncio.run(Controller.create_folder(s, "2026", ["Fotos"]))
        with self.assertRaises(FileExistsError):
            asyncio.run(Controller.create_folder(s, "fotos", []))
        with self.assertRaises(FileNotFoundError):
            asyncio.run(Controller.create_folder(s, "X", ["NoExiste"]))
        with self.assertRaises(ValueError):
            asyncio.run(Controller.create_folder(s, "mal:nombre", []))
        self.assertEqual(len(s.system.messages), 2)

    def test_open_index_recovers_corrupt_file(self):
        bad = Path(tempfile.mkdtemp()) / "roto.sqlite"
        bad.write_bytes(b"basura" * 100)
        self.assertIsInstance(controller.open_index(bad), IndexCache)

    def test_dialogs_installed_by_ui(self):
        marker = NS()
        controller.install_dialogs(marker, marker, marker)
        self.assertIs(controller.messagebox, marker)
        controller.install_dialogs(None, None, None)

    def test_download_without_hard_links(self):
        dest = tempfile.mkdtemp()
        data = b"contenido" * 1000
        meta = dict(name="x.bin", size=len(data), sha256=hashlib.sha256(data).hexdigest())

        class C:
            async def download_media(self, msg, file, progress_callback=None):
                Path(file).write_bytes(data)

        real = os.link

        def nolink(a, b):
            raise OSError(1, "no hard links")

        core.os.link = nolink
        try:
            t = asyncio.run(core.download_verified(C(), None, meta, dest, None))
        finally:
            core.os.link = real
        self.assertEqual(Path(t).read_bytes(), data)
        with self.assertRaises(FileExistsError):
            asyncio.run(core.download_verified(C(), None, meta, dest, None))


class PackageTests(unittest.TestCase):
    def test_no_tkinter_left(self):
        root = Path(__file__).resolve().parents[1]
        for f in list((root / "skynet").glob("*.py")) + [root / "app.py"]:
            self.assertNotIn("tkinter", f.read_text(encoding="utf-8"), f.name)

    def test_versions_match(self):
        import json, skynet
        from skynet import drive

        root = Path(__file__).resolve().parents[1]
        v = json.loads((root / "version.json").read_text())["version"]
        self.assertEqual(skynet.VERSION, v)
        self.assertEqual(drive.VERSION, v)
        # 0.19.3: el título de la ventana toma la versión de skynet.VERSION (antes estaba escrita a mano)
        ui = (root / "skynet" / "ui_qt.py").read_text(encoding="utf-8")
        self.assertIn('setWindowTitle(f"SKYNET Cloud Drive | {VERSION}', ui)

    def test_manifest_lists_every_file(self):
        """Todo módulo del paquete y de las pruebas debe estar en el manifiesto (si no, no se instalaría)."""
        import json

        root = Path(__file__).resolve().parents[1]
        m = root / "manifest.json"
        if not m.exists():
            self.skipTest("manifest.json se genera al empaquetar")
        listed = set(json.loads(m.read_text())["files"])
        actual = {
            p.relative_to(root).as_posix()
            for folder in ("skynet", "tests")
            for p in (root / folder).rglob("*.py")
            if "__pycache__" not in p.parts
        }
        self.assertEqual(actual - listed, set())


if __name__ == "__main__":
    unittest.main()


class TrashAndMoveTests(unittest.TestCase):
    """0.18.0: papelera completa y mover desde la aplicación."""

    def setUp(self):
        import datetime

        self.clock = [datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)]
        outer = self

        class Rich(Client):
            async def send_message(self, ch, text, **kw):
                ch.messages.append(
                    NS(id=len(ch.messages) + 1, message=text, document=None, date=outer.clock[0])
                )

            async def delete_messages(self, ch, ids, revoke=True):
                ch.messages[:] = [m for m in ch.messages if m.id not in ids]

        self.s = fake()
        self.s.client = Rich()
        for name in ("empty_trash", "move_item", "restore_item"):
            setattr(self.s, name, getattr(Controller, name).__get__(self.s))

    def upload(self, path, data=b"x"):
        from skynet.drive import publish_file

        f = Path(tempfile.mkdtemp()) / path.rsplit("/", 1)[-1]
        f.write_bytes(data)
        return asyncio.run(publish_file(self.s.client, self.s.channel, self.s.system, path, f, None))[0]

    def trash(self, path, folder=False):
        from skynet.drive import publish_trash

        asyncio.run(publish_trash(self.s.client, self.s.channel, self.s.system, path, folder))

    def test_empty_trash_all_and_older_than(self):
        import datetime

        a = self.upload("/a.txt", b"a")
        self.upload("/b.txt", b"b")
        self.trash("/a.txt")
        self.clock[0] += datetime.timedelta(days=40)
        self.trash("/b.txt")
        with unittest.mock.patch("time.time", return_value=self.clock[0].timestamp() + 60):
            self.assertEqual(asyncio.run(self.s.empty_trash(30)), 1)  # solo el de hace 40 días
        _, trash = asyncio.run(collect(self.s.client, self.s.channel, self.s.system, True))
        self.assertNotIn(a, trash)
        self.assertEqual(len(trash), 1)
        self.assertEqual(asyncio.run(self.s.empty_trash()), 1)

    def test_restore_folder_with_contents(self):
        from skynet.drive import publish_folder

        asyncio.run(publish_folder(self.s.client, self.s.channel, self.s.system, "/Fotos"))
        x = self.upload("/Fotos/x.jpg", b"x")
        self.trash("/Fotos/x.jpg")
        self.trash("/Fotos", True)
        _, trash = asyncio.run(collect(self.s.client, self.s.channel, self.s.system, True))
        folder_id = next(i for i, m in trash.items() if m["kind"] == "folder")
        asyncio.run(self.s.restore_item(folder_id))
        active = asyncio.run(collect(self.s.client, self.s.channel, self.s.system))
        self.assertIn(x, active)

    def test_move_item(self):
        from skynet.drive import publish_folder

        asyncio.run(publish_folder(self.s.client, self.s.channel, self.s.system, "/Destino"))
        i = self.upload("/Origen/doc.pdf")
        asyncio.run(self.s.move_item(["Origen", "doc.pdf"], ["Destino"]))
        self.assertEqual(self.s.items[i]["folder"], ["Destino"])


import unittest.mock  # noqa: E402


class EventQueueTests(unittest.TestCase):
    """0.18.3: una ventana modal abierta desde un evento no debe congelar la cola de eventos."""

    def test_modal_dialog_keeps_queue_running(self):
        import queue

        scheduled = []
        s = NS(events=queue.Queue(), r=NS(after=lambda ms, fn: scheduled.append(fn)))
        s.poll = Controller.poll.__get__(s)
        seen = []

        def modal_dialog():
            # Simula d.exec(): Qt sigue atendiendo temporizadores mientras la ventana está abierta.
            s.ui(lambda: seen.append("miniatura"))
            s.ui(lambda: seen.append("listo"))
            for _ in range(3):
                if scheduled:
                    scheduled.pop(0)()
            seen.append("ventana cerrada")

        s.ui = lambda fn: s.events.put(fn)
        s.ui(modal_dialog)
        s.poll()
        self.assertEqual(seen, ["miniatura", "listo", "ventana cerrada"])
        self.assertEqual(len(scheduled), 1)  # un solo ciclo de sondeo activo


class ReconnectTests(unittest.TestCase):
    """0.19.1: si se cae la red y Telethon se rinde, la app vuelve a conectar sola."""

    def test_reconnects_and_pauses_background_work(self):
        import asyncio as aio, threading, time

        loop = aio.new_event_loop()
        thread = threading.Thread(target=loop.run_forever, daemon=True)
        thread.start()
        state = {"up": False, "connects": 0}

        async def connect():
            state["connects"] += 1
            state["up"] = True

        messages = []
        s = NS(
            channel=NS(id=1),
            client=NS(is_connected=lambda: state["up"], connect=connect),
            loop=loop,
            status=NS(set=messages.append),
        )
        tick = Controller.reconnect_tick.__get__(s)
        self.assertTrue(tick())  # sin conexión: reintentos y sincronización en pausa
        for _ in range(100):
            if state["up"]:
                break
            time.sleep(0.01)
        self.assertEqual(state["connects"], 1)
        self.assertFalse(tick())  # conectado otra vez
        self.assertEqual(
            messages, ["Sin conexión con Telegram; reconectando…", "Conexión con Telegram restablecida"]
        )
        self.assertFalse(Controller.reconnect_tick(NS(channel=None, client=None)))
        loop.call_soon_threadsafe(loop.stop)
