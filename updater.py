"""Local, explicitly selected source updates. Never extracts arbitrary ZIP paths."""

import os, sys, zipfile, tempfile, shutil, subprocess, json
from pathlib import Path

ROOT = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "SkynetCloudDrive"
INSTALL = ROOT / "Program"
FILES = {
    "app.py",
    "core.py",
    "storage.py",
    "drive.py",
    "updater.py",
    "iniciar.bat",
    "requirements.txt",
    "README.txt",
    "version.json",
    "test_storage.py",
    "test_drive.py",
    "test_updater.py",
    "test_rename.py",
}
REQUIRED = FILES - {"test_storage.py", "test_drive.py", "test_updater.py", "test_rename.py"}
# 0.16.0: paquetes con manifest.json pueden traer módulos y carpetas nuevas (0.17+).
MANIFEST = "manifest.json"
MANIFEST_REQUIRED = {"app.py", "updater.py", "version.json", "iniciar.bat", "requirements.txt", MANIFEST}
ALLOWED_SUFFIXES = {
    ".py",
    ".txt",
    ".json",
    ".bat",
    ".md",
    ".svg",
    ".png",
    ".ico",
    ".qss",
    ".toml",
    ".cfg",
    ".iss",
    ".spec",
    ".ps1",
}
INSTALLED = "instalados.json"


def safe_member(name):
    """Ruta relativa simple: sin '..', sin unidad, sin barras invertidas, sin carpetas ocultas."""
    parts = name.split("/")
    return (
        bool(name)
        and not name.startswith("/")
        and "\\" not in name
        and ":" not in name
        and len(parts) <= 4
        and all(p and p not in (".", "..") and not p.startswith(".") for p in parts)
        and Path(name).suffix.lower() in ALLOWED_SUFFIXES
    )


def stage_zip(path, dest):
    with zipfile.ZipFile(path) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        names = [i.filename for i in infos]
        if len(names) != len(set(names)) or len(names) > 400:
            raise ValueError("Paquete SKYNET inválido o incompatible")
        if sum(i.file_size for i in infos) > 20_000_000:
            raise ValueError("Paquete demasiado grande")
        if MANIFEST in names:
            manifest = json.loads(z.read(MANIFEST))
            listed = manifest.get("files") if isinstance(manifest, dict) else None
            if (
                not isinstance(listed, list)
                or set(listed) | {MANIFEST} != set(names)
                or not MANIFEST_REQUIRED.issubset(names)
                or not all(isinstance(n, str) and safe_member(n) for n in names)
            ):
                raise ValueError("Paquete SKYNET inválido o incompatible")
        elif not REQUIRED.issubset(names) or not set(names) <= FILES:
            raise ValueError("Paquete SKYNET inválido o incompatible")
        for n in names:
            data = z.read(n)
            if n.endswith(".py"):
                compile(data, n, "exec")
            target = dest / n
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    v = json.loads((dest / "version.json").read_text())
    if v.get("product") != "SKYNET Cloud Drive":
        raise ValueError("Producto incorrecto")
    return v["version"]


def version_key(v):
    return tuple(int(x) for x in v.split("."))


CORE = {"app.py", "updater.py", "version.json"}


def staged_files(stage):
    """Archivos del paquete: los del manifiesto o, en paquetes antiguos, la lista fija FILES."""
    stage = Path(stage)
    try:
        listed = json.loads((stage / MANIFEST).read_text(encoding="utf-8"))["files"]
        names = {n for n in listed if isinstance(n, str) and safe_member(n)} | {MANIFEST}
    except (OSError, ValueError, KeyError, TypeError):
        names = FILES
    return sorted(n for n in names if (stage / n).is_file())


def installed_files(target):
    try:
        listed = json.loads((target / INSTALLED).read_text(encoding="utf-8"))
        if isinstance(listed, list):
            return {n for n in listed if isinstance(n, str) and safe_member(n)}
    except (OSError, ValueError):
        pass
    return {n for n in FILES if (target / n).is_file()}


def install(stage, target=INSTALL):
    target.mkdir(parents=True, exist_ok=True)
    backup = target.parent / "Backup"
    backup.mkdir(exist_ok=True)
    snapshot = Path(tempfile.mkdtemp(prefix="version-", dir=backup))
    old = installed_files(target)
    new = staged_files(stage)
    for n in old:
        if (target / n).is_file():
            (snapshot / n).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target / n, snapshot / n)
    (snapshot / INSTALLED).write_text(json.dumps(sorted(old)), encoding="utf-8")
    try:
        for n in new:
            (target / n).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(Path(stage) / n, target / n)
        for n in old - set(new):  # módulos retirados por la versión nueva
            (target / n).unlink(missing_ok=True)
        (target / INSTALLED).write_text(json.dumps(new), encoding="utf-8")
    except Exception:
        for n in set(new) | old:
            if (snapshot / n).exists():
                (target / n).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(snapshot / n, target / n)
            elif (target / n).exists():
                (target / n).unlink()
        (target / INSTALLED).write_text(json.dumps(sorted(old)), encoding="utf-8")
        raise
    for p in sorted(backup.glob("version-*"), key=lambda p: p.stat().st_mtime, reverse=True)[2:]:
        shutil.rmtree(p)


