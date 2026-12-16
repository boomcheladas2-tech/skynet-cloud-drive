import unittest, asyncio
from types import SimpleNamespace as NS
from skynet.storage import *

M = {"name": "foto.jpg", "size": 12, "sha256": "a" * 64, "folder": ["Fotos"]}


class Client:
    def iter_messages(self, channel, **kw):
        async def gen():
            for m in channel.messages:
                yield m

        return gen()


class Tests(unittest.TestCase):
    def test_roundtrip(self):
        self.assertEqual(decode(encode(5, 7, M), 5)[1]["name"], "foto.jpg")

    def test_wrong_channel(self):
        self.assertIsNone(decode(encode(5, 7, M), 6))

    def test_bad_path(self):
        self.assertIsNone(decode(encode(5, 7, dict(M, name="../a")), 5))

    def test_mixed(self):
        c = NS(
            id=5,
            messages=[
                NS(id=1, message=MARK + json.dumps(M), document=True),
                NS(id=2, message="", document=True),
            ],
        )
        s = NS(messages=[NS(id=1, message=encode(5, 2, M)), NS(id=2, message=FOLDER + '["Nueva"]')])
        self.assertEqual(set(asyncio.run(collect(Client(), c, s))), {1, 2, -2})


class TrashTests(unittest.TestCase):
    def test_trash_restore_and_collision(self):
        from skynet.drive import publish_trash

        class Writer(Client):
            async def send_message(self, channel, text, **kw):
                channel.messages.append(NS(id=len(channel.messages) + 1, message=text, document=False))

        c = NS(id=5, messages=[NS(id=7, message=MARK + json.dumps(M), document=True)])
        s = NS(messages=[])
        client = Writer()

        async def run():
            await publish_trash(client, c, s, "/Fotos/foto.jpg")
            self.assertEqual(await collect(client, c, s), {})
            self.assertIn(7, (await collect(client, c, s, True))[1])
            c.messages.append(NS(id=8, message=MARK + json.dumps(M), document=True))
            with self.assertRaises(FileExistsError):
                await publish_trash(client, c, s, restore_id=7)
            await publish_trash(client, c, s, "/Fotos/foto.jpg")
            await publish_trash(client, c, s, restore_id=7)
            self.assertEqual(set(await collect(client, c, s)), {7})
            self.assertEqual(len(c.messages), 2)

        asyncio.run(run())

    def test_empty_folder_only(self):
        from skynet.drive import publish_trash

        class Writer(Client):
            async def send_message(self, channel, text, **kw):
                channel.messages.append(NS(id=len(channel.messages) + 1, message=text, document=False))

        c = NS(id=5, messages=[])
        s = NS(messages=[NS(id=1, message=FOLDER + '["A"]'), NS(id=2, message=FOLDER + '["A","B"]')])
        client = Writer()

        async def run():
            with self.assertRaises(ValueError):
                await publish_trash(client, c, s, "/A", True)
            await publish_trash(client, c, s, "/A/B", True)
            self.assertNotIn(-2, await collect(client, c, s))
            await publish_trash(client, c, s, restore_id=-2)
            self.assertIn(-2, await collect(client, c, s))

        asyncio.run(run())

    def test_rename_then_trash(self):
        data = {7: dict(M, kind="file")}
        trash = {}
        apply_rename(
            data,
            RENAME
            + json.dumps(dict(channel=5, old=["Fotos", "foto.jpg"], new=["Fotos", "nueva.jpg"], ids=[7])),
            5,
        )
        apply_trash(data, trash, TRASH + json.dumps(dict(channel=5, id=7, action="trash")), 5)
        apply_trash(data, trash, TRASH + json.dumps(dict(channel=5, id=7, action="restore")), 5)
        self.assertEqual(data[7]["name"], "nueva.jpg")


