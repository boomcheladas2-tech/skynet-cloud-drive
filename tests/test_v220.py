"""0.22.0: sin disco T:; subir carpetas completas (botón o arrastrar) con progreso y reanudación."""

import asyncio, os, sys, unittest
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_v192 as base  # noqa: E402
from skynet import drive as D  # noqa: E402
from skynet.storage import collect  # noqa: E402
from skynet.controller import Controller  # noqa: E402


class FolderUploadTests(base.Base):
    def tree(self):
        top = self.root / "Fotos"
        (top / "2024" / "Enero").mkdir(parents=True)
        (top / "2025").mkdir()
        (top / "a.jpg").write_bytes(b"A")
        (top / "2024" / "b.jpg").write_bytes(b"B")
        (top / "2024" / "Enero" / "c.jpg").write_bytes(b"C")
        (top / "2025" / "vacio.txt").write_bytes(b"")
        return top

    def test_plan_keeps_structure_and_skips_empty(self):
        folders, files, skipped = D.plan_upload([self.tree()], ["Nube"])
        self.assertEqual(folders[0], ["Nube", "Fotos"])
        self.assertLess(
            folders.index(["Nube", "Fotos", "2024"]), folders.index(["Nube", "Fotos", "2024", "Enero"])
        )
        self.assertEqual(
            sorted("/".join(p) for _, p in files),
            ["Nube/Fotos/2024/Enero/c.jpg", "Nube/Fotos/2024/b.jpg", "Nube/Fotos/a.jpg"],
        )
        self.assertEqual([why for _, why in skipped], ["archivo vacío"])

    def run_upload(self, folders, files, **kw):
        return asyncio.run(D.upload_tree(self.t, self.t.c, self.t.s, folders, files, **kw))

    def test_upload_creates_folders_and_files(self):
        folders, files, _ = D.plan_upload([self.tree()], [])
        seen = []
        r = self.run_upload(folders, files, on_item=lambda n, total, p: seen.append((n, total)))
        self.assertEqual((r["subidos"], r["carpetas"], r["fallidos"]), (3, 4, 0))
        self.assertEqual(seen[-1], (3, 3))
        data = asyncio.run(collect(self.t, self.t.c, self.t.s))
        paths = sorted("/".join(m["folder"] + [m["name"]]) for m in data.values() if m["kind"] == "file")
        self.assertEqual(paths, ["Fotos/2024/Enero/c.jpg", "Fotos/2024/b.jpg", "Fotos/a.jpg"])
        kinds = sorted("/".join(m["folder"] + [m["name"]]) for m in data.values() if m["kind"] == "folder")
        self.assertIn("Fotos/2025", kinds)

    def test_repeat_continues_where_it_stopped(self):
        folders, files, _ = D.plan_upload([self.tree()], [])
        flag = {"stop": False}
        with self.assertRaises(D.UploadCancelled):
            self.run_upload(
                folders,
                files,
                on_item=lambda n, t, p: flag.__setitem__("stop", n >= 2),
                cancelled=lambda: flag["stop"],
            )
        r = self.run_upload(folders, files)
        self.assertEqual((r["subidos"], r["ya_estaban"], r["carpetas"]), (1, 2, 0))  # 2 ya habían subido


class ControllerTests(unittest.TestCase):
    def test_cancel_stops_folder_upload(self):
        s = NS(uploading=True, _upload_cancel=False, status=NS(set=lambda m: None))
        self.assertEqual(Controller.cancel_uploads(s), 1)
        self.assertTrue(s._upload_cancel)

    def test_queue_card(self):
        """0.22.1: el panel se actualiza sin errores (en 0.22.0 fallaba cada segundo)."""
        from unittest import mock
        from skynet import controller

        labels = {}

        class L:
            def __init__(self, k):
                self.k = k

            def configure(self, text):
                labels[self.k] = text

        started = []
        s = NS(
            disk_value=L("v"),
            disk_detail=L("d"),
            upload_left=3,
            _pending_count=10,
            _last_transfer=0,
            busy=False,
            rate_label=L("r"),
            transfer_value=L("tv"),
            transfer_detail=L("td"),
            _cache_job=False,
            _cache_last=0,
            measure_local=lambda cache: started.append(cache),
            r=NS(after=lambda ms, fn: None),
            update_dashboard=None,
        )

        def boom(*a, **k):
            raise AssertionError("el panel registró un error")

        with mock.patch.object(controller.logging, "exception", boom):
            Controller.update_dashboard(s)
        self.assertEqual(labels["v"], "13 archivos")
        for _ in range(50):
            if started:
                break
            __import__("time").sleep(0.01)
        self.assertEqual(started, [None])


if __name__ == "__main__":
    unittest.main()
