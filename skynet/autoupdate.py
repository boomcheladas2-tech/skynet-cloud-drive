"""0.21.0: actualizaciones automáticas de la versión instalada (.exe) desde GitHub Releases.

GitHub Actions arma SKYNET-Setup-x.y.z.exe y SHA256SUMS.txt en cada versión publicada. La app consulta la
última versión, descarga el instalador, comprueba su SHA-256 contra SHA256SUMS.txt y lo ejecuta en silencio
cuando SKYNET ya se cerró; el instalador vuelve a abrir la app al terminar.
"""

import hashlib, json, logging, os, re, subprocess, time, urllib.request
from pathlib import Path

REPO = "boomcheladas2-tech/skynet-cloud-drive"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
HEADERS = {"User-Agent": "SKYNET-Cloud-Drive", "Accept": "application/vnd.github+json"}
SETUP_NAME = re.compile(r"SKYNET-Setup-(\d+\.\d+\.\d+)\.exe")
CHECK_EVERY = 6 * 3600  # revisión automática como mucho cada 6 h


def parse_version(text):
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", (text or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def _get(url, timeout, opener):
    return opener(urllib.request.Request(url, headers=HEADERS), timeout=timeout)


def latest(timeout=15, opener=urllib.request.urlopen):
    """La última versión publicada, o None si no hay ninguna con instalador."""
    with _get(API, timeout, opener) as r:
        data = json.loads(r.read().decode("utf-8"))
    version = parse_version(data.get("tag_name", ""))
    assets = data.get("assets") or []
    setup = next((a for a in assets if SETUP_NAME.fullmatch(a.get("name", ""))), None)
    sums = next((a for a in assets if a.get("name") == "SHA256SUMS.txt"), None)
    if not version or not setup:
        return None
    return {
        "version": ".".join(map(str, version)),
        "tuple": version,
        "name": setup["name"],
        "url": setup["browser_download_url"],
        "size": int(setup.get("size") or 0),
        "sums_url": sums["browser_download_url"] if sums else None,
        "notes": (data.get("body") or "").strip(),
    }


def is_newer(info, current):
    cur = parse_version(current)
    return bool(info and cur and info["tuple"] > cur)


def due(state_file, now=None):
    """¿Toca la revisión automática? (como mucho cada CHECK_EVERY segundos)."""
    now = time.time() if now is None else now
    try:
        last = json.loads(Path(state_file).read_text(encoding="utf-8")).get("revisado", 0)
    except (OSError, ValueError, AttributeError):
        last = 0
    return now - last >= CHECK_EVERY


def mark_checked(state_file, now=None):
    try:
        Path(state_file).write_text(
            json.dumps({"revisado": time.time() if now is None else now}), encoding="utf-8"
        )
    except OSError:
        logging.info("No se pudo guardar la fecha de revisión de actualizaciones", exc_info=True)


def expected_sha(info, timeout=30, opener=urllib.request.urlopen):
    if not info.get("sums_url"):
        raise ValueError("La versión publicada no trae su huella SHA-256; no se instala")
    with _get(info["sums_url"], timeout, opener) as r:
        text = r.read().decode("utf-8", "replace")
    for line in text.splitlines():
        parts = line.split()
        if (
            len(parts) >= 2
            and parts[-1].lstrip("*") == info["name"]
            and re.fullmatch("[0-9a-fA-F]{64}", parts[0])
        ):
            return parts[0].lower()
    raise ValueError("La huella SHA-256 del instalador no está publicada; no se instala")


def download(info, dest_dir, progress=None, opener=urllib.request.urlopen):
    """Descarga el instalador y verifica su SHA-256. Devuelve su ruta."""
    expected = expected_sha(info, opener=opener)
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    for old in dest_dir.glob("SKYNET-Setup-*.exe"):  # instaladores de actualizaciones anteriores
        old.unlink(missing_ok=True)
    target = dest_dir / info["name"]
    part = target.with_name(target.name + ".part")
    h = hashlib.sha256()
    done = 0
    try:
        with _get(info["url"], 60, opener) as r, open(part, "wb") as out:
            while True:
                chunk = r.read(1024 * 1024)
                if not chunk:
                    break
                h.update(chunk)
                out.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, info["size"] or done)
        if h.hexdigest() != expected:
            raise ValueError("La descarga no coincide con la huella publicada; no se instala")
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    return target


def installer_script(setup, pid, log_dir):
    """0.21.2: guion que espera a que SKYNET se cierre DE VERDAD (su proceso) y luego instala en silencio.

    En 0.21.0/0.21.1 se esperaban 8 s fijos: si SKYNET tardaba más en cerrarse (desmontar T:), el
    instalador la encontraba abierta y se cancelaba sin avisar. Todo queda anotado en actualizacion.log."""
    log = Path(log_dir) / "actualizacion.log"
    setup_log = Path(log_dir) / "actualizacion-instalador.log"
    return "\r\n".join(
        [
            "@echo off",
            f'set "LOG={log}"',
            'echo %date% %time% Esperando a que SKYNET se cierre (proceso {pid})>> "%LOG%"'.replace(
                "{pid}", str(pid)
            ),
            "set /a N=0",
            ":espera",
            f'tasklist /FI "PID eq {pid}" /NH 2>nul | find "{pid}" >nul || goto instalar',
            "set /a N+=1",
            "if %N% GEQ 120 goto instalar",
            "ping -n 2 127.0.0.1 >nul",
            "goto espera",
            ":instalar",
            'echo %date% %time% Instalando (esperado %N% s)>> "%LOG%"',
            f'"{setup}" /SILENT /SUPPRESSMSGBOXES /NORESTART /SP- /CLOSEAPPLICATIONS /LOG="{setup_log}"',
            'echo %date% %time% Instalador termino con codigo %errorlevel%>> "%LOG%"',
            "",
        ]
    )


def launch_installer(path, log_dir=None, pid=None):
    """Ejecuta el instalador en silencio en cuanto SKYNET se cierra; el instalador vuelve a abrir la app."""
    path = Path(path)
    log_dir = Path(log_dir) if log_dir else path.parent
    script = path.with_name("instalar-actualizacion.cmd")
    script.write_text(
        installer_script(path, pid or os.getpid(), log_dir),
        encoding="oem" if os.name == "nt" else "utf-8",
        errors="replace",
    )
    subprocess.Popen(
        ["cmd.exe", "/d", "/c", str(script)],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        cwd=str(path.parent),
    )
