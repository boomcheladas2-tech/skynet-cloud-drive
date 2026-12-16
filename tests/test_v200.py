"""0.20.0: subida por varias conexiones con Telegram y ajustes para el ejecutable (.exe)."""

import asyncio, os, sys, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_v192 as base  # noqa: E402  (instala los módulos mínimos de Telethon si faltan)
from skynet import drive as D  # noqa: E402


class Sender:
    def __init__(self, name, fail_after=None):
        self.name, self.fail_after, self.sent, self.closed = name, fail_after, 0, False

    async def disconnect(self):
        self.closed = True


class MultiTelegram(base.FastTelegram):
    def __init__(self):
        super().__init__()
        self.by_lane = {}

    async def _call(self, sender, req):
        if sender.fail_after is not None and sender.sent >= sender.fail_after:
            raise ConnectionError("conexión extra caída")
        sender.sent += 1
        self.by_lane[sender.name] = self.by_lane.get(sender.name, 0) + 1
        return await self(req)


class MultiConnectionTests(base.Base):
    def setUp(self):
        super().setUp()
        self.t = MultiTelegram()

    def run_with(self, senders, data):
        f = self.root / "video.mkv"
        f.write_bytes(data)

        async def fake_open(client, count=None):
            return senders

        with mock.patch.object(D, "_open_senders", fake_open):
            return self.publish("/video.mkv", f)

    def test_parts_go_through_extra_connections(self):
        data = os.urandom(D.LIMIT - 4096)
        senders = [Sender("a"), Sender("b")]
        i, _ = self.run_with(senders, data)
        self.assertEqual(self.t.blobs[i], data)
        self.assertEqual(set(self.t.by_lane), {"a", "b"})  # las dos conexiones extra trabajaron
        self.assertTrue(all(s.closed for s in senders))  # se cierran al terminar

    def test_lost_connection_falls_back_to_main(self):
        data = os.urandom(D.LIMIT - 4096)
        senders = [Sender("a", fail_after=1)]
        with mock.patch.object(D, "RESILIENCE_WINDOW", 60), mock.patch.object(D.asyncio, "sleep", fast_sleep):
            i, _ = self.run_with(senders, data)
        self.assertEqual(self.t.blobs[i], data)
        self.assertTrue(senders[0].closed)

    def test_no_extra_connections_without_telethon_internals(self):
        self.assertEqual(asyncio.run(D._open_senders(NS(session=None))), [])
        with mock.patch.dict(os.environ, {"SKYNET_UNA_CONEXION": "1"}):
            self.assertEqual(asyncio.run(D._open_senders(object())), [])


_real_sleep = asyncio.sleep


async def fast_sleep(seconds, *a, **k):
    await _real_sleep(0)


class FrozenTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]

    def test_installer_files_exist(self):
        for name in ("SKYNET.spec", "SKYNET.iss", "construir.bat"):
            self.assertTrue((self.root / "instalador" / name).is_file(), name)
        iss = (self.root / "instalador" / "SKYNET.iss").read_text(encoding="utf-8-sig")
        self.assertIn("AppMutex=SKYNETCloudDrive", iss)
        self.assertIn("CreateMutexW(None, False, name)", (self.root / "app.py").read_text(encoding="utf-8"))

    def test_probe_root_flag(self):
        import app

        with (
            mock.patch.object(sys, "argv", ["SKYNET.exe", "--probar-raiz"]),
            mock.patch.object(app, "probe_root", return_value=0) as probe,
        ):
            self.assertEqual(app.main(), 0)
            probe.assert_called_once()

    def test_frozen_update_checks_github(self):
        """0.21.0: en la versión .exe, Actualizaciones busca la versión nueva en GitHub."""
        from skynet import controller

        calls = []
        app = NS(busy=False, check_updates=lambda manual=False: calls.append(manual))
        with mock.patch.object(sys, "frozen", True, create=True):
            controller.Controller.apply_update(app, None, False)
        self.assertEqual(calls, [True])


if __name__ == "__main__":
    unittest.main()
