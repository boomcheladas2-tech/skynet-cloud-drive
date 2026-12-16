"""0.16.0: actualizador con paquetes clásicos y con manifest.json."""

import unittest, tempfile, zipfile, json
from pathlib import Path
import updater


def make_zip(files, manifest=True, extra=None):
    path = Path(tempfile.mkdtemp()) / "p.zip"
    with zipfile.ZipFile(path, "w") as z:
        names = list(files) + list(extra or [])
        for n in names:
            z.writestr(n, files.get(n, (extra or {}).get(n, "")))
        if manifest:
            z.writestr("manifest.json", json.dumps({"files": list(files)}))
    return path


BASE = {
    "app.py": "print(1)",
    "updater.py": "x=1",
    "version.json": json.dumps({"product": "SKYNET Cloud Drive", "version": "0.17.0"}),
    "iniciar.bat": "@echo off",
    "requirements.txt": "",
}


class UpdaterTests(unittest.TestCase):
    def test_legacy_package(self):
        files = {n: ("x=1" if n.endswith(".py") else "") for n in updater.REQUIRED}
        files["version.json"] = BASE["version.json"]
        d = Path(tempfile.mkdtemp())
        self.assertEqual(updater.stage_zip(make_zip(files, manifest=False), d), "0.17.0")
        with self.assertRaises(ValueError):
            updater.stage_zip(
                make_zip(dict(files, **{"nuevo.py": "x=1"}), manifest=False), Path(tempfile.mkdtemp())
            )

    def test_manifest_package_with_folders(self):
        files = dict(BASE, **{"skynet/__init__.py": "", "skynet/core/index.py": "y=2"})
        d = Path(tempfile.mkdtemp())
        self.assertEqual(updater.stage_zip(make_zip(files), d), "0.17.0")
        self.assertEqual((d / "skynet/core/index.py").read_text(), "y=2")

    def test_rejects_unsafe_or_unlisted(self):
        for bad in ("../fuera.py", "a\\b.py", "C:/x.py", ".oculto/x.py", "programa.exe", "a/b/c/d/e.py"):
            with self.assertRaises(ValueError, msg=bad):
                updater.stage_zip(make_zip(dict(BASE, **{bad: "x=1"})), Path(tempfile.mkdtemp()))
        with self.assertRaises(ValueError):
            updater.stage_zip(make_zip(BASE, extra={"sin_listar.py": "x=1"}), Path(tempfile.mkdtemp()))
        with self.assertRaises(ValueError):
            updater.stage_zip(
                make_zip({k: v for k, v in BASE.items() if k != "app.py"}), Path(tempfile.mkdtemp())
            )
        with self.assertRaises(SyntaxError):
            updater.stage_zip(make_zip(dict(BASE, **{"roto.py": "def ("})), Path(tempfile.mkdtemp()))

    def test_install_removes_retired_modules_and_keeps_backup(self):
        root = Path(tempfile.mkdtemp())
        target = root / "Program"
        target.mkdir()
        for n in ("app.py", "core.py", "storage.py", "drive.py", "updater.py", "version.json"):
            (target / n).write_text("old " + n)
        stage = Path(tempfile.mkdtemp())
        updater.stage_zip(make_zip(dict(BASE, **{"skynet/core.py": "z=3"})), stage)
        updater.install(stage, target)
        self.assertEqual((target / "skynet/core.py").read_text(), "z=3")
        self.assertFalse((target / "storage.py").exists())  # retirado por la versión nueva
        self.assertIn("skynet/core.py", json.loads((target / "instalados.json").read_text()))
        snap = next((root / "Backup").glob("version-*"))
        self.assertEqual((snap / "storage.py").read_text(), "old storage.py")
        # una segunda actualización conoce exactamente lo instalado
        stage2 = Path(tempfile.mkdtemp())
        updater.stage_zip(make_zip(BASE), stage2)
        updater.install(stage2, target)
        self.assertFalse((target / "skynet/core.py").exists())


if __name__ == "__main__":
    unittest.main()