class RemoteDeletionTests(unittest.TestCase):
    def test_external_deleted_documents_not_recreated_by_index(self):
        c = NS(id=5, messages=[NS(id=8, message="", document=True), NS(id=9, message="", document=False)])
        s = NS(
            messages=[
                NS(id=1, message=encode(5, 7, M)),
                NS(id=2, message=encode(5, 8, M)),
                NS(id=3, message=encode(5, 9, M)),
                NS(id=4, message=FOLDER + '["Fotos"]'),
            ]
        )
        self.assertEqual(set(asyncio.run(collect(Client(), c, s))), {8, -4})

    def test_deleted_trashed_document_not_restorable(self):
        c = NS(id=5, messages=[])
        s = NS(
            messages=[
                NS(id=1, message=encode(5, 7, M)),
                NS(id=2, message=TRASH + json.dumps(dict(channel=5, id=7, action="trash"))),
            ]
        )
        self.assertEqual(asyncio.run(collect(Client(), c, s, True)), ({}, {}))

    def test_purge_requires_trash_and_verifies_remote_deletion(self):
        from skynet.drive import publish_trash

        class Writer(Client):
            async def send_message(self, channel, text, **kw):
                channel.messages.append(NS(id=len(channel.messages) + 1, message=text, document=False))

            async def delete_messages(self, channel, ids, **kw):
                self.calls.append((channel.id, ids, kw))
                channel.messages[:] = [m for m in channel.messages if m.id not in ids]

        c = NS(id=5, messages=[NS(id=7, message="", document=True), NS(id=8, message="", document=True)])
        s = NS(
            messages=[
                NS(id=1, message=encode(5, 7, M)),
                NS(id=2, message=encode(5, 8, dict(M, name="otra.jpg"))),
            ]
        )
        client = Writer()
        client.calls = []

        async def run():
            with self.assertRaises(ValueError):
                await purge_file(client, c, s, 7)
            self.assertEqual(client.calls, [])
            await publish_trash(client, c, s, "/Fotos/foto.jpg")
            await purge_file(client, c, s, 7)
            self.assertEqual(client.calls, [(5, [7], {"revoke": True})])
            self.assertEqual(set(await collect(client, c, s)), {8})
            self.assertEqual((await collect(client, c, s, True))[1], {})

        asyncio.run(run())

    def test_unconfirmed_delete_raises_and_retains_trash(self):
        class Writer(Client):
            async def delete_messages(self, channel, ids, **kw):
                pass

        c = NS(id=5, messages=[NS(id=7, message="", document=True)])
        s = NS(
            messages=[
                NS(id=1, message=encode(5, 7, M)),
                NS(id=2, message=TRASH + json.dumps(dict(channel=5, id=7, action="trash"))),
            ]
        )

        async def run():
            with self.assertRaises(RuntimeError):
                await purge_file(Writer(), c, s, 7)
            self.assertIn(7, (await collect(Writer(), c, s, True))[1])

        asyncio.run(run())


