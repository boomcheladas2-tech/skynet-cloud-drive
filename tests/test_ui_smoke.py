"""Recorre la interfaz Qt con un Qt simulado (proceso aparte) para detectar errores de Python.

No reemplaza probar la ventana real: detecta nombres o métodos rotos (como el fallo de
human_size de 0.17.0/0.18.0/0.18.1 que impedía mostrar la lista y la papelera)."""

import os, subprocess, sys, tempfile, unittest
from pathlib import Path


class UiSmokeTest(unittest.TestCase):
    def test_all_screens_run_without_python_errors(self):
        root = Path(__file__).resolve().parents[1]
        env = dict(
            os.environ,
            PYTHONPATH=str(root),
            LOCALAPPDATA=tempfile.mkdtemp(),
            PYTHONIOENCODING="utf-8",
            PYTHONUTF8="1",
        )
        r = subprocess.run(
            [sys.executable, str(root / "tests" / "ui_smoke.py")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=120,
            cwd=root,
        )
        self.assertIn("fallas: 0", r.stdout, r.stdout[-3000:] + r.stderr[-3000:])


if __name__ == "__main__":
    unittest.main()
