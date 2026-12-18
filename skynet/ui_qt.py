"""Interfaz Qt (PySide6) de SKYNET Cloud Drive. Desde 0.17.0 es la única interfaz."""

import sys, logging, asyncio, threading, queue, json, os
from pathlib import Path
import qrcode
from .controller import *
from . import controller as _controller
from . import VERSION

messagebox = simpledialog = filedialog = None


def launch_qt():
    from PySide6 import QtCore as C, QtGui as G, QtWidgets as W, QtSvg
    import math, time
    from PIL import Image

    class Value:
        def __init__(self, label):
            self.label = label

        def configure(self, **kw):
            if "text" in kw:
                self.label.setText(str(kw["text"]))

        config = configure

        def set(self, v):
            self.label.setText(str(v))

    class Progress:
        def __init__(self, w):
            self.w = w

        def configure(self, **kw):
            self.w.setValue(int(kw.get("value", 0)))

        def __setitem__(self, k, v):
            self.configure(value=v)

    class Root:
        def __init__(self, w):
            self.w = w

        def after(self, ms, fn):
            C.QTimer.singleShot(ms, fn)

        def destroy(self):
            self.w.exiting = True
            self.w.close()
            W.QApplication.quit()

        def withdraw(self):
            self.w.hide()

        def deiconify(self):
            self.w.showNormal()

        def lift(self):
            self.w.raise_()
            self.w.activateWindow()

    class Tree:
        def __init__(self, w):
            self.w = w

        def selection(self):
            return tuple(i.data(C.Qt.ItemDataRole.UserRole) for i in self.w.selectedItems())

    from functools import lru_cache

    @lru_cache(maxsize=1)
    def app_icon():
        """0.19.2: logo de la app (nube con disco) para ventana, barra de tareas y bandeja."""
        assets = Path(__file__).resolve().parent / "assets"
        for name in ("skynet.ico", "skynet.svg", "skynet.png"):
            p = assets / name
            if p.is_file():
                ic = G.QIcon(str(p))
                if not ic.isNull():
                    return ic
        return icon("cloud")

    @lru_cache(maxsize=96)
    def icon(kind, color="#39e5ea", size=64):
        paths = {
            "cloud": '<path d="M16 48C1 48 1 28 16 26C17 5 46 4 49 26C66 27 66 48 51 48H43M20 48h-4M23 48l13-13M32 48l10-10"/>',
            "home": '<path d="M7 30L32 8l25 22M15 27v28h13V38h9v17h12V27"/>',
            "folder": '<path d="M7 18h18l7 7h25v29H7z"/>',
            "refresh": '<path d="M53 27A22 22 0 1 0 53 41M53 9v18H35"/>',
            "disk": '<path d="M7 30l10-20h30l10 20v24H7zM7 30h50M13 43h29"/><circle cx="49" cy="43" r="2"/>',
            "transfer": '<path d="M18 55V9M7 20L18 9l11 11M46 9v46M35 44l11 11 11-11"/>',
            "cache": '<ellipse cx="32" cy="14" rx="23" ry="9"/><path d="M9 14v36c0 12 46 12 46 0V14M9 32c0 12 46 12 46 0"/>',
            "trash": '<path d="M8 15h48M23 15V8h18v7M15 15l4 40h26l4-40M27 25v20M37 25v20"/>',
            "settings": '<circle cx="32" cy="32" r="11"/><path d="M27 5h10l2 8 7 4 8-2 5 9-6 6v5l6 6-5 9-8-2-7 4-2 7H27l-2-7-7-4-8 2-5-9 6-6v-5l-6-6 5-9 8 2 7-4z"/>',
            "upload": '<path d="M32 46V8M17 23L32 8l15 15M9 43v13h46V43"/>',
            "download": '<path d="M32 8v38M17 31l15 15 15-15M9 43v13h46V43"/>',
            "add": '<path d="M5 18h21l8 8h25v28H5zM32 32v16M24 40h16"/>',
            "back": '<path d="M51 32H10M25 17L10 32l15 15"/>',
            "grid": '<rect x="8" y="8" width="19" height="19" rx="2"/><rect x="37" y="8" width="19" height="19" rx="2"/><rect x="8" y="37" width="19" height="19" rx="2"/><rect x="37" y="37" width="19" height="19" rx="2"/>',
            "list": '<path d="M20 15h36M20 32h36M20 49h36M8 15h2M8 32h2M8 49h2"/>',
            "telegram": '<path d="M5 28L59 7 47 57 30 41 20 49 22 33 49 16 17 30z"/>',
            "image": '<rect x="7" y="10" width="50" height="44" rx="5"/><circle cx="22" cy="24" r="5"/><path d="M8 48l15-15 10 10 10-17 14 20"/>',
            "clock": '<circle cx="32" cy="32" r="24"/><path d="M32 15v18l12 8"/>',
        }
        defs = '<defs><linearGradient id="folder" x1="0%" y1="0%" x2="0%" y2="100%"><stop stop-color="#49f3f2"/><stop offset="1" stop-color="#0085a5"/></linearGradient></defs>'
        if kind == "Carpeta":
            body = '<path fill="#0b7086" stroke="#34dce6" d="M5 15h22l7 7h24v32H5z"/><path fill="url(#folder)" stroke="#87fffa" d="M5 25h54l-3 30H8z"/>'
        elif kind in paths:
            body = paths[kind]
            if kind == "cloud":
                body = '<g stroke="#0a5966" stroke-width="8" opacity=".5">' + body + "</g>" + body
        else:
            fills = {
                "PDF": "#df3c51",
                "Word": "#236ee1",
                "Excel": "#129c63",
                "ZIP": "#d89a26",
                "Imagen": "#268ea9",
                "Video": "#7855df",
                "PowerPoint": "#e67531",
            }
            fill = fills.get(kind, "#526f8d")
            text = {
                "PDF": "PDF",
                "Word": "W",
                "Excel": "X",
                "ZIP": "ZIP",
                "Imagen": "",
                "Video": "",
                "PowerPoint": "P",
            }.get(kind, "DOC")
            body = f'<path fill="{fill}" stroke="none" d="M13 4h26l13 13v43H13z"/><path fill="#fff" opacity=".45" stroke="none" d="M39 4v13h13z"/>'
            if kind == "Imagen":
                body += '<g stroke="white" stroke-width="2"><circle cx="25" cy="27" r="4"/><path d="M18 49l10-11 7 7 7-12 7 16"/></g>'
            elif kind == "Video":
                body += '<path fill="white" stroke="none" d="M26 26l15 10-15 10z"/>'
            else:
                body += f'<text x="32" y="43" fill="white" stroke="none" font-family="Segoe UI,sans-serif" font-size="13" font-weight="700" text-anchor="middle">{text}</text>'
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">{defs}<g fill="none" stroke="{color}" stroke-width="2.7" stroke-linecap="round" stroke-linejoin="round">{body}</g></svg>'
        pm = G.QPixmap(size, size)
        pm.fill(C.Qt.GlobalColor.transparent)
        painter = G.QPainter(pm)
        renderer = QtSvg.QSvgRenderer(C.QByteArray(svg.encode()))
        renderer.render(painter)
        painter.end()
        return G.QIcon(pm)

    class Wave(W.QWidget):
        def __init__(self):
            super().__init__()
            self.samples = []
            self.setMinimumHeight(30)

        def paintEvent(self, e):
            p = G.QPainter(self)
            p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
            w, h = self.width(), self.height()
            if len(self.samples) > 1:
                peak = max(self.samples) or 1
                path = G.QPainterPath()
                path.moveTo(0, h - 4 - self.samples[0] * (h - 8) / peak)
                for i, v in enumerate(self.samples[1:], 1):
                    path.lineTo(i * w / (len(self.samples) - 1), h - 4 - v * (h - 8) / peak)
                area = G.QPainterPath(path)
                area.lineTo(w, h)
                area.lineTo(0, h)
                area.closeSubpath()
                grad = G.QLinearGradient(0, 0, 0, h)
                grad.setColorAt(0, G.QColor(20, 233, 219, 90))
                grad.setColorAt(1, G.QColor(20, 233, 219, 0))
                p.fillPath(area, grad)
                p.setPen(G.QPen(G.QColor("#07505a"), 5))
                p.drawPath(path)
                p.setPen(G.QPen(G.QColor("#14e9db"), 2))
                p.drawPath(path)
            else:
                p.setPen(G.QPen(G.QColor("#24495b"), 1))
                p.drawLine(0, h // 2, w, h // 2)

    class CyberArt(W.QWidget):
        def __init__(self):
            super().__init__()
            self.setMinimumHeight(72)
            self.setMaximumHeight(130)

        def paintEvent(self, e):
            p = G.QPainter(self)
            p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
            w, h = self.width(), self.height()
            for j in range(11):
                path = G.QPainterPath()
                for x in range(0, w + 3, 3):
                    y = (
                        h * (0.83 - 0.60 * x / max(w, 1))
                        + math.sin(x / 31 + j * 0.19) * (12 + j * 0.9)
                        + j * 0.8
                    )
                    if x == 0:
                        path.moveTo(x, y)
                    else:
                        path.lineTo(x, y)
                color = G.QColor("#1be5ef")
                color.setAlpha(20 + j * 7)
                p.setPen(G.QPen(color, 1.4))
                p.drawPath(path)

    class Window(W.QMainWindow):
        exiting = False

        def closeEvent(self, e):
            if self.exiting:
                e.accept()
            else:
                e.ignore()
                self.controller.close()

        # 0.22.0: arrastrar archivos o carpetas a la ventana los sube a la carpeta que se está viendo
        def dragEnterEvent(self, e):
            if e.mimeData().hasUrls():
                e.acceptProposedAction()

        def dragMoveEvent(self, e):
            if e.mimeData().hasUrls():
                e.acceptProposedAction()

        def dropEvent(self, e):
            paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
            if paths:
                e.acceptProposedAction()
                self.controller.upload_paths(paths, list(self.controller.folder))

    class QtApp(Controller):
        def __init__(self, w):
            self.w = w
            self.r = Root(w)
            w.controller = self
            self.loop = asyncio.new_event_loop()
            threading.Thread(target=self.loop.run_forever, daemon=True).start()
            self.events = queue.Queue()
            self.client = None
            self.channel = None
            self.system = None
            self.items = {}
            self.folder = []
            self.busy = False
            self.retry_after = 0
            self.auto_enabled = True
            self.mount_auto = False
            self.mount_attempted = False
            self.auth_required = False
            self.tray = None
            self.disk_verified = False
            self._cache_job = False
            self._cache_last = 0
            self._last_transfer = 0
            self._transfer_sample = None
            self.rate_samples = []
            self.buttons = []
            self.view_mode = "grid"
            self.preview_key = None
            self.qr_window = None
            self.thumbs = {}
            self.thumb_failed = set()
            self.thumb_future = None
            self.thumb_scope = None
            self.preview_key = None
            w.setWindowTitle(f"SKYNET Cloud Drive | {VERSION} Cyber • Qt")
            w.resize(1500, 850)
            w.setMinimumSize(1120, 700)
            w.setWindowIcon(app_icon())
            central = W.QWidget()
            w.setCentralWidget(central)
            layout = W.QHBoxLayout(central)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)
            side = W.QFrame(objectName="sidebar")
            side.setFixedWidth(260)
            sl = W.QVBoxLayout(side)
            sl.setContentsMargins(18, 22, 18, 18)
            sl.setSpacing(9)
            layout.addWidget(side)
            brand = W.QHBoxLayout()
            mark = W.QLabel()
            mark.setPixmap(app_icon().pixmap(58, 58))
            brand.addWidget(mark)
            brandtext = W.QVBoxLayout()
            brandtext.setSpacing(0)
            brandtext.addWidget(W.QLabel("SKYNET", objectName="brand"))
            brandtext.addWidget(W.QLabel("Cloud Drive", objectName="brandSub"))
            brand.addLayout(brandtext)
            brand.addStretch()
            sl.addLayout(brand)
            sl.addSpacing(20)

            def btn(parent, text, fn, active=False, nav=False, primary=False, symbol=None):
                b = W.QPushButton(text)
                b.setProperty("nav", nav)
                b.setProperty("primary", primary)
                b.clicked.connect(lambda checked=False: fn())
                parent.addWidget(b)
                if symbol:
                    b.setIcon(icon(symbol, size=32))
                    b.setIconSize(C.QSize(23 if nav else 19, 23 if nav else 19))
                if active:
                    self.buttons.append(b)
                return b

            def label(text, style="muted"):
                return W.QLabel(text, objectName=style)

            btn(sl, "Inicio", self.go_home, True, True, True, "home")
            btn(sl, "Mis archivos", self.go_home, True, True, False, "folder")
            btn(sl, "Recargar archivos", self.refresh, True, True, False, "refresh")
            sl.addSpacing(10)
            sl.addWidget(label("ALMACENAMIENTO", "section"))
            # 0.22.0: sin disco T:; en su lugar, subir una carpeta completa
            self.mount_btn = btn(sl, "Subir carpeta", self.upload_folder, True, True, False, "folder")
            btn(sl, "Transferencias", self.show_transfers, False, True, False, "transfer")
            btn(sl, "Papelera", self.show_trash, True, True, False, "trash")
            sl.addSpacing(10)
            sl.addWidget(label("SISTEMA", "section"))
            btn(sl, "Configuración", self.settings, False, True, False, "settings")
            btn(sl, "Actualizaciones", self.updates, False, True, False, "refresh")
            sl.addStretch()
            sl.addWidget(CyberArt())
            self.connection = Value(label("●  Desconectado", "connected"))
            connection_box = W.QFrame(objectName="connectionBox")
            cb = W.QHBoxLayout(connection_box)
            tg = W.QLabel()
            tg.setPixmap(icon("telegram").pixmap(34, 34))
            cb.addWidget(tg)
            cb.addWidget(self.connection.label, 1)
            self.connection.label.setWordWrap(True)
            sl.addWidget(connection_box)
            self.connect_btn = btn(sl, "Vincular Telegram", self.connect, False, False, True)
            sl.addWidget(label("CYBER EDITION  /  " + VERSION))
            main = W.QWidget()
            ml = W.QVBoxLayout(main)
            ml.setContentsMargins(18, 17, 18, 12)
            ml.setSpacing(12)
            layout.addWidget(main, 1)
            head = W.QHBoxLayout()
            title = W.QVBoxLayout()
            hero = label("Bienvenido a SKYNET Cloud Drive", "hero")
            hero.setWordWrap(True)
            title.addWidget(hero)
            title.addWidget(label("Tu nube personal en Telegram, ahora como un disco en tu PC."))
            head.addLayout(title, 1)
            art = CyberArt()
            art.setMinimumWidth(0)
            art.setMaximumWidth(190)
            art.setFixedHeight(66)
            head.addWidget(art)
            self.header_connection = Value(label("●  Sin conexión", "connected"))
            self.header_connection.label.setObjectName("badge")
            head.addWidget(self.header_connection.label)
            ml.addLayout(head)
            cards = W.QHBoxLayout()
            cards.setSpacing(12)
            ml.addLayout(cards)

            def card(symbol, title, initial, detail):
                box = W.QFrame(objectName="card")
                box.setMinimumHeight(126)
                h = W.QHBoxLayout(box)
                h.setContentsMargins(15, 12, 12, 12)
                pic = W.QLabel()
                pic.setPixmap(icon(symbol).pixmap(55, 55))
                h.addWidget(pic, 0, C.Qt.AlignmentFlag.AlignTop)
                v = W.QVBoxLayout()
                ct = label(title, "cardtitle")
                ct.setWordWrap(True)
                v.addWidget(ct)
                a = Value(label(initial, "metric"))
                a.label.setWordWrap(True)
                d = Value(label(detail))
                d.label.setWordWrap(True)
                v.addWidget(a.label)
                v.addWidget(d.label)
                v.addStretch()
                h.addLayout(v, 1)
                cards.addWidget(box, 1)
                return a, d

            self.cloud_value, self.cloud_detail = card(
                "cloud", "Almacenamiento en Telegram", "—", "Sin cuota total publicada"
            )
            self.disk_value, self.disk_detail = card(
                "transfer", "Cola de subida", "Vacía", "Todo está en Telegram"
            )
            self.transfer_value, self.transfer_detail = card(
                "transfer", "Transferencias", "—", "Sin tráfico reciente"
            )
            self.cache_value, self.cache_detail = card(
                "cache", "Caché local", "—", "Miniaturas y vistas previas"
            )
            strip = W.QFrame(objectName="card")
            st = W.QHBoxLayout(strip)
            self.rate_label = Value(label("Transferencia actual  ·  —", "connected"))
            pulse = W.QLabel()
            pulse.setPixmap(icon("transfer").pixmap(30, 30))
            st.addWidget(pulse)
            st.addWidget(self.rate_label.label, 2)
            self.pending_label = Value(label("Pendientes locales: —"))
            st.addWidget(self.pending_label.label, 1)
            # 0.19.2: acceso directo para ver o cancelar la subida en curso (siempre habilitado)
            btn(st, "Ver / cancelar", self.show_transfers)
            self.wave = Wave()
            self.wave.setMaximumWidth(310)
            self.wave.setMinimumWidth(95)
            st.addWidget(self.wave, 1)
            ml.addWidget(strip)
            shell = W.QFrame(objectName="shell")
            sv = W.QVBoxLayout(shell)
            sv.setContentsMargins(12, 10, 12, 12)
            sv.setSpacing(9)
            ml.addWidget(shell, 1)
            nav = W.QHBoxLayout()
            btn(nav, "", self.up, True, False, False, "back")
            self.location = label("T: /", "cardtitle")
            nav.addWidget(self.location, 1)
            self.search = W.QLineEdit()
            self.search.setPlaceholderText("Buscar en esta carpeta…")
            self.search.setMinimumWidth(200)
            self.search.setMaximumWidth(380)
            self.search.setClearButtonEnabled(True)
            nav.addWidget(self.search)
            self.search.textChanged.connect(lambda _: self.render())
            self.grid_btn = btn(nav, "", lambda: self.change_view("grid"), False, False, False, "grid")
            self.list_btn = btn(nav, "", lambda: self.change_view("list"), False, False, False, "list")
            self.grid_btn.setToolTip("Vista de cuadrícula")
            self.list_btn.setToolTip("Vista de lista")
            self.grid_btn.setCheckable(True)
            self.list_btn.setCheckable(True)
            sv.addLayout(nav)
            bar = W.QHBoxLayout()
            btn(bar, "Subir archivos", self.upload, True, False, True, "upload")
            btn(bar, "Subir carpeta", self.upload_folder, True, False, False, "folder")
            btn(bar, "Nueva carpeta", self.new_folder, True, False, False, "add")
            btn(bar, "Descargar", self.download, True, False, False, "download")
            btn(bar, "Eliminar", self.trash_selected, True, False, False, "trash")
            bar.addStretch()
            self.sort = W.QComboBox()
            self.sort.addItems(["Nombre (A–Z)", "Nombre (Z–A)"])
            self.sort.currentIndexChanged.connect(lambda _: self.render())
            bar.addWidget(self.sort)
            sv.addLayout(bar)
            split = W.QSplitter()
            sv.addWidget(split, 1)
            self.files = W.QListWidget()
            self.files.setSelectionMode(W.QAbstractItemView.SelectionMode.SingleSelection)
            self.files.setContextMenuPolicy(C.Qt.ContextMenuPolicy.CustomContextMenu)
            self.files.customContextMenuRequested.connect(self.context)
            self.files.itemSelectionChanged.connect(self.update_preview)
            self.files.itemDoubleClicked.connect(lambda item: self.activate())
            self.tree = Tree(self.files)
            split.addWidget(self.files)
            delete_key = G.QShortcut(G.QKeySequence("Delete"), self.files)
            delete_key.setContext(C.Qt.ShortcutContext.WidgetShortcut)
            delete_key.activated.connect(self.trash_selected)
            preview = W.QFrame(objectName="preview")
            preview.setMinimumWidth(225)
            preview.setMaximumWidth(340)
            pv = W.QVBoxLayout(preview)
            pv.addWidget(label("VISTA PREVIA", "section"))
            self.preview_icon = W.QLabel()
            self.preview_icon.setAlignment(C.Qt.AlignmentFlag.AlignCenter)
            self.preview_icon.setMinimumHeight(180)
            pv.addWidget(self.preview_icon)
            self.preview_name = label("Selecciona un elemento", "cardtitle")
            self.preview_name.setWordWrap(True)
            pv.addWidget(self.preview_name)
            self.preview_info = label("Aquí verás sus detalles.")
            self.preview_info.setWordWrap(True)
            pv.addWidget(self.preview_info)
            self.preview_button = btn(
                pv, "Cargar vista previa", self.load_preview, False, False, False, "image"
            )
            self.preview_download = btn(pv, "Descargar", self.download, False, False, False, "download")
            pv.addStretch()
            split.addWidget(preview)
            split.setStretchFactor(0, 4)
            split.setStretchFactor(1, 1)
            split.setSizes([950, 260])
            footer = W.QFrame(objectName="card")
            fl = W.QHBoxLayout(footer)
            self.status = Value(label("Conecta tu cuenta para comenzar", "muted"))
            fl.addWidget(self.status.label, 2)
            self.footer_disk = label("T: desconectado", "connected")
            fl.addWidget(self.footer_disk)
            self.footer_conn = label("Telegram: —")
            fl.addWidget(self.footer_conn)
            self.footer_rate = label("Actividad: —")
            fl.addWidget(self.footer_rate)
            progress = W.QProgressBar()
            progress.setRange(0, 100)
            progress.setFixedWidth(160)
            self.progress = Progress(progress)
            fl.addWidget(progress)
            ml.addWidget(footer)
            self.change_view("grid")
            self.load_settings()
            self.state()
            self.r.after(80, self.poll)
            self.r.after(500, self.auto_connect)
            self.r.after(1000, self.update_dashboard)
            self.setup_tray()
            self.r.after(1200, self.thumbnail_tick)
            self.r.after(20000, self.update_tick)  # 0.21.0: revisa si hay versión nueva (solo .exe)

        def change_view(self, mode):
            self.view_mode = mode
            grid = mode == "grid"
            self.grid_btn.setChecked(grid)
            self.list_btn.setChecked(not grid)
            self.files.setViewMode(W.QListView.ViewMode.IconMode if grid else W.QListView.ViewMode.ListMode)
            self.files.setIconSize(C.QSize(100, 82) if grid else C.QSize(32, 32))
            self.files.setGridSize(C.QSize(168, 150) if grid else C.QSize())
            self.files.setResizeMode(W.QListView.ResizeMode.Adjust)
            self.files.setMovement(W.QListView.Movement.Static)
            self.files.setWordWrap(grid)
            self.files.setTextElideMode(C.Qt.TextElideMode.ElideMiddle)
            self.render()

        def render(self):
            old = self.tree.selection()
            self.files.blockSignals(True)
            self.files.clear()
            self.location.setText("T: /" + "/".join(self.folder))
            query = self.search.text().strip().casefold()
            folders = set()
            all_dirs = set()
            total = 0
            count = 0
            entries = []
            for i, m in self.items.items():
                path = m["folder"]
                full = path + [m["name"]] if m["kind"] == "folder" else path
                for j in range(1, len(full) + 1):
                    all_dirs.add(tuple(full[:j]))
                if full[: len(self.folder)] == self.folder and len(full) > len(self.folder):
                    folders.add(full[len(self.folder)])
                if m["kind"] == "file":
                    total += m["size"]
                    count += 1
                    if path == self.folder and query in m["name"].casefold():
                        entries.append(
                            (f"f{i}", m["name"], self.file_kind(m["name"]), self.human_size(m["size"]))
                        )
            entries = [
                ("d" + n, n, "Carpeta", "")
                for n in sorted(folders, key=str.casefold, reverse=self.sort.currentIndex() == 1)
                if query in n.casefold()
            ] + sorted(entries, key=lambda x: x[1].casefold(), reverse=self.sort.currentIndex() == 1)
            for key, name, kind, size in entries:
                item = W.QListWidgetItem(
                    self.thumbnail_icon(key, kind),
                    name + ("\n" if self.view_mode == "grid" else "     ·     ") + (size or "Carpeta"),
                )
                item.setData(C.Qt.ItemDataRole.UserRole, key)
                item.setToolTip(name + "\n" + kind + " · " + (size or "Carpeta"))
                self.files.addItem(item)
                if key in old:
                    item.setSelected(True)
            self.files.blockSignals(False)
            self.cloud_value.set(self.human_size(total) if self.channel else "—")
            self.cloud_detail.set(
                f"{count} archivos · {len(all_dirs)} carpetas"
                if self.channel
                else "Sin cuota total publicada"
            )
            self.preview_key = None
            self.update_preview()

        def go_home(self):
            self.folder = []
            self.search.clear()
            self.render()

        def up(self):
            if self.folder:
                self.folder.pop()
                self.search.clear()
                self.render()

        def activate(self):
            if self.busy:
                return
            s = self.tree.selection()
            if not s:
                return
            if s[0].startswith("d"):
                self.folder.append(s[0][1:])
                self.search.clear()
                self.render()
            else:
                self.load_preview()

        def context(self, pos):
            if not self.channel or self.busy or not self.files.itemAt(pos):
                return
            self.files.setCurrentItem(self.files.itemAt(pos))
            menu = W.QMenu(self.w)
            menu.addAction("Abrir / vista previa", self.activate)
            menu.addAction("Descargar", self.download)
            menu.addAction("Mover a…", self.move_selected)
            menu.addAction("Enviar a papelera", self.trash_selected)
            menu.exec(self.files.mapToGlobal(pos))

        def update_preview(self):
            s = self.tree.selection()
            key = s[0] if s else None
            if key == self.preview_key and key:
                return
            self.preview_key = key
            self.preview_icon.clear()
            self.preview_button.setEnabled(False)
            self.preview_download.setEnabled(False)
            if not key:
                self.preview_name.setText("Selecciona un elemento")
                self.preview_info.setText("Aquí verás sus detalles.")
                return
            m = self.items.get(int(key[1:])) if key.startswith("f") else None
            name = m["name"] if m else key[1:]
            kind = self.file_kind(name) if m else "Carpeta"
            self.preview_icon.setPixmap(
                self.thumbnail_icon(key, kind).pixmap(240, 180)
                if key in self.thumbs
                else icon(kind).pixmap(96, 96)
            )
            self.preview_name.setText(name)
            self.preview_info.setText(
                f"Tipo: {kind}\nTamaño: {self.human_size(m['size']) if m else '—'}\nRuta: /"
                + "/".join(self.folder + [name])
            )
            self.update_preview_button()

        def update_preview_button(self):
            key = self.preview_key
            m = self.items.get(int(key[1:])) if key and key.startswith("f") else None
            self.preview_download.setEnabled(bool(m and self.channel and not self.busy))
            self.preview_button.setEnabled(
                bool(
                    m
                    and self.channel
                    and not self.busy
                    and self.file_kind(m["name"]) == "Imagen"
                    and m["size"] <= 20 * 1024 * 1024
                )
            )

        async def fetch_preview(self, key, i, m):
            import tempfile, io

            with tempfile.TemporaryDirectory(prefix="skynet-preview-") as tmp:
                msg = await self.client.get_messages(self.channel, ids=i)
                path = await download_verified(self.client, msg, m, tmp, self.transfer)

                def decode():
                    with Image.open(path) as im:
                        if im.width * im.height > 25_000_000:
                            raise ValueError("Imagen demasiado grande para vista previa")
                        im.thumbnail((280, 220))
                        buf = io.BytesIO()
                        im.convert("RGB").save(buf, format="PNG")
                        return buf.getvalue()

                data = await asyncio.to_thread(decode)

            def show():
                if self.preview_key == key:
                    pm = G.QPixmap()
                    pm.loadFromData(data)
                    self.preview_icon.setPixmap(pm)

            self.ui(show)

        def thumbnail_icon(self, key, kind):
            data = self.thumbs.get(key)
            if data:
                pm = G.QPixmap()
                pm.loadFromData(data)
                return G.QIcon(pm)
            return icon(kind)

        def thumbnail_tick(self):
            try:
                if (
                    not self.channel
                    or self.busy
                    or time.monotonic() < self.retry_after
                    or getattr(self, "update_dialog_open", False)
                    or (self.thumb_future and not self.thumb_future.done())
                ):
                    return
                scope = (self.channel.id, tuple(self.folder), self.disk_active())
                if scope != self.thumb_scope:
                    if self.thumb_scope and self.thumb_scope[0] != scope[0]:
                        self.thumbs.clear()
                        self.render()
                    self.thumb_scope = scope
                    self.thumb_failed.clear()
                candidates = []
                for row in range(self.files.count()):
                    item = self.files.item(row)
                    if not self.files.viewport().rect().intersects(self.files.visualItemRect(item)):
                        continue
                    key = item.data(C.Qt.ItemDataRole.UserRole)
                    if not key.startswith("f") or key in self.thumbs or key in self.thumb_failed:
                        continue
                    m = self.items.get(int(key[1:]))
                    if m and self.file_kind(m["name"]) in ("Imagen", "Video") and m["size"] > 0:
                        candidates.append((key, dict(m)))
                    if len(candidates) >= 24:
                        break
                if candidates:
                    key, m = candidates[0]
                    self.thumb_future = asyncio.run_coroutine_threadsafe(
                        self.fetch_thumbnail(key, m, self.channel, self.client), self.loop
                    )
            finally:
                self.r.after(1500, self.thumbnail_tick)

        async def thumbnail_data(self, key, m, channel, client):
            """Miniatura PNG de un archivo (caché en disco, miniatura de Telegram o imagen pequeña).

            Se usa en la vista principal y, desde 0.18.1, en la papelera."""
            import io, tempfile

            from .drive import cache_key

            h = cache_key(m)
            thumb_root = HOME / "CacheMiniaturas"
            thumb_root.mkdir(exist_ok=True)
            cached = thumb_root / f"{channel.id}-{key}-{h}-g.png" if h else None  # 0.18.4: miniatura grande

            def load_cached():
                if cached and cached.is_file() and cached.stat().st_size <= 1024 * 1024:
                    data = cached.read_bytes()
                    with Image.open(io.BytesIO(data)) as im:
                        im.verify()
                    os.utime(cached, None)
                    return data

            try:
                data = await asyncio.to_thread(load_cached)
            except (OSError, ValueError):
                data = None
            if not data:
                raw = None
                local = HOME / "CacheDisco" / (h + ".bin") if h else None
                if (
                    local
                    and local.is_file()
                    and self.file_kind(m["name"]) == "Imagen"
                    and m["size"] <= 4 * 1024 * 1024
                ):

                    def local_image():
                        raw = local.read_bytes()
                        import hashlib

                        return raw if hashlib.sha256(raw).hexdigest() == h else None

                    try:
                        raw = await asyncio.to_thread(local_image)
                    except OSError:
                        pass
                if not raw:
                    msg = await asyncio.wait_for(client.get_messages(channel, ids=int(key[1:])), 20)
                    if not msg:
                        raise ValueError("Archivo no disponible")
                    if getattr(getattr(msg, "document", None), "thumbs", None):
                        raw = await asyncio.wait_for(client.download_media(msg, file=bytes, thumb=-1), 25)
                    # Never download full images for automatic previews while T: is active.
                    if (
                        not raw
                        and not self.disk_active()
                        and self.file_kind(m["name"]) == "Imagen"
                        and m["size"] <= 4 * 1024 * 1024
                    ):
                        with tempfile.TemporaryDirectory(prefix="skynet-thumb-") as tmp:
                            path = await asyncio.wait_for(download_verified(client, msg, m, tmp, None), 35)
                            raw = path.read_bytes()
                if not raw or len(raw) > 5 * 1024 * 1024:
                    raise ValueError("Sin miniatura disponible")

                def decode():
                    with Image.open(io.BytesIO(raw)) as im:
                        if im.width * im.height > 25_000_000:
                            raise ValueError("Imagen demasiado grande")
                        im.thumbnail((320, 240))
                        out = io.BytesIO()
                        im.convert("RGBA").save(out, format="PNG")
                        return out.getvalue()

                data = await asyncio.to_thread(decode)
                if cached:

                    def save_thumb():
                        try:
                            with tempfile.NamedTemporaryFile(dir=thumb_root, delete=False) as f:
                                tmp = Path(f.name)
                                f.write(data)
                            try:
                                os.replace(tmp, cached)
                            finally:
                                tmp.unlink(missing_ok=True)
                            entries = []
                            for p in thumb_root.glob("*.png"):
                                try:
                                    st = p.stat()
                                    entries.append((st.st_mtime, st.st_size, p))
                                except OSError:
                                    pass
                            total = sum(x[1] for x in entries)
                            for _, size, p in sorted(entries):
                                if total <= 64 * 1024**2:
                                    break
                                if p != cached:
                                    try:
                                        p.unlink()
                                        total -= size
                                    except OSError:
                                        pass
                        except OSError:
                            pass

                    await asyncio.to_thread(save_thumb)
            return data

        async def fetch_thumbnail(self, key, m, channel, client):
            try:
                data = await self.thumbnail_data(key, m, channel, client)

                def show():
                    if self.channel is not channel or self.items.get(int(key[1:])) != m:
                        return
                    self.thumbs[key] = data
                    while len(self.thumbs) > 80:
                        self.thumbs.pop(next(iter(self.thumbs)))
                    for row in range(self.files.count()):
                        it = self.files.item(row)
                        if it.data(C.Qt.ItemDataRole.UserRole) == key:
                            it.setIcon(self.thumbnail_icon(key, self.file_kind(m["name"])))
                            break
                    if self.preview_key == key:
                        self.preview_icon.setPixmap(
                            self.thumbnail_icon(key, self.file_kind(m["name"])).pixmap(240, 180)
                        )

                self.ui(show)
            except asyncio.CancelledError:
                raise
            except errors.FloodWaitError as e:
                self.retry_after = max(self.retry_after, time.monotonic() + e.seconds)
                self.ui(lambda: self.thumb_failed.add(key))
            except Exception:
                self.ui(lambda: self.thumb_failed.add(key))

        def show_transfers(self):
            """0.19.2: centro de transferencias: subida en curso, pendientes, cancelar y descartar."""
            from .drive import active_uploads, pending_list

            d = W.QDialog(self.w)
            d.setWindowTitle("Centro de transferencias")
            d.resize(720, 460)
            l = W.QVBoxLayout(d)
            now_label = W.QLabel("")
            now_label.setWordWrap(True)
            l.addWidget(now_label)
            l.addWidget(W.QLabel("Pendientes (copias locales que esperan subir a Telegram):"))
            lst = W.QListWidget()
            lst.setSelectionMode(W.QAbstractItemView.SelectionMode.SingleSelection)
            l.addWidget(lst, 1)
            hint = W.QLabel(
                "Descartar borra la copia local y lo que alcanzó a subirse. Hazlo solo si tienes el "
                "original en tu PC. Los archivos grandes que se cortan continúan desde el último trozo."
            )
            hint.setWordWrap(True)
            l.addWidget(hint)
            row = W.QHBoxLayout()
            l.addLayout(row)
            data = {"rows": []}

            def describe(p):
                state = p["state"]
                if state == "esperando reintento" and p.get("next"):
                    state += " (" + time.strftime("%H:%M", time.localtime(p["next"])) + ")"
                return f"{p['path']}    ·    {self.human_size(p['size'])}    ·    {state}"

            def refresh():
                uploads = active_uploads()
                if uploads:
                    names = ", ".join(u["name"] for u in uploads)
                    extra = " (cancelando…)" if all(u["cancel"] for u in uploads) else ""
                    now_label.setText(
                        f"Subiendo: {names}{extra}\n{self.transfer_value.label.text()}  ·  "
                        f"{self.transfer_detail.label.text()}  ·  {self.rate_label.label.text()}"
                    )
                else:
                    now_label.setText("No hay ninguna subida en curso.")
                cancel_btn.setEnabled(bool(uploads) and not all(u["cancel"] for u in uploads))
                rows = pending_list(HOME / "Pendientes", getattr(self, "inflight_uploads", ()) or ())
                if [r["directory"] for r in rows] != [r["directory"] for r in data["rows"]] or [
                    r["state"] for r in rows
                ] != [r["state"] for r in data["rows"]]:
                    selected = current()
                    data["rows"] = rows
                    lst.clear()
                    for r in rows:
                        item = W.QListWidgetItem(describe(r))
                        item.setData(C.Qt.ItemDataRole.UserRole, r["directory"])
                        lst.addItem(item)
                        if selected and r["directory"] == selected["directory"]:
                            item.setSelected(True)
                    if not rows:
                        lst.addItem(W.QListWidgetItem("No hay pendientes."))
                discard_btn.setEnabled(current() is not None)
                retry_btn.setEnabled(bool(rows) and bool(self.channel))

            def current():
                items = lst.selectedItems()
                if not items:
                    return None
                item = items[0]
                directory = item.data(C.Qt.ItemDataRole.UserRole) if hasattr(item, "data") else None
                return next((r for r in data["rows"] if r["directory"] == directory), None)

            def cancel_current():
                if messagebox.askyesno(
                    "Cancelar subida",
                    "¿Cancelar la subida en curso? Se borra lo que alcanzó a subirse y, si venía del disco T:, "
                    "también su copia en Pendientes.",
                    default="no",
                ):
                    self.cancel_uploads()
                    refresh()

            def discard():
                r = current()
                if r is None:
                    return
                if messagebox.askyesno(
                    "Descartar pendiente",
                    f"¿Descartar «{r['path']}» ({self.human_size(r['size'])})?\n\nSe borra la copia local y "
                    "lo que alcanzó a subirse. Si no tienes el original en tu PC, el archivo se pierde.",
                    default="no",
                ):
                    self.discard_pending(r["directory"])
                    self.r.after(700, refresh)

            def retry():
                n = self.retry_pending_now()
                self.status.set(f"Reintentando {n} pendiente(s)…" if n else "Sin pendientes para reintentar")
                self.r.after(700, refresh)

            def open_folder():
                folder = HOME / "Pendientes"
                folder.mkdir(parents=True, exist_ok=True)
                G.QDesktopServices.openUrl(C.QUrl.fromLocalFile(str(folder)))

            buttons = []
            for text, fn in [
                ("Cancelar subida actual", cancel_current),
                ("Descartar seleccionado", discard),
                ("Reintentar ahora", retry),
                ("Abrir carpeta", open_folder),
                ("Cerrar", d.accept),
            ]:
                b = W.QPushButton(text)
                b.clicked.connect(lambda checked=False, fn=fn: fn())
                row.addWidget(b)
                buttons.append(b)
            cancel_btn, discard_btn, retry_btn = buttons[0], buttons[1], buttons[2]
            lst.itemSelectionChanged.connect(lambda: discard_btn.setEnabled(current() is not None))
            timer = C.QTimer(d)
            timer.timeout.connect(refresh)
            timer.start(1500)
            refresh()
            d.exec()
            timer.stop()

        def update_dashboard(self):
            super().update_dashboard()
            self.footer_disk.setText("Subiendo archivos" if getattr(self, "uploading", False) else "")
            self.footer_conn.setText("Telegram: conectado" if self.channel else "Telegram: desconectado")
            recent = time.monotonic() - self._last_transfer <= 3
            if not recent:
                self.transfer_value.set("Sin actividad")
                self.transfer_detail.set("Sin tráfico reciente")
                self.footer_rate.setText("Actividad: —")
                self.update_activity(0)
            else:
                self.footer_rate.setText(
                    self.rate_label.label.text().replace("Transferencia actual", "Actividad")
                )

        def update_activity(self, speed):
            self.wave.samples = (self.wave.samples + [max(0, speed)])[-24:]
            self.wave.update()

        def state(self):
            connected = bool(self.channel)
            self.connection.set(
                "●  Conectado a Telegram"
                if connected
                else "●  Conectando…"
                if self.busy
                else "●  Desconectado"
            )
            self.header_connection.set(self.connection.label.text())
            self.connect_btn.setVisible(not connected)
            self.connect_btn.setEnabled(not self.busy)
            for b in self.buttons:
                b.setEnabled(connected and not self.busy)
            self.update_preview_button()

        def notify(self, title, text):
            """0.21.3: aviso junto al reloj (por ejemplo, cuando terminan de subir los pendientes)."""
            if self.tray:
                try:
                    self.tray.showMessage(title, text, app_icon(), 10000)
                except Exception:
                    logging.debug("Aviso de bandeja", exc_info=True)

        def setup_tray(self):
            if not W.QSystemTrayIcon.isSystemTrayAvailable():
                return
            tray = W.QSystemTrayIcon(app_icon(), self.w)
            menu = W.QMenu(self.w)
            menu.addAction("Abrir", self.restore_window)
            menu.addAction("Salir", lambda: self.close(force=True))
            tray.setContextMenu(menu)
            tray.activated.connect(
                lambda reason: (
                    self.restore_window()
                    if reason == W.QSystemTrayIcon.ActivationReason.DoubleClick
                    else None
                )
            )
            tray.show()
            self.tray = tray

        def close(self, force=False):
            if self.tray and not force:
                self.w.hide()
                return
            if self.disk_active():
                if not messagebox.askyesno(
                    "SKYNET", "¿Desmontar T: y salir? Cierra antes los documentos abiertos."
                ):
                    return
                self.mount_attempted = True
                self.mount_thread.stop()
                self.r.after(200, self.wait_close)
                return
            if self.busy:
                messagebox.showinfo("SKYNET", "Espera a que termine la operación actual.")
                return
            from .drive import active_uploads

            if (active_uploads() or getattr(self, "uploading", False)) and not messagebox.askyesno(
                "SKYNET",
                "Hay una subida en curso. Lo que ya subió se conserva. Los pendientes se retoman solos al "
                "volver a abrir SKYNET; una carpeta que estabas subiendo continúa si la vuelves a subir "
                "(lo que ya está en Telegram se salta). ¿Salir?",
                default="no",
            ):
                return
            if self.thumb_future:
                self.thumb_future.cancel()
            if self.client:
                try:
                    asyncio.run_coroutine_threadsafe(self.client.disconnect(), self.loop).result(timeout=5)
                except Exception:
                    pass
            if self.tray:
                self.tray.hide()
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.r.destroy()

        def settings(self):
            dialog = W.QDialog(self.w)
            dialog.setWindowTitle("Configuración")
            l = W.QVBoxLayout(dialog)
            a = W.QCheckBox("Conectar Telegram automáticamente")
            a.setChecked(self.auto_enabled)
            l.addWidget(a)
            l.addWidget(W.QLabel("Papelera: eliminar definitivamente los archivos con más de"))
            days = W.QComboBox()
            for text, value in (("Nunca (recomendado)", 0), ("30 días", 30), ("90 días", 90)):
                days.addItem(text, value)
            days.setCurrentIndex(max(0, days.findData(getattr(self, "trash_days", 0))))
            l.addWidget(days)

            def log():
                p = HOME / "disco.log"
                if p.exists():
                    G.QDesktopServices.openUrl(C.QUrl.fromLocalFile(str(p)))
                else:
                    messagebox.showinfo("SKYNET", "Todavía no hay registro del disco.")

            for text, fn in [
                ("Ver registro del disco", log),
                ("Limpiar anteriores", self.clean_legacy),
                ("Restaurar versión anterior", self.restore_update),
            ]:
                b = W.QPushButton(text)
                b.clicked.connect(lambda checked=False, f=fn: (dialog.accept(), f()))
                l.addWidget(b)
            b = W.QPushButton("Guardar")
            b.clicked.connect(dialog.accept)
            l.addWidget(b)
            dialog.exec()
            if dialog.result() == W.QDialog.DialogCode.Accepted:
                tmp = HOME / "settings.tmp"
                tmp.write_text(
                    json.dumps(
                        {
                            "auto_connect": a.isChecked(),
                            "auto_mount": False,
                            "trash_days": days.currentData(),
                        }
                    ),
                    encoding="utf-8",
                )
                os.replace(tmp, HOME / "settings.json")
                self.auto_enabled = a.isChecked()
                self.trash_days = days.currentData()

        def updates(self):
            if getattr(self, "update_dialog_open", False):
                return
            self.update_dialog_open = True
            try:
                self.apply_update(self.r, False)
            except Exception as e:
                logging.exception("Actualización")
                self.fail(str(e))
            finally:
                if not getattr(self, "update_waiting", False):
                    self.update_dialog_open = False

        def apply_update(self, win, restore):
            self.update_waiting = False
            super().apply_update(win, restore)

        def finish_update(self, path, restore, attempt):
            super().finish_update(path, restore, attempt)
            if not self.disk_active() or attempt >= 100:
                self.update_waiting = False
                self.update_dialog_open = False

        def show_qr(self, url, cancel):
            import io

            if self.qr_window is None:
                d = W.QDialog(self.w)
                d.setWindowTitle("Vincular Telegram")
                l = W.QVBoxLayout(d)
                l.addWidget(W.QLabel("Telegram → Ajustes → Dispositivos → Vincular dispositivo"))
                self.qr_label = W.QLabel()
                l.addWidget(self.qr_label, 0, C.Qt.AlignmentFlag.AlignCenter)
                b = W.QPushButton("Cancelar")
                b.clicked.connect(cancel)
                l.addWidget(b)
                d.rejected.connect(cancel)
                self.qr_window = d
                d.show()
            buf = io.BytesIO()
            qrcode.make(url).save(buf, format="PNG")
            pm = G.QPixmap()
            pm.loadFromData(buf.getvalue())
            self.qr_label.setPixmap(pm)

        def hide_qr(self):
            if self.qr_window is not None:
                d = self.qr_window
                self.qr_window = None
                d.blockSignals(True)
                d.close()
                d.deleteLater()

        def move_selected(self):
            """0.18.0: mover el elemento seleccionado a otra carpeta."""
            if self.busy or not self.channel:
                return
            if self.disk_active():
                self.fail("Con T: montado, mueve archivos arrastrándolos en el Explorador dentro de T:.")
                return
            selection = self.tree.selection()
            if not selection:
                return
            key = selection[0]
            name = key[1:] if key.startswith("d") else self.items[int(key[1:])]["name"]
            old = self.folder + [name]
            low = [x.casefold() for x in old]
            folders = {()}
            for m in self.items.values():
                full = m["folder"] + ([m["name"]] if m["kind"] == "folder" else [])
                for j in range(1, len(full) + 1):
                    folders.add(tuple(full[:j]))
            options = sorted(
                "/" + "/".join(f)
                for f in folders
                if [x.casefold() for x in f[: len(low)]] != low and list(f) != self.folder
            )
            if not options:
                messagebox.showinfo("Mover", "No hay otras carpetas. Crea una primero.")
                return
            choice, ok = W.QInputDialog.getItem(self.w, "Mover", f"Mover «{name}» a:", options, 0, False)
            if ok and choice:
                self.run(self.move_item(old, [p for p in choice.strip("/").split("/") if p]))

        def trash_window(self, trash):
            """0.18.4: papelera con buscador, filtros, grupos por fecha, miniaturas grandes y panel de detalle."""
            import datetime, math

            TILE = C.QSize(168, 126)
            CELL = C.QSize(196, 196)
            d = W.QDialog(self.w)
            d.setWindowTitle("Papelera")
            d.resize(1180, 760)
            d.setMinimumSize(900, 560)
            root = W.QVBoxLayout(d)
            root.setContentsMargins(0, 0, 0, 0)
            root.setSpacing(0)

            # ------------------------------------------------ barra superior
            top = W.QFrame()
            top.setStyleSheet("QFrame{border-bottom:1px solid #16323f;}")
            tl = W.QHBoxLayout(top)
            tl.setContentsMargins(18, 14, 18, 14)
            tl.setSpacing(10)
            search = W.QLineEdit()
            search.setPlaceholderText("Buscar en la papelera")
            search.setFixedWidth(260)
            tl.addWidget(search)
            chip_style = (
                "QPushButton{border-radius:16px;padding:6px 14px;background:#102c40;border:1px solid #2c566c;}"
                "QPushButton:checked{background:#125665;border-color:#23e5dc;}"
            )
            filters = W.QButtonGroup(d)
            filters.setExclusive(True)
            chips = {}
            for name in ("Todos", "Versiones anteriores", "Archivos", "Carpetas"):
                b = W.QPushButton(name)
                b.setCheckable(True)
                b.setStyleSheet(chip_style)
                filters.addButton(b)
                tl.addWidget(b)
                chips[name] = b
            chips["Todos"].setChecked(True)
            tl.addStretch(1)
            tl.addWidget(W.QLabel("Ordenar"))
            order = W.QComboBox()
            order.addItems(["Más recientes", "Nombre", "Tamaño"])
            tl.addWidget(order)
            root.addWidget(top)

            # ----------------------------------------- centro: grupos + detalle
            middle = W.QHBoxLayout()
            middle.setContentsMargins(0, 0, 0, 0)
            middle.setSpacing(0)
            scroll = W.QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(W.QFrame.Shape.NoFrame)
            holder = W.QWidget()
            groups = W.QVBoxLayout(holder)
            groups.setContentsMargins(18, 16, 18, 16)
            groups.setSpacing(10)
            scroll.setWidget(holder)
            middle.addWidget(scroll, 1)

            panel = W.QFrame()
            panel.setFixedWidth(300)
            panel.setStyleSheet("QFrame{background:#081a26;border-left:1px solid #16323f;}")
            pl = W.QVBoxLayout(panel)
            pl.setContentsMargins(16, 16, 16, 16)
            pl.setSpacing(12)
            big = W.QLabel()
            big.setFixedSize(268, 190)
            big.setAlignment(C.Qt.AlignmentFlag.AlignCenter)
            big.setStyleSheet("background:#0b2231;border-radius:10px;border:0;")
            pl.addWidget(big)
            title = W.QLabel("Selecciona un elemento")
            title.setWordWrap(True)
            title.setStyleSheet("font-size:16px;font-weight:600;border:0;")
            pl.addWidget(title)
            facts = W.QLabel("")
            facts.setWordWrap(True)
            facts.setTextFormat(C.Qt.TextFormat.RichText)
            facts.setStyleSheet("border:0;")
            pl.addWidget(facts)
            pl.addStretch(1)
            restore_btn = W.QPushButton("Restaurar")
            restore_btn.setStyleSheet(
                "QPushButton{background:#1ce3c8;color:#04202a;font-weight:600;border:1px solid #23e5dc;"
                "border-radius:8px;padding:11px;}QPushButton:disabled{background:#0d2130;color:#607c8c;"
                "border-color:#1f3d4d;}"
            )
            copy_btn = W.QPushButton("Guardar una copia…")
            purge_btn = W.QPushButton("Eliminar definitivamente")
            purge_btn.setStyleSheet(
                "QPushButton{background:transparent;color:#ff9b93;border:1px solid #a8453f;border-radius:8px;"
                "padding:10px;}QPushButton:hover{background:#3a1414;}QPushButton:disabled{color:#607c8c;"
                "border-color:#1f3d4d;}"
            )
            for b in (restore_btn, copy_btn, purge_btn):
                pl.addWidget(b)
            middle.addWidget(panel)
            root.addLayout(middle, 1)

            # ------------------------------------------------ barra inferior
            bottom = W.QFrame()
            bottom.setStyleSheet("QFrame{background:#0a1a26;border-top:1px solid #16323f;}")
            bl = W.QHBoxLayout(bottom)
            bl.setContentsMargins(18, 10, 18, 10)
            summary = W.QLabel("")
            summary.setStyleSheet("color:#8fb3c4;border:0;")
            bl.addWidget(summary)
            bl.addStretch(1)
            empty_btn = W.QPushButton("Vaciar papelera")
            empty_btn.setStyleSheet(
                "QPushButton{background:#3a1414;color:#ffb4ad;border:1px solid #a8453f;border-radius:8px;"
                "padding:8px 16px;}QPushButton:hover{background:#4d1a1a;}"
            )
            bl.addWidget(empty_btn)
            root.addWidget(bottom)

            # ------------------------------------------------------- datos
            def kind_of(m):
                return "Carpeta" if m["kind"] == "folder" else self.file_kind(m["name"])

            def when(m, fmt="%Y-%m-%d %H:%M"):
                t = m.get("trashed_at")
                return datetime.datetime.fromtimestamp(t).strftime(fmt) if t else ""

            def group_of(m):
                t = m.get("trashed_at")
                if not t:
                    return "SIN FECHA"
                day = datetime.datetime.fromtimestamp(t).date()
                today = datetime.date.today()
                if day == today:
                    return "HOY"
                if day == today - datetime.timedelta(days=1):
                    return "AYER"
                if day > today - datetime.timedelta(days=7):
                    return "ESTA SEMANA"
                return "ANTERIORES"

            def tile(key, m, size):
                """Cuadro de miniatura: la imagen llena el cuadro (recorte centrado); si no hay, su ícono."""
                canvas = G.QPixmap(size)
                canvas.fill(G.QColor("#12364a"))
                painter = G.QPainter(canvas)
                painter.setRenderHint(G.QPainter.RenderHint.SmoothPixmapTransform)
                data = self.thumbs.get(key) if m["kind"] == "file" else None
                pm = G.QPixmap()
                if data and pm.loadFromData(data):
                    scaled = pm.scaled(
                        size,
                        C.Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        C.Qt.TransformationMode.SmoothTransformation,
                    )
                    painter.drawPixmap(
                        (size.width() - scaled.width()) // 2, (size.height() - scaled.height()) // 2, scaled
                    )
                else:
                    side = min(size.width(), size.height()) // 2
                    painter.drawPixmap(
                        (size.width() - side) // 2,
                        (size.height() - side) // 2,
                        icon(kind_of(m)).pixmap(side, side),
                    )
                if m.get("reason") == "version":
                    painter.setPen(C.Qt.PenStyle.NoPen)
                    painter.setBrush(G.QColor("#3a2a0c"))
                    painter.drawRoundedRect(C.QRectF(6, 6, 116, 22), 11, 11)
                    painter.setPen(G.QColor("#ffcf7a"))
                    font = painter.font()
                    font.setPointSize(8)
                    font.setBold(True)
                    painter.setFont(font)
                    painter.drawText(
                        C.QRectF(6, 6, 116, 22), C.Qt.AlignmentFlag.AlignCenter, "Versión anterior"
                    )
                painter.end()
                return canvas

            class FlowList(W.QListWidget):
                """Lista en cuadrícula que crece en alto (sin barra propia) dentro del área con scroll."""

                def resizeEvent(self, event):
                    super().resizeEvent(event)
                    self.fit()

                def fit(self):
                    per_row = max(1, self.viewport().width() // CELL.width())
                    rows = max(1, math.ceil(self.count() / per_row))
                    self.setFixedHeight(rows * CELL.height() + 6)

            state = {"selected": None, "lists": [], "items": {}}

            def choose(i):
                state["selected"] = i
                m = trash.get(i)
                restore_btn.setEnabled(m is not None)
                copy_btn.setEnabled(bool(m) and m["kind"] == "file" and i > 0)
                purge_btn.setEnabled(bool(m) and m["kind"] == "file" and i > 0)
                if m is None:
                    big.setPixmap(G.QPixmap())
                    title.setText("Selecciona un elemento")
                    facts.setText("")
                    return
                big.setPixmap(tile(f"f{i}", m, C.QSize(268, 190)))
                title.setText(m["name"])
                days = getattr(self, "trash_days", 0)
                expiry = "Desactivada"
                if days and m.get("trashed_at"):
                    expiry = datetime.datetime.fromtimestamp(m["trashed_at"] + days * 86400).strftime(
                        "Se borra el %Y-%m-%d"
                    )
                rows = [
                    ("Ruta original", "/" + "/".join(m["folder"]) if m["folder"] else "/ (raíz)"),
                    (
                        "Tamaño",
                        (self.human_size(m["size"]) + " · " if m["kind"] == "file" else "") + kind_of(m),
                    ),
                    ("Borrado", when(m) or "—"),
                    ("Caducidad", expiry if m["kind"] == "file" else "No aplica"),
                ]
                if m.get("reason") == "version":
                    rows.insert(0, ("Motivo", "Versión anterior (reemplazada al guardar)"))
                import html

                facts.setText(
                    "<table cellspacing='0' cellpadding='3'>"
                    + "".join(
                        f"<tr><td style='color:#8fb3c4;padding-right:10px'>{html.escape(a)}</td>"
                        f"<td>{html.escape(b)}</td></tr>"
                        for a, b in rows
                    )
                    + "</table>"
                )

            def selected_in(lst):
                items = lst.selectedItems()
                if not items:
                    return
                for other in state["lists"]:
                    if other is not lst:
                        other.clearSelection()
                choose(items[0].data(C.Qt.ItemDataRole.UserRole))

            def act(kind):
                i = state["selected"]
                if i is None or self.busy or self.disk_active():
                    return
                m = trash[i]
                if kind == "restore":
                    if messagebox.askyesno("Papelera", f"¿Restaurar «{m['name']}» en su ruta original?"):
                        d.accept()
                        self.run(self.restore_item(i))
                elif kind == "purge":
                    if messagebox.askyesno(
                        "Papelera",
                        f"¿Eliminar «{m['name']}» de Telegram definitivamente? No podrás recuperarlo.",
                        default="no",
                    ):
                        d.accept()
                        self.run(self.purge_item(i))
                elif kind == "copy":
                    dest = filedialog.askdirectory()
                    if dest:
                        self.run(self.receive_meta(i, m, dest))

            def empty_all():
                files = sum(1 for i, m in trash.items() if i > 0 and m["kind"] == "file")
                if not files or self.busy or self.disk_active():
                    return
                if messagebox.askyesno(
                    "Vaciar papelera",
                    f"¿Eliminar de Telegram definitivamente {files} archivo(s)? No se podrán recuperar.",
                    default="no",
                ):
                    d.accept()
                    self.run(self.empty_trash())

            def rebuild():
                while groups.count():
                    child = groups.takeAt(0)
                    if child.widget():
                        child.widget().deleteLater()
                state["lists"].clear()
                state["items"].clear()
                query = search.text().strip().casefold()
                which = next(n for n, b in chips.items() if b.isChecked())
                rows = []
                for i, m in trash.items():
                    if query and query not in m["name"].casefold():
                        continue
                    if which == "Versiones anteriores" and m.get("reason") != "version":
                        continue
                    if which == "Archivos" and m["kind"] != "file":
                        continue
                    if which == "Carpetas" and m["kind"] != "folder":
                        continue
                    rows.append((i, m))
                mode = order.currentIndex()
                if mode == 1:
                    rows.sort(key=lambda r: r[1]["name"].casefold())
                elif mode == 2:
                    rows.sort(key=lambda r: -r[1].get("size", 0))
                else:
                    rows.sort(key=lambda r: -r[1].get("trashed_at", 0))
                sections = {}
                for i, m in rows:
                    sections.setdefault(group_of(m) if mode == 0 else "", []).append((i, m))
                if not rows:
                    empty = W.QLabel("La papelera está vacía." if not trash else "Ningún elemento coincide.")
                    empty.setAlignment(C.Qt.AlignmentFlag.AlignCenter)
                    empty.setStyleSheet("color:#8fb3c4;font-size:15px;padding:80px;")
                    groups.addWidget(empty)
                for name, members in sections.items():
                    if name:
                        header = W.QLabel(name)
                        header.setStyleSheet(
                            "color:#66d8e5;font-weight:600;letter-spacing:1px;font-size:12px;"
                        )
                        groups.addWidget(header)
                    lst = FlowList()
                    lst.setViewMode(W.QListView.ViewMode.IconMode)
                    lst.setIconSize(TILE)
                    lst.setGridSize(CELL)
                    lst.setResizeMode(W.QListView.ResizeMode.Adjust)
                    lst.setMovement(W.QListView.Movement.Static)
                    lst.setWordWrap(True)
                    lst.setHorizontalScrollBarPolicy(C.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                    lst.setVerticalScrollBarPolicy(C.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                    lst.setStyleSheet(
                        "QListWidget{background:transparent;border:0;}"
                        "QListWidget::item{background:#0b2231;border:1px solid #2b5c72;border-radius:10px;"
                        "padding:6px;margin:4px;color:#eaf6ff;}"
                        "QListWidget::item:selected{background:#0f3443;border:2px solid #23e5dc;}"
                    )
                    for i, m in members:
                        key = f"f{i}"
                        detail = when(m, "%H:%M") if name == "HOY" else when(m, "%d %b")
                        size = self.human_size(m["size"]) if m["kind"] == "file" else "Carpeta"
                        item = W.QListWidgetItem(
                            G.QIcon(tile(key, m, TILE)),
                            m["name"] + "\n" + " · ".join(x for x in (detail, size) if x),
                        )
                        item.setData(C.Qt.ItemDataRole.UserRole, i)
                        item.setToolTip("/" + "/".join(path_of(m)))
                        lst.addItem(item)
                        state["items"][key] = item
                    lst.itemSelectionChanged.connect(lambda lst=lst: selected_in(lst))
                    lst.itemDoubleClicked.connect(lambda _item: act("restore"))
                    groups.addWidget(lst)
                    state["lists"].append(lst)
                    lst.fit()
                groups.addStretch(1)
                total = sum(m.get("size", 0) for _, m in rows if m["kind"] == "file")
                summary.setText(
                    f"{len(rows)} elemento(s) · {self.human_size(total)} · Doble clic para restaurar"
                    if rows
                    else "0 elementos"
                )
                if state["selected"] not in dict(rows):
                    choose(None)

            def counts():
                n = {
                    "Todos": len(trash),
                    "Versiones anteriores": sum(1 for m in trash.values() if m.get("reason") == "version"),
                    "Archivos": sum(1 for m in trash.values() if m["kind"] == "file"),
                    "Carpetas": sum(1 for m in trash.values() if m["kind"] == "folder"),
                }
                for name, b in chips.items():
                    b.setText(f"{name} · {n[name]}")

            counts()
            search.textChanged.connect(lambda _t: rebuild())
            order.currentIndexChanged.connect(lambda _i: rebuild())
            filters.buttonClicked.connect(lambda _b: rebuild())
            restore_btn.clicked.connect(lambda checked=False: act("restore"))
            purge_btn.clicked.connect(lambda checked=False: act("purge"))
            copy_btn.clicked.connect(lambda checked=False: act("copy"))
            empty_btn.clicked.connect(lambda checked=False: empty_all())
            empty_btn.setEnabled(any(i > 0 and m["kind"] == "file" for i, m in trash.items()))
            rebuild()

            # Miniaturas en segundo plano (misma caché que la vista principal).
            wanted = [
                (f"f{i}", dict(m))
                for i, m in trash.items()
                if i > 0
                and m["kind"] == "file"
                and self.file_kind(m["name"]) in ("Imagen", "Video")
                and m["size"] > 0
                and f"f{i}" not in self.thumbs
            ]
            channel, client = self.channel, self.client

            async def load_thumbs():
                for key, m in wanted:
                    try:
                        data = await self.thumbnail_data(key, m, channel, client)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        continue

                    def show(key=key, data=data):
                        if not d.isVisible():
                            return
                        self.thumbs[key] = data
                        i = int(key[1:])
                        item = state["items"].get(key)
                        if item is not None:
                            item.setIcon(G.QIcon(tile(key, trash[i], TILE)))
                        if state["selected"] == i:
                            choose(i)

                    self.ui(show)

            loader = asyncio.run_coroutine_threadsafe(load_thumbs(), self.loop) if wanted else None
            if loader is not None:
                d.finished.connect(lambda _result: loader.cancel())
            d.exec()

    # Native Qt dialogs used by the shared controller methods.
    from types import SimpleNamespace

    global messagebox, simpledialog, filedialog

    def askyesno(title, text, **kw):
        # 0.21.2: botones en español (Sí / No); "No" sigue siendo el predeterminado salvo default="yes"
        box = W.QMessageBox(window)
        box.setIcon(W.QMessageBox.Icon.Question)
        box.setWindowTitle(title)
        box.setText(text)
        yes = box.addButton("Sí", W.QMessageBox.ButtonRole.YesRole)
        no = box.addButton("No", W.QMessageBox.ButtonRole.NoRole)
        box.setDefaultButton(yes if kw.get("default") == "yes" else no)
        box.setEscapeButton(no)
        box.exec()
        return box.clickedButton() is yes

    def askstring(title, text, **kw):
        v, ok = W.QInputDialog.getText(
            window,
            title,
            text,
            W.QLineEdit.EchoMode.Password if kw.get("show") else W.QLineEdit.EchoMode.Normal,
        )
        return v if ok else None

    messagebox = SimpleNamespace(
        askyesno=askyesno,
        showerror=lambda t, s, **k: W.QMessageBox.critical(window, t, s),
        showinfo=lambda t, s, **k: W.QMessageBox.information(window, t, s),
        showwarning=lambda t, s, **k: W.QMessageBox.warning(window, t, s),
    )
    simpledialog = SimpleNamespace(askstring=askstring)
    filedialog = SimpleNamespace(
        askopenfilename=lambda **k: W.QFileDialog.getOpenFileName(
            window, k.get("title", "Seleccionar archivo"), "", "ZIP (*.zip)"
        )[0],
        askopenfilenames=lambda **k: W.QFileDialog.getOpenFileNames(window, "Subir archivos")[0],
        askdirectory=lambda **k: W.QFileDialog.getExistingDirectory(window, "Guardar en"),
    )
    _controller.install_dialogs(messagebox, simpledialog, filedialog)
    qapp = W.QApplication(sys.argv)
    qapp.setStyle("Fusion")
    qapp.setWindowIcon(app_icon())
    qapp.setFont(G.QFont("Segoe UI", 10))
    qapp.setStyleSheet("""
    QWidget {background:#06121d;color:#eaf6ff;} QMainWindow {background:#06121d;}
    QFrame#sidebar {background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #071824,stop:.65 #07131e,stop:1 #0b3543);border-right:1px solid #245063;}
    QLabel {background:transparent;} QLabel#brand {font-size:29px;font-weight:800;color:#78faff;} QLabel#brandSub {font-size:19px;color:#66d8e5;} QLabel#badge {border:1px solid #27566a;border-radius:12px;padding:12px;color:#55ead4;background:#0b2432;font-weight:600;} QFrame#connectionBox {border:1px solid #216276;border-radius:10px;background:#09232e;} QLabel#hero {font-size:29px;font-weight:700;} QLabel#muted {color:#a6c0d0;} QLabel#section {color:#88bdcc;font-size:11px;font-weight:600;} QLabel#connected {color:#35e8d3;font-weight:600;} QLabel#cardtitle {font-size:13px;font-weight:600;} QLabel#metric {font-size:25px;font-weight:700;color:#63f6eb;}
    QFrame#card,QFrame#shell,QFrame#preview {background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #102d40,stop:1 #091b2a);border:1px solid #2b5c72;border-radius:12px;} QFrame#shell {background:#091a28;} QFrame#preview {background:#0b2231;}
    QPushButton {background:#102c40;border:1px solid #2c566c;border-radius:7px;padding:9px 12px;color:#eaf6ff;} QPushButton:checked {background:#125665;border-color:#23e5dc;} QPushButton:hover {background:#18495d;border-color:#2ddbdc;} QPushButton:disabled {color:#607c8c;background:#0d2130;border-color:#20394a;} QPushButton[nav=true] {text-align:left;border-color:transparent;background:transparent;font-size:14px;padding:12px;} QPushButton[nav=true]:hover {background:#12374a;} QPushButton[primary=true] {background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #0b8290,stop:1 #104052);border:1px solid #26e2da;font-weight:600;} QPushButton[primary=true]:disabled {color:#77969b;border-color:#24505a;background:#10333c;}
    QComboBox {background:#102c40;border:1px solid #2c566c;border-radius:7px;padding:8px;} QLineEdit {background:#061722;border:1px solid #376175;border-radius:7px;padding:9px;} QListWidget {background:#081925;border:0;outline:0;padding:5px;} QListWidget::item {background:#0b2030;border:1px solid #26465a;border-radius:9px;margin:4px;padding:6px;} QListWidget::item:selected {background:#104756;border:1px solid #24e8da;color:white;} QListWidget::item:hover {border-color:#38aab8;}
    QProgressBar {background:#19374a;border:0;border-radius:5px;text-align:center;min-height:12px;} QProgressBar::chunk {background:#1ce3c8;border-radius:5px;} QScrollBar:vertical {background:#0a1c29;width:9px;} QScrollBar::handle:vertical {background:#386277;border-radius:4px;min-height:20px;} QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;} QMenu {background:#102a3c;border:1px solid #28566b;} QMenu::item:selected {background:#17616b;} QDialog {background:#0b1f2e;}
    """)
    window = Window()
    window.setAcceptDrops(True)  # 0.22.0: soltar archivos y carpetas para subirlos
    controller = QtApp(window)  # noqa: F841 (mantiene viva la app)
    window.showMaximized()
    qapp.setQuitOnLastWindowClosed(False)
    return qapp.exec()
