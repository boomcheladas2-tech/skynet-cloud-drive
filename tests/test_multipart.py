"""0.19.0: archivos de más de 2 GB guardados en trozos (protocolo 5).

En las pruebas el trozo mide 2 MiB (en la app real, 1900 MiB) para no mover gigas."""

import asyncio, hashlib, json, os, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from skynet import core, drive as D
from skynet.storage import collect, decode_multi, purge_files, MULTI, PART_MARK

SMALL = 2 * D.BLOCK


class Telegram:
    """Canal y SKYNET System simulados, con el contenido real de cada documento."""

    def __init__(self):
        self.c = NS(id=5, messages=[])
        self.s = NS(id=6, messages=[])
        self.blobs = {}
        self.fail_on_part = None
        self.deleted = []

    def iter_messages(self, ch, reverse=False, **kw):
        async def gen():
            for m in ch.messages if reverse else list(reversed(ch.messages)):
                yield m

        return gen()

    async def send_message(self, ch, text, **kw):
        ch.messages.append(NS(id=len(ch.messages) + 1, message=text, document=None))

    async def send_file(self, ch, path, caption, progress_callback=None, **kw):
        if (
            self.fail_on_part
            and caption.startswith(PART_MARK)
            and json.loads(caption[len(PART_MARK) :])["n"] == self.fail_on_part
        ):
            raise ConnectionError("sin red")
        data = Path(path).read_bytes()
        i = len(ch.messages) + 1
        self.blobs[i] = data
        ch.messages.append(NS(id=i, message=caption, document=NS(size=len(data))))
        if progress_callback:
            progress_callback(len(data), len(data))
        return ch.messages[-1]

    async def edit_message(self, ch, i, text, **kw):
        ch.messages[i - 1].message = text

    async def delete_messages(self, ch, ids, revoke=True):
        self.deleted += list(ids)
        ch.messages[:] = [m for m in ch.messages if m.id not in ids]

    async def get_messages(self, ch, ids):
        if isinstance(ids, list):
            return [await self.get_messages(ch, i) for i in ids]
        return next((m for m in ch.messages if m.id == ids), None)

    async def download_media(self, msg, file, progress_callback=None):
        data = self.blobs[msg.id]
        if progress_callback:
            progress_callback(len(data), len(data))
        if isinstance(file, (str, Path)):
            Path(file).write_bytes(data)
        else:
            file.write(data)

    def iter_download(self, document, offset, limit, chunk_size, request_size, file_size):
        msg_id = next(
            i
            for i, b in self.blobs.items()
            if len(b) == file_size and document.size == file_size and self._doc(i) is document
        )
        data = self.blobs[msg_id]

        async def gen():
            pos = offset
            for _ in range(limit):
                chunk = data[pos : pos + chunk_size]
                if not chunk:
                    return
                yield chunk
                pos += chunk_size

        return gen()

    def _doc(self, i):
        return next(m.document for m in self.c.messages if m.id == i)


