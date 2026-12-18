"""0.20.1: lecturas del índice agrupadas y esperas de Telegram (FloodWait) sin errores en T:."""

import asyncio, json, os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_v192 as base  # noqa: E402,F401  (módulos mínimos de Telethon si faltan)
from skynet import drive as D, storage  # noqa: E402
from skynet.storage import IndexCache, collect  # noqa: E402


class Flood(Exception):
    def __init__(self, seconds):
        super().__init__(f"espera {seconds}")
        self.seconds = seconds


class Client:
    def __init__(self):
        self.c = NS(id=5, messages=[])
        self.s = NS(id=6, messages=[])
        self.reads = 0
        self.floods = []
        self.skynet_index = IndexCache(Path(tempfile.mkdtemp()) / "i.sqlite")

    def iter_messages(self, ch, reverse=False, min_id=0, **kw):
        async def gen():
            self.reads += 1
            if self.floods:
                raise Flood(self.floods.pop(0))
            await asyncio.sleep(0.01)
            for m in [m for m in ch.messages if m.id > min_id]:
                yield m

        return gen()

    def add(self, ch, text, doc=False):
        ch.messages.append(NS(id=len(ch.messages) + 1, message=text, document=doc, date=None))


class SyncTests(unittest.TestCase):
    def test_concurrent_reads_are_grouped(self):
        c = Client()

        async def many():
            await collect(c, c.c, c.s)  # primera lectura completa
            before = c.reads
            await asyncio.gather(*(collect(c, c.c, c.s) for _ in range(20)))
            return c.reads - before

        extra = asyncio.run(many())
        self.assertLessEqual(extra, 10)  # antes: 40 lecturas (2 canales × 20)

    def test_sequential_write_then_read_sees_new_message(self):
        c = Client()

        async def go():
            await collect(c, c.c, c.s)
            c.add(c.c, "SKYNET_FOLDER_V1:" + json.dumps(["Nueva"]))
            return await collect(c, c.c, c.s)

        data = asyncio.run(go())
        self.assertEqual([m["name"] for m in data.values()], ["Nueva"])

    def test_flood_wait_is_waited(self):
        c = Client()
        c.floods = [2]
        slept = []

        async def sleep(s, *a, **k):
            slept.append(s)

        with mock.patch.object(storage.asyncio, "sleep", sleep):
            asyncio.run(c.skynet_index.sync(c, c.c))
        self.assertEqual(slept[0], 3)  # esperó lo que pidió Telegram (+1 s)

    def test_long_flood_wait_still_fails(self):
        c = Client()
        c.floods = [storage.FLOOD_PATIENCE + 5]
        with self.assertRaises(Flood):
            asyncio.run(c.skynet_index.sync(c, c.c))


class PendingFloodTests(unittest.TestCase):
    def test_flood_does_not_penalize_pendings(self):
        root = Path(tempfile.mkdtemp())
        for name in ("a.txt", "b.txt"):
            d = root / name
            (d / "data").mkdir(parents=True)
            (d / "data" / name).write_bytes(b"hola")
            (d / "ruta.json").write_text(json.dumps({"path": "/" + name}))

        async def flood(*a, **k):
            raise Flood(30)

        with mock.patch.object(D, "collect", flood):
            r = asyncio.run(D.retry_pending(NS(), NS(id=1), NS(id=2), root, None))
        self.assertEqual(r["fallidos"], 0)
        for d in root.iterdir():
            info = json.loads((d / "ruta.json").read_text())
            self.assertNotIn("intentos", info)
            self.assertNotIn("proximo", info)

    def test_metadata_ops_wait_longer(self):
        self.assertGreaterEqual(D.METADATA_TIMEOUT, 60)


if __name__ == "__main__":
    unittest.main()