class IndexCacheTests(unittest.TestCase):
    """0.16.0: índice SQLite incremental."""

    def make(self):
        import tempfile
        from pathlib import Path

        tmp = tempfile.mkdtemp()
        cache = IndexCache(Path(tmp) / "i.sqlite")

        class Fake:
            def __init__(self):
                self.calls = []
                self.skynet_index = cache

            def iter_messages(self, entity, reverse=False, min_id=0, **kw):
                self.calls.append((entity.id, min_id))

                async def gen():
                    ms = [m for m in entity.messages if m.id > min_id]
                    for m in ms if reverse else list(reversed(ms)):
                        yield m

                return gen()

            async def send_message(self, entity, text, **kw):
                entity.messages.append(NS(id=len(entity.messages) + 1, message=text, document=False))

        return Fake(), cache

    def scenario(self):
        c = NS(
            id=5,
            messages=[
                NS(id=1, message=MARK + json.dumps(M), document=True),
                NS(id=2, message="", document=True),
                NS(id=3, message="", document=True),
            ],
        )
        s = NS(
            id=6,
            messages=[
                NS(id=1, message=encode(5, 2, dict(M, name="b.jpg")), document=False),
                NS(id=2, message=FOLDER + '["Nueva"]', document=False),
                NS(id=3, message=encode(5, 3, dict(M, name="c.jpg")), document=False),
                NS(id=4, message=TRASH + json.dumps(dict(channel=5, id=3, action="trash")), document=False),
                NS(
                    id=5,
                    message=RENAME
                    + json.dumps(dict(channel=5, old=["Fotos", "b.jpg"], new=["Fotos", "bb.jpg"], ids=[2])),
                    document=False,
                ),
            ],
        )
        return c, s

    def test_same_result_as_without_cache(self):
        c, s = self.scenario()
        client, _ = self.make()
        plain = asyncio.run(collect(Client(), c, s, True))
        cached = asyncio.run(collect(client, c, s, True))
        self.assertEqual(plain, cached)
        self.assertEqual(cached[0][2]["name"], "bb.jpg")
        self.assertIn(3, cached[1])

    def test_incremental_fetch(self):
        c, s = self.scenario()
        client, _ = self.make()
        asyncio.run(collect(client, c, s))
        client.calls.clear()
        c.messages.append(NS(id=4, message="", document=True))
        s.messages.append(NS(id=6, message=encode(5, 4, dict(M, name="d.jpg")), document=False))
        data = asyncio.run(collect(client, c, s))
        self.assertEqual(client.calls, [(5, 3), (6, 5)])  # solo mensajes nuevos
        self.assertEqual(data[4]["name"], "d.jpg")

    def test_full_sync_forgets_deleted(self):
        c, s = self.scenario()
        client, _ = self.make()
        self.assertIn(1, asyncio.run(collect(client, c, s)))
        del c.messages[0]
        self.assertIn(1, asyncio.run(collect(client, c, s)))  # incremental: aún en caché
        self.assertNotIn(1, asyncio.run(collect(client, c, s, full=True)))  # recarga completa: desaparece

    def test_persists_between_sessions(self):
        c, s = self.scenario()
        client, cache = self.make()
        asyncio.run(collect(client, c, s))
        path = cache.path
        cache.close()
        client.skynet_index = IndexCache(path)
        client.calls.clear()
        asyncio.run(collect(client, c, s))
        self.assertEqual(client.calls, [(5, 3), (6, 5)])

    def test_protocol_guard(self):
        from skynet.drive import publish_folder

        c, s = self.scenario()
        client, _ = self.make()
        asyncio.run(collect(client, c, s))
        ensure_writable(client)
        s.messages.append(NS(id=6, message=protocol_record(PROTOCOL), document=False))
        asyncio.run(collect(client, c, s))
        ensure_writable(client)
        s.messages.append(NS(id=7, message=protocol_record(PROTOCOL + 1), document=False))
        with self.assertRaises(ProtocolTooNew):
            asyncio.run(publish_folder(client, c, s, "/Otra"))
        self.assertEqual(len(s.messages), 7)
        self.assertIn(2, asyncio.run(collect(client, c, s)))  # la lectura sigue funcionando

    def test_purge_updates_cache(self):
        c, s = self.scenario()
        client, _ = self.make()

        async def delete_messages(entity, ids, revoke=True):
            entity.messages[:] = [m for m in entity.messages if m.id not in ids]

        client.delete_messages = delete_messages
        asyncio.run(purge_file(client, c, s, 3))
        active, trash = asyncio.run(collect(client, c, s, True))
        self.assertNotIn(3, trash)
        self.assertNotIn(3, active)


if __name__ == "__main__":
    unittest.main()


