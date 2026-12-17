"""0.21.0: actualización automática desde GitHub Releases."""

import hashlib, io, json, os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_v192 as base  # noqa: E402,F401  (módulos mínimos de Telethon si faltan)
from skynet import autoupdate as A  # noqa: E402

SETUP = b"MZ instalador de prueba" * 1000


class Web:
    """urlopen falso: responde según la URL."""

    def __init__(self, pages):
        self.pages = pages

    def __call__(self, req, timeout=None):
        body = self.pages[req.full_url]
        resp = io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
        resp.__enter__ = lambda *a: resp
        return resp


def release(tag="v0.21.3", sha=None, sums=True):
    assets = [
        {"name": "SKYNET-Setup-0.21.3.exe", "browser_download_url": "https://x/setup", "size": len(SETUP)},
    ]
    if sums:
        assets.append({"name": "SHA256SUMS.txt", "browser_download_url": "https://x/sums"})
    pages = {
        A.API: {"tag_name": tag, "body": "Novedades", "assets": assets},
        "https://x/setup": SETUP,
        "https://x/sums": f"{sha or hashlib.sha256(SETUP).hexdigest()}  SKYNET-Setup-0.21.3.exe\n".encode(),
    }
    return Web(pages)


class AutoUpdateTests(unittest.TestCase):
    def test_latest_and_newer(self):
        info = A.latest(opener=release())
        self.assertEqual(info["version"], "0.21.3")
        self.assertTrue(A.is_newer(info, "0.21.0"))
        self.assertFalse(A.is_newer(info, "0.21.3"))
        self.assertFalse(A.is_newer(info, "1.0.0"))
        self.assertFalse(A.is_newer(None, "0.21.0"))

    def test_release_without_installer_is_ignored(self):
        web = release()
        web.pages[A.API]["assets"] = []
        self.assertIsNone(A.latest(opener=web))

    def test_download_verifies_sha(self):
        web = release()
        info = A.latest(opener=web)
        d = Path(tempfile.mkdtemp())
        (d / "SKYNET-Setup-0.20.9.exe").write_bytes(b"viejo")
        seen = []
        path = A.download(info, d, lambda a, b: seen.append((a, b)), opener=web)
        self.assertEqual(path.read_bytes(), SETUP)
        self.assertEqual(seen[-1], (len(SETUP), len(SETUP)))
        self.assertEqual(sorted(p.name for p in d.iterdir()), ["SKYNET-Setup-0.21.3.exe"])

    def test_bad_or_missing_sha_is_refused(self):
        for web in (release(sha="0" * 64), release(sums=False)):
            info = A.latest(opener=web)
            d = Path(tempfile.mkdtemp())
            with self.assertRaises(ValueError):
                A.download(info, d, opener=web)
            self.assertEqual(list(d.iterdir()), [])  # no queda nada a medias

    def test_due_every_six_hours(self):
        state = Path(tempfile.mkdtemp()) / "actualizacion.json"
        t = 1_800_000_000
        self.assertTrue(A.due(state, now=t))  # nunca revisado
        A.mark_checked(state, now=t)
        self.assertFalse(A.due(state, now=t + 3600))
        self.assertTrue(A.due(state, now=t + A.CHECK_EVERY))


class ControllerUpdateTests(unittest.TestCase):
    def app(self, **kw):
        from skynet.controller import Controller

        s = NS(status=NS(set=lambda m: s.messages.append(m)), messages=[], r=None, busy=False, retrying=False)
        s.__dict__.update(kw)
        for name in ("_update_found", "install_update", "check_updates"):
            setattr(s, name, getattr(Controller, name).__get__(s))
        return s

    def test_newer_version_asks_and_installs(self):
        from skynet import controller

        installed = []
        s = self.app()
        s.install_update = installed.append
        info = A.latest(opener=release())
        box = NS(askyesno=lambda *a, **k: True, showinfo=None, showerror=None)
        with mock.patch.object(controller, "messagebox", box):
            s._update_found(info, None, False)
        self.assertEqual(installed, [info])

    def test_up_to_date_manual(self):
        from skynet import controller, VERSION

        shown = []
        s = self.app()
        info = {"tuple": (0, 0, 1), "version": "0.0.1", "notes": ""}
        box = NS(showinfo=lambda *a, **k: shown.append(a[1]))
        with mock.patch.object(controller, "messagebox", box):
            s._update_found(info, None, True)
        self.assertIn(VERSION, shown[0])

    def test_no_install_during_upload(self):
        from skynet import controller, drive

        asked = []
        s = self.app()
        token = drive._begin_upload("x.iso", None)
        try:
            # 0.21.3: pregunta "¿Actualizar de todos modos?"; si dice que no, no hace nada
            box = NS(askyesno=lambda *a, **k: asked.append(a[1]) or False)
            with mock.patch.object(controller, "messagebox", box):
                s.install_update({"name": "x"})
        finally:
            drive._end_upload(token)
        self.assertEqual(len(asked), 1)
        self.assertIn("de todos modos", asked[0])
        self.assertEqual(s.messages, [])

    def test_auto_check_only_in_exe(self):
        s = self.app()
        s.check_updates()  # sin .exe (frozen) no consulta nada
        self.assertFalse(getattr(s, "_update_check", False))


class ReleaseFilesTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]

    def test_workflow_and_silent_relaunch(self):
        wf = (self.root / ".github" / "workflows" / "publicar.yml").read_text(encoding="utf-8")
        self.assertIn("SHA256SUMS.txt", wf)
        self.assertIn("instalador/SKYNET.spec", wf)
        iss = (self.root / "instalador" / "SKYNET.iss").read_text(encoding="utf-8-sig")
        self.assertIn("Check: WizardSilent", iss)

    def test_repo_matches(self):
        self.assertEqual(A.REPO, "boomcheladas2-tech/skynet-cloud-drive")


if __name__ == "__main__":
    unittest.main()
