# -*- mode: python ; coding: utf-8 -*-
# 0.20.0: empaqueta SKYNET Cloud Drive como SKYNET.exe (carpeta dist\SKYNET). Lo usa construir.bat.
import os
from PyInstaller.utils.hooks import collect_submodules

root = os.path.abspath(os.path.join(SPECPATH, ".."))
icon = os.path.join(root, "skynet", "assets", "skynet.ico")

a = Analysis(
    [os.path.join(root, "app.py")],
    pathex=[root],
    datas=[(os.path.join(root, "skynet", "assets"), os.path.join("skynet", "assets"))],
    hiddenimports=collect_submodules("skynet")
    + collect_submodules("telethon")
    + collect_submodules("refuse")
    + ["cryptg", "qrcode", "PIL.Image", "PySide6.QtSvg"],
    excludes=["tkinter", "updater"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SKYNET",
    icon=icon,
    console=False,
    disable_windowed_traceback=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="SKYNET")
