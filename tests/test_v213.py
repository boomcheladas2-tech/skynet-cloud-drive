"""0.21.3: copias de miles de archivos: un mensaje por archivo, índice leído pocas veces, ritmo y avisos."""

import asyncio, os, sys, time, unittest
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_v192 as base  # noqa: E402
from skynet import drive as D  # noqa: E402
from skynet.storage import collect  # noqa: E402
from skynet.controller import Controller  # noqa: E402


class CountingTelegram(base.FastTelegram):
    def __init__(self):
        super().__init__()
        self.reads = 0
        self.edits = 0

    def iter_messages(self, ch, reverse=False, **kw):
        self.reads += 1
        return super().iter_messages(ch, reverse, **kw)

    async def edit_message(self, *a, **k):
        self.edits += 1
        return await super().edit_message(*a, **k)


class ManyFilesTests(base.Base):
    def setUp(self):
        super().setUp()
        self.t = CountingTelegram()

    def test_one_message_per_small_file(self):
        f = self.root / "nota.txt"
        f.write_bytes(b"hola")
        i, meta = self.publish("/docs/nota.txt", f)
        self.assertEqual(len(self.t.c.messages), 1)
        self.assertEqual(self.t.s.messages, [])  # sin registro aparte en SKYNET System
        self.assertEqual(self.t.edits, 0)  # sin editar el texto
        data = asyncio.run(collect(self.t, self.t.c, self.t.s))
        self.assertEqual(data[i]["name"], "nota.txt")
        self.assertEqual(data[i]["folder"], ["docs"])

    def test_many_pendings_read_index_few_times(self):
        for n in range(30):
            self.pending(f"/fotos/{n:03d}.jpg", f"foto {n}".encode())
        seen = []
        r = asyncio.run(
            D.retry_pending(
                self.t,
                self.t.c,
                self.t.s,
                self.root,
                None,
                on_item=lambda n, total, p: seen.append((n, total)),
            )
        )
        self.assertEqual(r["subidos"], 30)
        self.assertLessEqual(self.t.reads, 4)  # antes: 60 lecturas (2 por archivo)
        self.assertEqual(seen[0], (1, 30))
        self.assertEqual(seen[-1], (30, 30))
        self.assertEqual(len(asyncio.run(collect(self.t, self.t.c, self.t.s))), 30)

    def test_duplicate_name_in_same_batch_is_renamed(self):
        self.pending("/a.txt", b"uno")
        self.pending("/a.txt", b"dos")
        r = asyncio.run(D.retry_pending(self.t, self.t.c, self.t.s, self.root, None))
        names = sorted(m["name"] for m in asyncio.run(collect(self.t, self.t.c, self.t.s)).values())
        self.assertEqual(r["subidos"], 2)
        self.assertEqual(len(names), 2)
        self.assertIn("a.txt", names)


class PaceTests(unittest.TestCase):
    def test_flood_slows_down_and_recovers(self):
        with mock.patch.dict(D.PACE, {"min": 1.0, "interval": 1.0, "max": 8.0, "last": 0.0}):
            D._pace_flood()
            self.assertEqual(D.PACE["interval"], 2.0)
            D._pace_flood()
            D._pace_flood()
            D._pace_flood()
            self.assertEqual(D.PACE["interval"], 8.0)
            for _ in range(200):
                D._pace_ok()
            self.assertEqual(D.PACE["interval"], 1.0)

    def test_pace_waits_between_documents(self):
        slept = []

        async def sleep(s):
            slept.append(s)

        with (
            mock.patch.dict(D.PACE, {"min": 1.0, "interval": 1.5, "last": time.monotonic()}),
            mock.patch.object(D.asyncio, "sleep", sleep),
        ):
            asyncio.run(D._pace())
        self.assertTrue(slept and 1.0 < slept[0] <= 1.5)


class PendingPanelTests(unittest.TestCase):
    def app(self):
        notes = []
        s = NS(status=NS(set=lambda m: None), notify=lambda t, m: notes.append(m))
        s.notes = notes
        return s

    def test_rate_and_time_left(self):
        s = self.app()
        Controller.pending_text(s, 600, 1000.0)
        text = Controller.pending_text(s, 480, 1120.0)  # 120 archivos en 2 min
        self.assertIn("60/min", text)
        self.assertIn("faltan ~8 min", text)

    def test_notifies_when_queue_empties(self):
        s = self.app()
        Controller.pending_text(s, 12, 1000.0)
        Controller.pending_text(s, 3, 1010.0)
        self.assertEqual(Controller.pending_text(s, 0, 1020.0), "Pendientes locales: 0")
        self.assertEqual(len(s.notes), 1)
        self.assertIn("12", s.notes[0])
        Controller.pending_text(s, 0, 1030.0)  # no repite el aviso
        self.assertEqual(len(s.notes), 1)


if __name__ == "__main__":
    unittest.main()
