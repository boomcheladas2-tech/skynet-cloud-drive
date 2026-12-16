"""0.21.1: el panel muestra lo que hace el disco T: (carpetas, subidas, lecturas)."""

import os, sys, unittest
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_v192 as base  # noqa: E402,F401
from skynet.controller import Controller  # noqa: E402


class Label:
    def __init__(self):
        self.text = ""

    def configure(self, text):
        self.text = text


class ActivityTests(unittest.TestCase):
    def app(self):
        s = NS(
            _last_transfer=0,
            transfer_value=Label(),
            transfer_detail=Label(),
            rate_label=Label(),
            speeds=[],
            ui=lambda fn: fn(),
            human_size=Controller.human_size,
        )
        s.update_activity = s.speeds.append
        return s

    def test_folder_creation_is_shown(self):
        s = self.app()
        Controller.disk_activity(s, "Creando carpeta Fotos")
        self.assertEqual(s.transfer_value.text, "Disco T:")
        self.assertIn("Creando carpeta Fotos", s.rate_label.text)
        self.assertGreater(s._last_transfer, 0)

    def test_reads_show_speed(self):
        s = self.app()
        for _ in range(3):
            Controller.disk_activity(s, "Leyendo de T: video.mp4", 1 << 20)
        self.assertIn("/s", s.rate_label.text)
        self.assertEqual(s.speeds[-1], 3 * (1 << 20) / 3)


if __name__ == "__main__":
    unittest.main()


class InstallerScriptTests(unittest.TestCase):
    def test_waits_for_process_then_installs_with_log(self):
        from skynet import autoupdate

        text = autoupdate.installer_script(r"C:\A\SKYNET-Setup-0.21.2.exe", 4242, r"C:\Datos")
        self.assertIn('tasklist /FI "PID eq 4242"', text)
        self.assertIn("/SILENT", text)
        self.assertIn(r'/LOG="C:\Datos', text)
        self.assertLess(text.index(":espera"), text.index(":instalar"))
        self.assertNotIn("timeout /t", text)  # timeout falla sin consola