class Protocol4Tests(unittest.TestCase):
    """0.18.0: mover entre carpetas, versiones y fechas de papelera."""

    def setup(self):
        import datetime

        class Writer:
            def iter_messages(self, channel, reverse=False, **kw):
                async def gen():
                    for m in channel.messages if reverse else list(reversed(channel.messages)):
                        yield m

                return gen()

            async def send_message(self, channel, text, **kw):
                date = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(
                    days=len(channel.messages)
                )
                channel.messages.append(
                    NS(id=len(channel.messages) + 1, message=text, document=False, date=date)
                )

            async def send_file(self, channel, path, caption, progress_callback=None, **kw):
                from pathlib import Path

                channel.messages.append(
                    NS(
                        id=len(channel.messages) + 1,
                        message=caption,
                        document=NS(size=Path(path).stat().st_size),
                    )
                )
                return channel.messages[-1]

            async def edit_message(self, channel, i, text, **kw):
                channel.messages[i - 1].message = text

            async def delete_messages(self, channel, ids, revoke=True):
                self.deleted = getattr(self, "deleted", []) + [list(ids)]
                channel.messages[:] = [m for m in channel.messages if m.id not in ids]

        c = NS(id=5, messages=[])
        s = NS(id=6, messages=[])
        return Writer(), c, s

    def file(self, client, c, s, path, content=b"hola"):
        import tempfile
        from pathlib import Path
        from skynet.drive import publish_file

        f = Path(tempfile.mkdtemp()) / path.rsplit("/", 1)[-1]
        f.write_bytes(content)
        return asyncio.run(publish_file(client, c, s, path, f, None))[0]

    def paths(self, client, c, s):
        return sorted(
            "/".join(m["folder"] + [m["name"]]) for m in asyncio.run(collect(client, c, s)).values()
        )

    def test_move_file_and_folder(self):
        from skynet.drive import publish_folder, publish_rename

        client, c, s = self.setup()
        self.file(client, c, s, "/A/uno.txt")
        self.file(client, c, s, "/A/sub/dos.txt")
        asyncio.run(publish_folder(client, c, s, "/B"))
        asyncio.run(publish_rename(client, c, s, "/A/uno.txt", "/B/uno.txt"))
        self.assertEqual(self.paths(client, c, s), ["A/sub/dos.txt", "B", "B/uno.txt"])
        asyncio.run(publish_rename(client, c, s, "/A/sub", "/B/sub"))
        self.assertEqual(self.paths(client, c, s), ["B", "B/sub/dos.txt", "B/uno.txt"])
        with self.assertRaises(FileNotFoundError):
            asyncio.run(publish_rename(client, c, s, "/B/uno.txt", "/NoExiste/uno.txt"))
        with self.assertRaises(ValueError):
            asyncio.run(publish_rename(client, c, s, "/B", "/B/sub/B"))
        with self.assertRaises(FileExistsError):
            self.file(client, c, s, "/C/uno.txt")
            asyncio.run(publish_rename(client, c, s, "/C/uno.txt", "/B/uno.txt"))

    def test_cycle_record_ignored(self):
        data = {1: dict(kind="file", name="x", folder=["A"], size=1, sha256="a" * 64)}
        apply_rename(data, RENAME + json.dumps(dict(channel=5, old=["A"], new=["A", "B", "A"], ids=[1])), 5)
        self.assertEqual(data[1]["folder"], ["A"])

    def test_replace_keeps_previous_version_in_trash(self):
        import tempfile
        from pathlib import Path
        from skynet.drive import publish_replace

        client, c, s = self.setup()
        old = self.file(client, c, s, "/Docs/informe.docx", b"v1")
        f = Path(tempfile.mkdtemp()) / "informe.docx"
        f.write_bytes(b"v2 con cambios")
        new, meta = asyncio.run(publish_replace(client, c, s, "/Docs/informe.docx", f, None, old))
        active, trash = asyncio.run(collect(client, c, s, True))
        self.assertEqual(list(active), [new])
        self.assertEqual(trash[old]["reason"], "version")
        self.assertGreater(trash[old]["trashed_at"], 0)
        # sin cambios: no sube nada
        before = len(c.messages)
        f.write_bytes(b"v2 con cambios")
        self.assertEqual(
            asyncio.run(publish_replace(client, c, s, "/Docs/informe.docx", f, None, new))[0], new
        )
        self.assertEqual(len(c.messages), before)
        # el archivo cambió en otro equipo: no se pisa
        with self.assertRaises(FileExistsError):
            asyncio.run(publish_replace(client, c, s, "/Docs/informe.docx", f, None, old))
        # restaurar la versión anterior falla mientras la ruta esté ocupada
        from skynet.drive import publish_trash

        with self.assertRaises(FileExistsError):
            asyncio.run(publish_trash(client, c, s, restore_id=old))

    def test_purge_many_in_one_pass(self):
        from skynet.drive import publish_trash

        client, c, s = self.setup()
        ids = [self.file(client, c, s, f"/t/{n}.txt", n.encode()) for n in ("a", "b", "c")]
        for n in ("a", "b", "c"):
            asyncio.run(publish_trash(client, c, s, f"/t/{n}.txt"))
        asyncio.run(purge_files(client, c, s, ids))
        self.assertEqual(asyncio.run(collect(client, c, s, True)), ({}, {}))
        self.assertEqual(client.deleted, [sorted(ids)])

    def test_old_index_schema_rebuilt(self):
        import sqlite3, tempfile
        from pathlib import Path

        path = Path(tempfile.mkdtemp()) / "i.sqlite"
        db = sqlite3.connect(path)
        db.execute(
            "CREATE TABLE msgs (chan INTEGER, id INTEGER, text TEXT, doc INTEGER, PRIMARY KEY (chan,id))"
        )
        db.execute("CREATE TABLE synced (chan INTEGER PRIMARY KEY, full INTEGER)")
        db.execute("INSERT INTO msgs VALUES (5,1,'x',0)")
        db.execute("INSERT INTO synced VALUES (5,1)")
        db.commit()
        db.close()
        cache = IndexCache(path)
        self.assertFalse(cache.has_full(5))
        self.assertEqual(cache.rows(5), [])
        cache.close()
