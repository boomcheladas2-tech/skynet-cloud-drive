"""Ejecuta la interfaz Qt con un Qt simulado y llama a sus métodos con datos de ejemplo."""

import sys, types, gc, traceback, os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fakeqt

fakeqt.install()
from types import SimpleNamespace as NS

try:
    import telethon  # noqa: F401
except ImportError:
    for name in ("telethon", "telethon.tl", "telethon.tl.functions", "telethon.tl.functions.channels"):
        sys.modules[name] = types.ModuleType(name)
    sys.modules["telethon"].TelegramClient = object
    sys.modules["telethon"].errors = NS(FloodWaitError=Exception)
    sys.modules["telethon.tl.functions.channels"].CreateChannelRequest = object
for optional in ("qrcode",):
    try:
        __import__(optional)
    except ImportError:
        sys.modules[optional] = types.ModuleType(optional)
import skynet.ui_qt as ui

ui.launch_qt()
app = [o for o in gc.get_objects() if type(o).__name__ == "QtApp"][0]
app.channel = NS(id=1)
app.client = None
app.items = {
    1: dict(kind="file", name="foto.jpg", folder=[], size=123456, sha256="a" * 64),
    2: dict(kind="file", name="doc.pdf", folder=["Docs"], size=99, sha256="b" * 64),
    -3: dict(kind="folder", name="Vacia", folder=[]),
}
trash = {
    5: dict(
        kind="file",
        name="x.jpg",
        folder=["F"],
        size=1,
        sha256="c" * 64,
        trashed_at=1764800000,
        reason="version",
    ),
    -7: dict(kind="folder", name="Vieja", folder=[], trashed_at=0, reason=""),
    9: dict(
        kind="file",
        name="hoy.pdf",
        folder=[],
        size=5000,
        sha256="d" * 64,
        trashed_at=int(__import__("time").time()),
        reason="",
    ),
    10: dict(kind="file", name="sin_fecha.mp4", folder=["V"], size=7, sha256="e" * 64),
}
calls = [
    ("render", ()),
    ("update_dashboard", ()),
    ("update_preview", ()),
    ("state", ()),
    ("trash_window", (trash,)),
    ("settings", ()),
    ("show_transfers", ()),
    ("move_selected", ()),
    ("update_activity", (5,)),
    ("change_view", ("grid",)),
    ("change_view", ("list",)),
    ("go_home", ()),
    ("up", ()),
    ("measure_local", (None,)),
    ("load_settings", ()),
    ("context", (NS(),)),
    ("updates", ()),
    ("setup_tray", ()),
]
bad = 0
for name, args in calls:
    try:
        getattr(app, name)(*args)
        print("OK  ", name)
    except Exception as e:
        bad += 1
        print("FALLA", name, "->", type(e).__name__, e)
        traceback.print_exc(limit=3)
print("fallas:", bad)
os._exit(0)