class MultipartTests(unittest.TestCase):
    def setUp(self):
        patches = [
            mock.patch.object(core, "PART", SMALL),
            mock.patch.object(D, "PART", SMALL),
            mock.patch.object(D, "LIMIT", SMALL),
            mock.patch.object(core, "MAX_FILE", 25 * SMALL),
            mock.patch.object(D, "MAX_FILE", 25 * SMALL),
            mock.patch.object(D, "RESILIENCE_WINDOW", 0),  # corte "permanente": no esperar 1 h en pruebas
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.t = Telegram()
        self.data = os.urandom(5 * D.BLOCK + 123)  # 3 trozos: 2 MiB + 2 MiB + 1 MiB y algo
        self.file = Path(tempfile.mkdtemp()) / "windows.iso"
        self.file.write_bytes(self.data)

    def upload(self, path="/ISOs/windows.iso"):
        return asyncio.run(D.publish_file(self.t, self.t.c, self.t.s, path, self.file, lambda a, b: None))

    def test_upload_in_parts_and_index(self):
        i, meta = self.upload()
        self.assertEqual(len(meta["parts"]), 3)
        self.assertEqual(i, meta["parts"][0])
        self.assertEqual(b"".join(self.t.blobs[j] for j in meta["parts"]), self.data)
        self.assertTrue(all(m.message == "" for m in self.t.c.messages))  # textos de trozos limpiados
        self.assertTrue(self.t.s.messages[-1].message.startswith(MULTI))
        data = asyncio.run(collect(self.t, self.t.c, self.t.s))
        self.assertEqual(list(data), [i])
        self.assertEqual(data[i]["size"], len(self.data))
        self.assertEqual(data[i]["sha256"], hashlib.sha256(self.data).hexdigest())
        self.assertEqual(data[i]["parts"], meta["parts"])

    def test_failed_part_cleans_up(self):
        self.t.fail_on_part = 3
        with self.assertRaises(ConnectionError):
            self.upload()
        self.assertEqual(sorted(self.t.deleted), [1, 2])
        self.assertEqual(self.t.c.messages, [])
        self.assertEqual(asyncio.run(collect(self.t, self.t.c, self.t.s)), {})

    def test_missing_part_hides_file(self):
        i, meta = self.upload()
        self.t.c.messages[:] = [m for m in self.t.c.messages if m.id != meta["parts"][1]]
        self.assertEqual(asyncio.run(collect(self.t, self.t.c, self.t.s)), {})

    def test_download_joins_and_verifies(self):
        i, meta = self.upload()
        msgs = asyncio.run(self.t.get_messages(self.t.c, meta["parts"]))
        dest = tempfile.mkdtemp()
        seen = []
        target = asyncio.run(core.download_verified(self.t, msgs, meta, dest, lambda a, b: seen.append(a)))
        self.assertEqual(Path(target).read_bytes(), self.data)
        self.assertEqual(seen[-1], len(self.data))
        self.t.blobs[meta["parts"][2]] = b"x" * len(self.t.blobs[meta["parts"][2]])  # un trozo alterado
        with self.assertRaises(ValueError):
            asyncio.run(core.download_verified(self.t, msgs, meta, tempfile.mkdtemp(), None))

    def test_ranged_read_across_parts(self):
        i, meta = self.upload()
        part = Path(tempfile.mkdtemp()) / "parcial.bin"
        part.write_bytes(b"\0" * len(self.data))
        # bloques 1..4: el 1 está en el trozo 1, los 2-3 en el trozo 2 y el 4 en el trozo 3
        n = asyncio.run(D.download_blocks(self.t, self.t.c, i, meta, D.BLOCK, 4, part))
        self.assertEqual(n, 4 * D.BLOCK)
        self.assertEqual(part.read_bytes()[D.BLOCK : 5 * D.BLOCK], self.data[D.BLOCK : 5 * D.BLOCK])
        n = asyncio.run(D.download_blocks(self.t, self.t.c, i, meta, 5 * D.BLOCK, 1, part))
        self.assertEqual(n, 123)
        self.assertEqual(part.read_bytes()[D.BLOCK :], self.data[D.BLOCK :])

    def test_trash_move_and_purge_all_parts(self):
        i, meta = self.upload()
        asyncio.run(D.publish_folder(self.t, self.t.c, self.t.s, "/Otra"))
        asyncio.run(D.publish_rename(self.t, self.t.c, self.t.s, "/ISOs/windows.iso", "/Otra/windows.iso"))
        self.assertEqual(asyncio.run(collect(self.t, self.t.c, self.t.s))[i]["folder"], ["Otra"])
        asyncio.run(D.publish_trash(self.t, self.t.c, self.t.s, "/Otra/windows.iso"))
        active, trash = asyncio.run(collect(self.t, self.t.c, self.t.s, True))
        self.assertIn(i, trash)
        asyncio.run(purge_files(self.t, self.t.c, self.t.s, [i]))
        self.assertEqual(sorted(self.t.deleted), sorted(meta["parts"]))
        active, trash = asyncio.run(collect(self.t, self.t.c, self.t.s, True))
        self.assertEqual((list(active.values())[0]["name"], trash), ("Otra", {}))

    def test_decode_rejects_bad_records(self):
        i, meta = self.upload()
        good = self.t.s.messages[-1].message
        self.assertIsNotNone(decode_multi(good, 5))
        r = json.loads(good[len(MULTI) :])
        for change in (
            lambda r: r.update(channel=99),
            lambda r: r.update(messages=r["messages"][:2]),  # faltan trozos para ese tamaño
            lambda r: r["meta"].update(part_sha=["0" * 64]),
            lambda r: r.update(messages=[1, 1, 2]),
        ):
            bad = json.loads(json.dumps(r))
            change(bad)
            self.assertIsNone(decode_multi(MULTI + json.dumps(bad), 5))


class ResilienceTests(unittest.TestCase):
    """0.19.1: una caída de red a mitad de una subida no obliga a empezar de cero."""

    def setUp(self):
        async def fast_sleep(seconds):
            self.slept.append(seconds)

        self.slept = []
        for p in (
            mock.patch.object(core, "PART", SMALL),
            mock.patch.object(D, "PART", SMALL),
            mock.patch.object(D, "LIMIT", SMALL),
            mock.patch.object(core, "MAX_FILE", 25 * SMALL),
            mock.patch.object(D, "MAX_FILE", 25 * SMALL),
            mock.patch.object(D.asyncio, "sleep", fast_sleep),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.t = Telegram()
        self.data = os.urandom(5 * D.BLOCK + 7)
        self.file = Path(tempfile.mkdtemp()) / "grande.iso"
        self.file.write_bytes(self.data)

    def test_part_retried_after_network_drop(self):
        state = {"connected": True, "connects": 0, "sends": 0}
        real_send = self.t.send_file

        async def flaky(ch, path, caption, progress_callback=None, **kw):
            state["sends"] += 1
            if state["sends"] == 2:  # el trozo 2 se corta una vez
                state["connected"] = False
                raise ConnectionError("Connection to Telegram failed 5 time(s)")
            return await real_send(ch, path, caption, progress_callback, **kw)

        async def connect():
            state["connects"] += 1
            state["connected"] = True

        self.t.send_file = flaky
        self.t.is_connected = lambda: state["connected"]
        self.t.connect = connect
        i, meta = asyncio.run(D.publish_file(self.t, self.t.c, self.t.s, "/grande.iso", self.file, None))
        self.assertEqual(len(meta["parts"]), 3)
        self.assertEqual(self.t.deleted, [])  # no se borró nada ya subido
        self.assertEqual(state["connects"], 1)  # reconectó
        self.assertEqual(state["sends"], 4)  # 3 trozos + 1 repetición
        self.assertEqual(b"".join(self.t.blobs[j] for j in meta["parts"]), self.data)

    def test_flood_wait_is_respected(self):
        class FloodWait(Exception):
            seconds = 7

        calls = []

        async def send():
            calls.append(1)
            if len(calls) == 1:
                raise FloodWait()
            return "ok"

        self.assertEqual(asyncio.run(D._resilient(self.t, "x", send)), "ok")
        self.assertEqual(self.slept, [8])

    def test_local_errors_are_not_retried(self):
        async def send():
            raise FileNotFoundError("no existe")

        with self.assertRaises(FileNotFoundError):
            asyncio.run(D._resilient(self.t, "x", send))
        self.assertEqual(self.slept, [])


if __name__ == "__main__":
    unittest.main()