def launch(target=INSTALL):
    subprocess.Popen(
        [str(target / ".venv" / "Scripts" / "python.exe"), str(target / "updater.py"), "start"],
        cwd=target,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def bootstrap():
    source = Path(__file__).resolve().parent
    ROOT.mkdir(parents=True, exist_ok=True)
    complete = all((INSTALL / n).is_file() for n in CORE)
    if source != INSTALL.resolve():
        if not complete or version_key(
            json.loads((source / "version.json").read_text())["version"]
        ) >= version_key(json.loads((INSTALL / "version.json").read_text())["version"]):
            install(source)
    missing = [n for n in CORE if not (INSTALL / n).is_file()]
    if missing:
        raise RuntimeError(f"Instalacion incompleta en {INSTALL}: {missing}")
    return INSTALL


def shortcut(target, pythonw):
    env = dict(
        os.environ,
        SKYNET_EXE=str(pythonw),
        SKYNET_APP=str(target / "app.py"),
        SKYNET_DIR=str(target),
        SKYNET_ICON=str(target / "skynet" / "assets" / "skynet.ico"),
    )
    # 0.19.2: el acceso directo usa el logo de SKYNET si está instalado
    script = "$w=New-Object -ComObject WScript.Shell; $p=Join-Path ([Environment]::GetFolderPath('Desktop')) 'SKYNET Cloud Drive.lnk'; $s=$w.CreateShortcut($p); $s.TargetPath=$env:SKYNET_EXE; $s.Arguments=[char]34+$env:SKYNET_APP+[char]34; $s.WorkingDirectory=$env:SKYNET_DIR; if (Test-Path -LiteralPath $env:SKYNET_ICON) { $s.IconLocation=$env:SKYNET_ICON }; $s.Save()"
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env=env,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def start():
    import traceback

    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / "instalacion.log").open("w", encoding="utf-8") as log:
        try:
            print("Origen:", Path(__file__).resolve(), "Destino:", INSTALL, file=log, flush=True)
            target = bootstrap()
            env = target / ".venv"
            exe = env / "Scripts" / "python.exe"
            if not exe.is_file() or not (env / "pyvenv.cfg").is_file():
                base = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Python" / "Python312" / "python.exe"
                if not base.is_file():
                    base = Path(sys._base_executable)
                subprocess.run(
                    [str(base), "-m", "venv", str(env)], check=True, stdout=log, stderr=subprocess.STDOUT
                )
            if not exe.is_file():
                raise RuntimeError(f"Python virtual no encontrado: {exe}")
            subprocess.run(
                [str(exe), "-m", "pip", "install", "-r", str(target / "requirements.txt")],
                cwd=target,
                check=True,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            # 0.17.0: Qt es obligatorio (la interfaz Tk de recuperación se eliminó).
            if subprocess.run(
                [str(exe), "-c", "from PySide6 import QtWidgets, QtSvg"], stdout=log, stderr=subprocess.STDOUT
            ).returncode:
                print("Instalando PySide6 (puede tardar varios minutos)...", file=log, flush=True)
                subprocess.run(
                    [
                        str(exe),
                        "-m",
                        "pip",
                        "install",
                        "--retries",
                        "10",
                        "--timeout",
                        "300",
                        "PySide6>=6.8,<7",
                    ],
                    cwd=target,
                    check=True,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=3600,
                )
                if subprocess.run(
                    [str(exe), "-c", "from PySide6 import QtWidgets, QtSvg"],
                    stdout=log,
                    stderr=subprocess.STDOUT,
                ).returncode:
                    raise RuntimeError("PySide6 instalado pero no carga; revisa este registro")
            print("Iniciando aplicacion...", file=log, flush=True)
            pythonw = exe.with_name("pythonw.exe")
            if not pythonw.is_file():
                raise RuntimeError("Falta pythonw.exe")
            try:
                shortcut(target, pythonw)
            except Exception:
                traceback.print_exc(file=log)
            subprocess.Popen(
                [str(pythonw), str(target / "app.py")],
                cwd=target,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
            )
        except Exception:
            traceback.print_exc(file=log)
            raise


def schedule(path=None, restore=False):
    ROOT.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="update-", dir=ROOT))
    try:
        stage = work / "stage"
        stage.mkdir()
        if restore:
            candidates = sorted(
                (ROOT / "Backup").glob("version-*"), key=lambda p: p.stat().st_mtime, reverse=True
            )
            candidates = [
                p
                for p in candidates
                if (p / "version.json").exists()
                and {"app.py", "updater.py", "version.json"}.issubset({x.name for x in p.iterdir()})
            ]
            if not candidates:
                raise ValueError("No hay una versión anterior disponible")
            for p in candidates[0].rglob("*"):
                rel = p.relative_to(candidates[0]).as_posix()
                if p.is_file() and rel != INSTALLED and safe_member(rel):
                    (stage / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(p, stage / rel)
        else:
            new = stage_zip(path, stage)
            old = json.loads((INSTALL / "version.json").read_text())["version"]
            if version_key(new) <= version_key(old):
                raise ValueError("Selecciona una versión más reciente")
        shutil.copy2(__file__, work / "helper.py")
        subprocess.Popen(
            [
                str(Path(sys.executable).with_name("python.exe")),
                str(work / "helper.py"),
                "apply",
                str(os.getpid()),
                str(work),
            ],
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
        )
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "apply":
        import ctypes

        pid = int(sys.argv[2])
        work = Path(sys.argv[3])
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = ctypes.c_void_p
        k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        h = k.OpenProcess(0x100000, False, pid)
        if h:
            result = k.WaitForSingleObject(h, 30000)
            k.CloseHandle(h)
            if result != 0:
                print("SKYNET no se cerró. Actualización cancelada.")
                sys.exit(1)
        try:
            install(work / "stage")
            launch()
        except Exception as e:
            print("Error:", e)
            input("Pulsa Enter para cerrar")
        finally:
            shutil.rmtree(work, ignore_errors=True)
    elif len(sys.argv) > 1 and sys.argv[1] == "start":
        start()
    else:
        bootstrap()
