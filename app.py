"""SKYNET Cloud Drive — punto de entrada. El código está en el paquete skynet/ (0.17.0)."""

import sys, os, logging, faulthandler, multiprocessing
from skynet.controller import HOME
from skynet.core import rotate_log


def single_instance(name="Local\\SKYNETCloudDrive"):
    """0.16.0: una sola instancia por usuario de Windows (comparte sesión de Telegram y la letra T:)."""
    if os.name != "nt":
        return True
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, False, name)
    if not handle:
        return True  # si Windows no permite crear el mutex, no bloquear el arranque
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return False
    globals()["_INSTANCE_MUTEX"] = handle
    return True


def windows_identity():
    """0.19.2: la barra de tareas muestra el logo de SKYNET (no el de Python) y el acceso directo del
    escritorio toma el ícono nuevo. Lo del acceso directo se hace una vez, en segundo plano."""
    if os.name != "nt":
        return
    import ctypes, threading, subprocess

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SKYNET.CloudDrive")
    except Exception:
        logging.exception("Identidad de la app en la barra de tareas")
    import skynet

    ico = os.path.join(os.path.dirname(os.path.abspath(skynet.__file__)), "assets", "skynet.ico")
    marker = HOME / "icono.ok"
    if getattr(sys, "frozen", False) or not os.path.isfile(ico) or marker.is_file():
        return  # 0.20.0: la versión instalada (.exe) ya trae su ícono y su acceso directo

    def fix_shortcut():
        script = (
            "$w=New-Object -ComObject WScript.Shell; "
            "$p=Join-Path ([Environment]::GetFolderPath('Desktop')) 'SKYNET Cloud Drive.lnk'; "
            "if (Test-Path -LiteralPath $p) { $s=$w.CreateShortcut($p); $s.IconLocation=$env:SKYNET_ICON; $s.Save() }"
        )
        try:
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                env=dict(os.environ, SKYNET_ICON=ico),
                check=True,
                timeout=60,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            marker.write_text("1", encoding="utf-8")
        except Exception:
            logging.exception("Ícono del acceso directo")

    threading.Thread(target=fix_shortcut, daemon=True).start()


def missing_qt(error):
    logging.error("PySide6 no disponible: %s", error)
    if os.name == "nt":
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None,
            "Falta la interfaz Qt (PySide6).\nEjecuta iniciar.bat para reparar la instalación.\n\nDetalle en aplicacion.log",
            "SKYNET Cloud Drive",
            0x10,
        )
    return 1


def probe_root():
    """0.20.0: prueba de lectura de T: desde otro proceso (la usa el montaje cuando corre como .exe)."""
    try:
        n = len(os.listdir("T:/"))
    except OSError:
        return 3
    try:
        print("ROOT_OK", n)
    except Exception:
        pass
    return 0


def main():
    if "--probar-raiz" in sys.argv[1:]:
        return probe_root()
    rotate_log(HOME / "aplicacion.log")
    log = (HOME / "aplicacion.log").open("a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log
    if sys.stderr is None:
        sys.stderr = log
    logging.basicConfig(stream=log, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("telethon").setLevel(logging.WARNING)
    faulthandler.enable(file=log)
    if not single_instance():
        logging.warning("Otra instancia de SKYNET ya está abierta; se cancela este inicio")
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None,
            "SKYNET Cloud Drive ya está abierto.\nBúscalo en la barra de tareas o junto al reloj (bandeja del sistema).",
            "SKYNET Cloud Drive",
            0x40,
        )
        return 0
    windows_identity()
    try:
        # 0.19.2: trozos temporales que dejaron versiones anteriores al cortarse una subida grande
        from skynet.drive import clean_stale_parts

        freed = clean_stale_parts()
        if freed:
            logging.info("Trozos temporales antiguos borrados: %.1f GB", freed / 1e9)
    except Exception:
        logging.exception("Limpieza de trozos temporales")
    try:
        from PySide6 import QtWidgets, QtSvg  # noqa: F401  (verifica que Qt esté completo)
    except (ImportError, OSError) as error:
        return missing_qt(error)
    try:
        from skynet.ui_qt import launch_qt

        return launch_qt()
    except Exception:
        logging.exception("Fallo fatal")
        raise


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
