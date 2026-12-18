"""Lógica de SKYNET Cloud Drive sin interfaz gráfica (0.17.0).

La interfaz Qt (skynet.ui_qt) hereda de Controller y define los diálogos.
"""

import logging, re, asyncio, threading, queue, json, os, sys, time
from pathlib import Path
from telethon import TelegramClient, errors
from telethon.tl.functions.channels import CreateChannelRequest
from .core import *
from .storage import *

HOME = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "SkynetCloudDrive"
HOME.mkdir(parents=True, exist_ok=True)

# Diálogos: la interfaz los instala con install_dialogs() antes de crear el Controller.
messagebox = simpledialog = filedialog = None


def install_dialogs(message, simple, files):
    global messagebox, simpledialog, filedialog
    messagebox, simpledialog, filedialog = message, simple, files


def open_index(path=None):
    """0.16.0: índice local. Si está dañado se recrea; sin índice la app funciona como antes."""
    path = Path(path or HOME / "indice.sqlite")
    for attempt in (1, 2):
        try:
            return IndexCache(path)
        except Exception:
            logging.exception("Índice local no disponible (intento %s)", attempt)
            for suffix in ("", "-wal", "-shm"):
                try:
                    Path(str(path) + suffix).unlink(missing_ok=True)
                except OSError:
                    pass
    return None


class Controller:
    """Estado y operaciones compartidas: conexión, índice, subidas, papelera, disco T: y actualizaciones."""

    def file_kind(self, name):
        ext = Path(name).suffix.lower()
        for kind, extensions in [
            ("Imagen", (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")),
            ("Video", (".mp4", ".mkv", ".mov", ".avi")),
            ("PDF", (".pdf",)),
            ("Word", (".doc", ".docx")),
            ("Excel", (".xls", ".xlsx")),
            ("ZIP", (".zip", ".rar", ".7z")),
        ]:
            if ext in extensions:
                return kind
        return "Archivo"

    def load_preview(self):
        s = self.tree.selection()
        if self.busy or not self.channel or not s or not s[0].startswith("f"):
            return
        key = s[0]
        i = int(key[1:])
        m = dict(self.items[i])
        if self.file_kind(m["name"]) != "Imagen" or m["size"] > 20 * 1024 * 1024:
            return
        self.run(self.fetch_preview(key, i, m))

    def restore_update(self):
        if getattr(self, "update_dialog_open", False):
            return
        self.update_dialog_open = True
        try:
            self.apply_update(self.r, True)
        finally:
            self.update_dialog_open = False

    def disk_active(self):
        return bool(getattr(self, "mount_thread", None) and self.mount_thread.is_alive())

    def toggle_mount(self):
        if self.disk_active():
            if messagebox.askyesno(
                "SKYNET",
                "Cierra los documentos abiertos en T:. ¿Desmontar el disco? Las descargas del disco se cancelarán.",
                parent=self.r,
            ):
                self.mount_attempted = True
                self.mount_thread.stop()
                self.status.set("Desmontando T:…")
                self.r.after(500, self.state)
        else:
            self.mount_drive()

    def mount_drive(self, automatic=False):
        if getattr(self, "mount_thread", None) and self.mount_thread.is_alive():
            messagebox.showinfo("SKYNET", "El montaje ya está activo o iniciándose.")
            return
        if os.name != "nt" or os.path.exists("T:\\"):
            messagebox.showerror("SKYNET", "Se requiere Windows y una letra T: libre.")
            return
        if not automatic and not messagebox.askyesno(
            "Disco experimental",
            "¿Montar T: con escritura experimental de archivos nuevos? Permite renombrar y enviar a papelera; no sobrescribir archivos existentes. Conserva los originales y mantén SKYNET abierto.",
        ):
            return
        if self.busy:
            return
        self.run(self.prepare_mount())

    async def prepare_mount(self):
        data = await collect(self.client, self.channel, self.system)
        self.ui(lambda: self.mount_fresh(data))

    def mount_fresh(self, data):
        if self.disk_active() or os.path.exists("T:\\"):
            return
        self.mount_attempted = True
        self.disk_verified = False
        self.set_items(data)
        from .drive import start_isolated

        try:
            self.mount_thread = start_isolated(self)
            self.status.set("Verificando acceso a T:…")
            self.state()
        except Exception as e:
            logging.exception("Inicio del disco")
            self.fail(str(e))

    def load_settings(self):
        try:
            data = json.loads((HOME / "settings.json").read_text(encoding="utf-8"))
            self.auto_enabled = data.get("auto_connect", True) is True
            self.mount_auto = False  # 0.22.0: sin disco T:
            days = data.get("trash_days", 0)
            self.trash_days = days if days in (0, 30, 90) else 0
        except FileNotFoundError:
            pass
        except Exception:
            logging.exception("Configuración inválida")

    def auto_connect(self):
        try:
            if (
                not getattr(self, "update_dialog_open", False)
                and self.auto_enabled
                and __import__("time").monotonic() >= self.retry_after
                and not self.auth_required
                and not self.busy
                and not self.channel
                and (HOME / "api.json").is_file()
                and (HOME / "account.session").is_file()
            ):
                self.run(self.login(interactive=False), automatic=True)
            elif not self.reconnect_tick():
                self.retry_tick()
                self.sync_tick()
        finally:
            self.r.after(30000, self.auto_connect)

    def reconnect_tick(self):
        """0.19.1: si la conexión con Telegram se perdió (p. ej. se cayó el Wi-Fi), reconecta.

        Devuelve True mientras no hay conexión, para no lanzar reintentos ni sincronizaciones que fallarían."""
        client = getattr(self, "client", None)
        if not self.channel or client is None or not hasattr(client, "is_connected"):
            return False
        try:
            if client.is_connected():
                if getattr(self, "_offline", False):
                    self._offline = False
                    self.status.set("Conexión con Telegram restablecida")
                return False
        except Exception:
            return False
        if not getattr(self, "_reconnecting", False):
            self._reconnecting = True
            self._offline = True
            self.status.set("Sin conexión con Telegram; reconectando…")

            async def job():
                try:
                    await client.connect()
                except Exception:
                    logging.info("Reconexión con Telegram no disponible aún", exc_info=True)
                finally:
                    self._reconnecting = False

            asyncio.run_coroutine_threadsafe(job(), self.loop)
        return True

    def retry_tick(self):
        """0.16.0: reintenta en segundo plano las subidas que quedaron en Pendientes."""
        import time

        try:
            if (
                not self.channel
                or self.busy
                or getattr(self, "retrying", False)
                or getattr(self, "update_dialog_open", False)
                or time.monotonic() < self.retry_after
            ):
                return
            if self.mount_auto and not self.mount_attempted and not self.disk_active():
                return  # 0.19.2: primero se monta T:; los pendientes esperan al siguiente ciclo
            handle = getattr(self, "mount_thread", None)
            mounted_since = getattr(handle, "started", None) if self.disk_active() else None
            from .drive import pending_ready, retry_pending

            inflight = getattr(self, "inflight_uploads", None)
            if inflight is None:
                inflight = self.inflight_uploads = set()
            if not pending_ready(HOME / "Pendientes", inflight=set(inflight), mounted_since=mounted_since):
                return
        except Exception:
            logging.exception("Revisión de pendientes")
            return
        # 0.19.2: el reintento corre en segundo plano sin bloquear la app (antes una ISO de 8 GB la
        # dejaba "ocupada" durante horas y T: no se montaba hasta que terminara).
        self.retrying = True
        self.status.set("Subiendo pendientes en segundo plano…")

        def on_item(n, total, path):
            # 0.21.3: "Subiendo pendientes: 125 de 6506 · archivo.jpg"
            name = str(path).rstrip("/").rsplit("/", 1)[-1]
            text = f"Subiendo pendientes: {n} de {total}  ·  {name}"
            self.ui(lambda: self.status.set(text))
            report = getattr(self, "disk_activity", None)
            if report:
                report(f"Pendientes {n} de {total} · {name}")

        async def job():
            message = "Reintento de pendientes no completado; se intentará más tarde."
            try:
                r = await retry_pending(
                    self.client,
                    self.channel,
                    self.system,
                    HOME / "Pendientes",
                    self.transfer,
                    inflight=set(inflight),
                    mounted_since=mounted_since,
                    on_item=on_item,
                )
                parts = []
                if r["subidos"]:
                    parts.append(f"{r['subidos']} subidos")
                if r["renombrados"]:
                    parts.append(f"{r['renombrados']} con nombre 'recuperado'")
                if r["ya_estaban"]:
                    parts.append(f"{r['ya_estaban']} ya estaban en Telegram")
                if r["fallidos"]:
                    parts.append(f"{r['fallidos']} fallidos (se reintentará)")
                if r.get("cancelados"):
                    parts.append(f"{r['cancelados']} cancelados")
                message = "Pendientes: " + ", ".join(parts) if parts else "Sin pendientes listos"
                if r["subidos"] or r["ya_estaban"]:
                    await self.scan()
            except Exception:
                logging.exception("Reintento de pendientes")
            finally:

                def finish(m=message):
                    self.retrying = False
                    self.status.set(m)

                self.ui(finish)

        asyncio.run_coroutine_threadsafe(job(), self.loop)

    def retry_pending_now(self):
        """0.19.2: botón "Reintentar ahora" del centro de transferencias."""
        from .drive import retry_now

        n = retry_now(HOME / "Pendientes")
        self.retry_tick()
        return n

    def cancel_uploads(self, directory=None):
        """0.19.2: cancela la subida en curso (o la de un pendiente concreto)."""
        from .drive import cancel_uploads

        n = cancel_uploads(directory)
        if directory is None and getattr(self, "uploading", False):
            self._upload_cancel = (
                True  # 0.22.0: también detiene la subida de carpetas entre archivo y archivo
            )
            n = n or 1
        if n:
            self.status.set("Cancelando subida…")
        return n

    def discard_pending(self, directory):
        """0.19.2: descarta un pendiente: cancela su subida o borra su copia y los trozos ya subidos."""
        from .drive import discard_pending

        client = self.client if self.channel else None
        future = asyncio.run_coroutine_threadsafe(discard_pending(client, self.channel, directory), self.loop)

        def finished(f):
            try:
                result = f.result()
            except Exception:
                logging.exception("No se pudo descartar %s", directory)
                self.ui(lambda: self.status.set("No se pudo descartar el pendiente"))
                return
            text = "Cancelando subida…" if result == "cancelando" else "Pendiente descartado"
            self.ui(lambda: self.status.set(text))

        future.add_done_callback(finished)
        return future

    def restore_window(self):
        self.r.deiconify()
        self.r.lift()

    @staticmethod
    def human_size(n):
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if n < 1024 or unit == "TB":
                return f"{n:.1f} {unit}" if unit != "B" else f"{n:.0f} B"
            n /= 1024

    def poll(self):
        # 0.18.3: se reprograma ANTES de procesar. Si un evento abre una ventana modal (papelera,
        # configuración, avisos), la cola sigue funcionando dentro de ella: llegan las miniaturas
        # y se libera el estado "ocupado" (antes los botones de la papelera no respondían).
        self.r.after(80, self.poll)
        while True:
            try:
                fn = self.events.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                logging.exception("Evento de interfaz")

    def ui(self, fn):
        self.events.put(fn)

    async def ask(self, title, prompt, secret=False):
        f = asyncio.get_running_loop().create_future()

        def show():
            v = simpledialog.askstring(title, prompt, parent=self.r, show="*" if secret else None)
            self.loop.call_soon_threadsafe(f.set_result, v)

        self.ui(show)
        return await f

    def run(self, coro, automatic=False):
        self.busy = True
        self.state()
        self.progress["value"] = 0
        self.status.set("Procesando…")

        async def wrapped():
            try:
                await coro
                self.ui(lambda: self.status.set("Listo" if self.channel else "Se requiere vincular Telegram"))
            except errors.FloodWaitError as e:
                logging.warning("Telegram solicita espera de %s segundos", e.seconds)
                import time

                self.retry_after = time.monotonic() + e.seconds
                self.ui(lambda s=e.seconds: self.status.set(f"Telegram solicita esperar {s} segundos."))
            except Exception as e:
                logging.exception("Operación fallida")
                if automatic:
                    self.ui(lambda: self.status.set("Conexión automática no disponible; se reintentará."))
                else:
                    self.ui(lambda s=str(e): self.fail(s))
            finally:
                self.ui(self.done)

        asyncio.run_coroutine_threadsafe(wrapped(), self.loop)

    def fail(self, s):
        self.status.set("Operación no completada")
        messagebox.showerror("SKYNET", s, parent=self.r)

    def done(self):
        self.busy = False
        self.state()
        if self.channel and self.mount_auto and not self.mount_attempted and not os.path.exists("T:\\"):
            self.mount_attempted = True
            self.r.after(1000, lambda: self.mount_drive(automatic=True))

    def connect(self):
        if not self.busy:
            self.auth_required = False
            self.run(self.login())

    async def login(self, interactive=True):
        cfg = HOME / "api.json"
        if cfg.exists():
            data = json.loads(cfg.read_text(encoding="utf-8"))
            aid = data["api_id"]
            ah = data["api_hash"]
        else:
            if not interactive:
                return
            aid = await self.ask("Configuración única", "API ID de my.telegram.org")
            ah = await self.ask("Configuración única", "API Hash de my.telegram.org", True)
            if not aid or not ah:
                return
        if not str(aid).isdigit() or int(aid) <= 0 or not re.fullmatch("[0-9a-fA-F]{32}", ah):
            raise ValueError("Credenciales API inválidas.")
        cfg_tmp = cfg.with_suffix(".tmp")
        cfg_tmp.write_text(json.dumps({"api_id": int(aid), "api_hash": ah}), encoding="utf-8")
        os.replace(cfg_tmp, cfg)
        if self.client:
            await self.client.disconnect()
            old = getattr(self.client, "skynet_index", None)
            if old is not None:
                old.close()
        # 0.19.1: más reintentos internos de Telethon; si aun así se rinde (corte de Wi-Fi largo),
        # reconnect_tick vuelve a conectar sin reiniciar la app.
        self.client = TelegramClient(
            str(HOME / "account"),
            int(aid),
            ah,
            flood_sleep_threshold=0,
            device_model="SKYNET Cloud Drive",
            connection_retries=10,
            retry_delay=3,
            auto_reconnect=True,
        )
        self.client.skynet_index = open_index()
        await self.client.connect()
        if not await self.client.is_user_authorized():
            if not interactive:
                self.auth_required = True
                await self.client.disconnect()
                return
            qr = await self.client.qr_login()
            cancelled = asyncio.Event()

            def cancel():
                self.loop.call_soon_threadsafe(cancelled.set)
                self.hide_qr()

            try:
                while not cancelled.is_set():
                    waiter = asyncio.create_task(qr.wait())
                    stopper = asyncio.create_task(cancelled.wait())
                    await asyncio.sleep(0)
                    self.ui(lambda url=qr.url: self.show_qr(url, cancel))
                    try:
                        done, _ = await asyncio.wait([waiter, stopper], return_when=asyncio.FIRST_COMPLETED)
                        if stopper in done:
                            return
                        await waiter
                        break
                    except asyncio.TimeoutError:
                        if not cancelled.is_set():
                            await qr.recreate()
                    except errors.SessionPasswordNeededError:
                        self.ui(self.hide_qr)
                        pw = await self.ask("Telegram", "Contraseña de verificación en dos pasos", True)
                        if not pw:
                            return
                        await self.client.sign_in(password=pw)
                        break
                    finally:
                        for task in (waiter, stopper):
                            if not task.done():
                                task.cancel()
                        await asyncio.gather(waiter, stopper, return_exceptions=True)
            finally:
                self.ui(self.hide_qr)
        if not await self.client.is_user_authorized():
            return
        matches = [
            d.entity
            for d in await self.client.get_dialogs()
            if d.is_channel
            and d.name == "SKYNET Cloud Drive"
            and getattr(d.entity, "broadcast", False)
            and getattr(d.entity, "creator", False)
            and not getattr(d.entity, "username", None)
            and not getattr(d.entity, "usernames", None)
        ]
        if len(matches) > 1:
            raise ValueError("Hay varios canales SKYNET; renombra los duplicados.")
        if not matches:
            if not interactive:
                self.auth_required = True
                return
            ok = await self.ask("Canal privado", "Escribe SI para crear el canal privado SKYNET Cloud Drive")
            if (ok or "").upper() != "SI":
                return
            matches = (
                await self.client(
                    CreateChannelRequest("SKYNET Cloud Drive", "Almacenamiento personal", broadcast=True)
                )
            ).chats
        channel = matches[0]
        systems = [
            d.entity
            for d in await self.client.get_dialogs()
            if d.is_channel
            and d.name == SYSTEM_TITLE
            and getattr(d.entity, "broadcast", False)
            and getattr(d.entity, "creator", False)
            and not getattr(d.entity, "username", None)
            and not getattr(d.entity, "usernames", None)
        ]
        if len(systems) > 1:
            raise ValueError("Hay varios canales SKYNET System; renombra los duplicados.")
        if not systems:
            if not interactive:
                self.auth_required = True
                return
            ok = await self.ask(
                "Índice privado", "Escribe SI para crear SKYNET System, donde se guardarán los metadatos."
            )
            if (ok or "").upper() != "SI":
                return
            systems = (
                await self.client(
                    CreateChannelRequest(SYSTEM_TITLE, "Índice privado de SKYNET Cloud Drive", broadcast=True)
                )
            ).chats
        self.system = systems[0]
        self.channel = channel
        try:
            await self.scan(full=True)
            required = getattr(self.client, "skynet_required", 0)
            if required > PROTOCOL:
                self.ui(
                    lambda: self.status.set(
                        "Solo lectura: otro equipo usa una versión más nueva de SKYNET. Actualiza."
                    )
                )
            elif required < PROTOCOL:
                # 0.16.0: declara la versión mínima de protocolo para que futuras versiones protejan el índice.
                await self.client.send_message(self.system, protocol_record(), parse_mode=None)
                self.client.skynet_required = PROTOCOL
        except Exception:
            self.channel = None
            self.system = None
            raise

    async def scan(self, full=False):
        data = await collect(self.client, self.channel, self.system, full=full)
        self.ui(lambda: self.set_items(data))

    def set_items(self, data):
        self.items = data
        self.render()

    def refresh(self):
        if self.disk_active():
            messagebox.showinfo(
                "SKYNET",
                "Para reflejar cambios externos en T:, desmonta y vuelve a montar después de terminar las transferencias.",
                parent=self.r,
            )
        self.run(self.scan(full=True))

    def new_folder(self):
        n = simpledialog.askstring("Carpeta", "Nombre:", parent=self.r)
        if n:
            self.run(self.create_folder(n, list(self.folder)))

    async def create_folder(self, n, p):
        # 0.15.4: misma validación que el disco T: (padre existente, sin duplicados).
        from .drive import publish_folder

        safe_name(n)
        key = tuple(x.casefold() for x in p + [n])
        existing = await collect(self.client, self.channel, self.system)
        for m in existing.values():
            full = tuple(x.casefold() for x in m["folder"] + [m["name"]])
            if full == key:
                raise FileExistsError("Ya existe un elemento con ese nombre: " + n)
            if tuple(x.casefold() for x in m["folder"])[: len(key)] == key:
                raise FileExistsError("La carpeta ya existe: " + n)
        await publish_folder(self.client, self.channel, self.system, "/" + "/".join(p + [n]))
        await self.scan()

    def transfer(self, a, b):
        import time

        now = time.monotonic()

        def report():
            self.progress.configure(value=100 * a / b if b else 0)
            prev = self._transfer_sample
            speed = 0
            if prev and b == prev[1] and 0 < a and a >= prev[0] and prev[0] < b and now > prev[2]:
                speed = (a - prev[0]) / (now - prev[2])
            self._transfer_sample = (a, b, now)
            self._last_transfer = now
            self.transfer_value.configure(text=f"{100 * a / b:.0f}%" if b else "—")
            self.transfer_detail.configure(text=self.human_size(a) + " / " + self.human_size(b))
            self.rate_label.configure(
                text="Transferencia actual  ·  " + (self.human_size(speed) + "/s" if speed else "Calculando…")
            )
            self.update_activity(speed)

        self.ui(report)

    def disk_activity(self, text, nbytes=0):
        """0.21.1: lo que hace el disco T: también se ve en el panel (crear carpetas, leer, subir…)."""
        import time

        now = time.monotonic()

        def report():
            self._last_transfer = now
            reads = [(t, n) for t, n in getattr(self, "_disk_reads", []) if now - t <= 3]
            if nbytes:
                reads.append((now, nbytes))
            self._disk_reads = reads
            speed = sum(n for _, n in reads) / 3 if nbytes else 0
            self.transfer_value.configure(text="Disco T:")
            self.transfer_detail.configure(text=text)
            self.rate_label.configure(
                text="Transferencia actual  ·  "
                + text
                + (f"  ·  {self.human_size(speed)}/s" if speed else "")
            )
            if speed:
                self.update_activity(speed)

        self.ui(report)

    def upload(self):
        paths = filedialog.askopenfilenames(parent=self.r)
        if paths:
            self.upload_paths(list(paths), list(self.folder))

    def upload_folder(self):
        """0.22.0: sube una carpeta completa (con sus subcarpetas) a la carpeta que estás viendo."""
        d = filedialog.askdirectory(parent=self.r)
        if d:
            self.upload_paths([d], list(self.folder))

    def upload_paths(self, paths, folder):
        """0.22.0: subida en segundo plano de archivos y carpetas (botones o arrastrar a la ventana).

        Muestra "Subiendo 12 de 340 · foto.jpg", se puede cancelar en Transferencias y, si se corta,
        repetir la misma subida continúa donde quedó (lo que ya está en Telegram se salta)."""
        from .drive import plan_upload, upload_tree, UploadCancelled

        if not self.channel:
            self.fail("Conecta Telegram antes de subir archivos.")
            return
        if getattr(self, "uploading", False):
            messagebox.showinfo(
                "SKYNET",
                "Ya hay una subida en curso. Espera a que termine o cancélala en Transferencias.",
                parent=self.r,
            )
            return
        self.uploading = True
        self._upload_cancel = False
        self.upload_left = 0
        self.status.set("Preparando la subida…")

        def on_item(n, total, path):
            self.upload_left = total - n + 1
            name = path.rsplit("/", 1)[-1]
            self.ui(lambda: self.status.set(f"Subiendo {n} de {total}  ·  {name}"))

        async def job():
            message, total = "Subida interrumpida", 0
            try:
                folders, files, skipped = await asyncio.to_thread(plan_upload, paths, folder)
                total = len(files)
                self.upload_left = total
                r = await upload_tree(
                    self.client,
                    self.channel,
                    self.system,
                    folders,
                    files,
                    self.transfer,
                    on_item,
                    lambda: self._upload_cancel,
                )
                parts = [f"{r['subidos']} subidos"]
                if r["ya_estaban"]:
                    parts.append(f"{r['ya_estaban']} ya estaban")
                if r["carpetas"]:
                    parts.append(f"{r['carpetas']} carpetas nuevas")
                if r["fallidos"]:
                    parts.append(f"{r['fallidos']} con error (vuelve a subir lo mismo para reintentarlos)")
                if skipped:
                    parts.append(f"{len(skipped)} omitidos (vacíos o con nombre no válido)")
                    logging.info("Omitidos en la subida: %s", skipped[:50])
                message = "Subida terminada: " + ", ".join(parts)
            except UploadCancelled:
                message = "Subida cancelada. Lo que ya subió se conserva; repite la subida para continuar."
            except Exception as e:
                logging.exception("Subida")
                message = f"Subida interrumpida: {e}. Repite la subida para continuar donde quedó."
            finally:
                self.upload_left = 0
                try:
                    await self.scan()
                except Exception:
                    logging.exception("No se pudo recargar el índice")

                def finish(m=message):
                    self.uploading = False
                    self.status.set(m)
                    notify = getattr(self, "notify", None)
                    if notify and total >= 5:
                        notify("SKYNET Cloud Drive", m)

                self.ui(finish)

        asyncio.run_coroutine_threadsafe(job(), self.loop)

    async def send(self, paths, folder):
        # 0.15.4: usa la misma ruta que el disco T: (publish_file): rechaza duplicados,
        # calcula SHA-256 fuera del hilo de Telegram y confirma el tamaño remoto.
        from .drive import publish_file, UploadCancelled

        skipped = []
        sent = 0
        try:
            for path in paths:
                p = Path(path)
                safe_name(p.name)
                size = p.stat().st_size
                if not 0 < size <= MAX_FILE:
                    raise ValueError("Archivo vacío o demasiado grande (máximo ~49 GB): " + p.name)
                self.ui(lambda n=p.name: self.status.set("Subiendo " + n + "…"))
                try:
                    await publish_file(
                        self.client,
                        self.channel,
                        self.system,
                        "/" + "/".join(folder + [p.name]),
                        p,
                        self.transfer,
                    )
                except FileExistsError:
                    skipped.append(p.name)
                    continue
                except UploadCancelled:
                    self.ui(lambda n=p.name: self.status.set("Subida cancelada: " + n))
                    return
                sent += 1
        finally:
            await self.scan()
        if skipped:
            raise FileExistsError(
                f"Subidos: {sent}. Omitidos porque ya existen en esta carpeta: " + ", ".join(skipped)
            )

    def clean_legacy(self):
        if messagebox.askyesno(
            "Limpiar archivos",
            "Copiar los metadatos antiguos al índice privado y retirar el texto de los archivos? No se borrarán documentos.",
            parent=self.r,
        ):
            self.run(self.migrate())

    async def migrate(self):
        current, trashed = await collect(self.client, self.channel, self.system, include_trash=True)
        ensure_writable(self.client)
        async for msg in self.client.iter_messages(self.channel):
            meta = parse(msg.message or "", bool(msg.document))
            if not meta or meta["kind"] != "file" or msg.id in trashed:
                continue
            meta = current.get(msg.id, meta)
            await self.client.send_message(
                self.system, encode(self.channel.id, msg.id, meta), parse_mode=None
            )
            await self.client.edit_message(self.channel, msg.id, "", parse_mode=None)
        await self.scan()

    def trash_selected(self, event=None):
        if self.busy or not self.channel:
            return
        if self.disk_active():
            self.fail("Desmonta T: antes de usar la papelera desde SKYNET.")
            return
        selection = self.tree.selection()
        if not selection:
            return
        key = selection[0]
        folder = key.startswith("d")
        name = key[1:] if folder else self.items[int(key[1:])]["name"]
        path = "/" + "/".join(self.folder + [name])
        if messagebox.askyesno(
            "Papelera", "¿Enviar a papelera " + name + "? Solo carpetas vacías.", parent=self.r
        ):
            self.run(self.trash_item(path, folder))

    async def trash_item(self, path, folder):
        from .drive import publish_trash

        await publish_trash(self.client, self.channel, self.system, path, folder)
        await self.scan()

    def show_trash(self):
        if self.busy or not self.channel:
            return
        if self.disk_active():
            self.fail("Desmonta T: antes de administrar la papelera.")
            return
        self.run(self.load_trash())

    async def load_trash(self):
        _, trash = await collect(self.client, self.channel, self.system, include_trash=True)
        self.ui(lambda: self.trash_window(trash))

    async def purge_item(self, i):
        await purge_file(self.client, self.channel, self.system, i)
        await self.scan()

    async def restore_item(self, i):
        """Restaura un elemento; si es una carpeta, también lo que estaba dentro (0.18.0)."""
        from .drive import publish_trash

        _, trash = await collect(self.client, self.channel, self.system, include_trash=True)
        m = trash.get(i)
        await publish_trash(self.client, self.channel, self.system, restore_id=i)
        skipped = 0
        if m and m["kind"] == "folder":
            key = folded(path_of(m))
            for j, v in sorted(trash.items()):
                if j != i and len(path_of(v)) > len(key) and folded(path_of(v))[: len(key)] == key:
                    try:
                        await publish_trash(self.client, self.channel, self.system, restore_id=j)
                    except (FileExistsError, FileNotFoundError):
                        skipped += 1
        await self.scan()
        if skipped:
            raise FileExistsError(
                f"Carpeta restaurada; {skipped} elemento(s) no se restauraron porque su ruta está ocupada"
            )

    async def empty_trash(self, older_than_days=None):
        """0.18.0: borrado definitivo de los archivos de la papelera (todos o los más antiguos)."""
        import time

        _, trash = await collect(self.client, self.channel, self.system, include_trash=True)
        limit = time.time() - older_than_days * 86400 if older_than_days else None
        ids = [
            i
            for i, m in trash.items()
            if i > 0
            and m["kind"] == "file"
            and (limit is None or (m.get("trashed_at") and m["trashed_at"] < limit))
        ]
        await purge_files(self.client, self.channel, self.system, ids)
        await self.scan()
        return len(ids)

    async def move_item(self, old, dest_folder):
        """0.18.0: mueve un archivo o carpeta (listas de partes de ruta) a otra carpeta."""
        from .drive import publish_rename

        await publish_rename(
            self.client,
            self.channel,
            self.system,
            "/" + "/".join(old),
            "/" + "/".join(list(dest_folder) + [old[-1]]),
        )
        await self.scan()

    async def receive_meta(self, i, meta, dest):
        """Descarga un archivo con sus metadatos (también versiones en la papelera y archivos en trozos)."""
        ids = meta.get("parts")
        m = await self.client.get_messages(self.channel, ids=list(ids) if ids else i)
        await download_verified(self.client, list(m) if ids else m, meta, dest, self.transfer)

    def sync_tick(self):
        """0.18.0: con T: desmontado, trae cambios de otros equipos cada minuto (y caducidad de papelera)."""
        import time

        now = time.monotonic()
        if (
            not self.channel
            or self.busy
            or self.disk_active()
            or getattr(self, "update_dialog_open", False)
            or now - getattr(self, "_last_sync", 0) < 60
        ):
            return
        self._last_sync = now

        async def job():
            try:
                await self.scan()
                days = getattr(self, "trash_days", 0)
                if days and time.time() - getattr(self, "_last_expiry", 0) > 86400:
                    self._last_expiry = time.time()
                    n = await self.empty_trash(days)
                    if n:
                        self.ui(
                            lambda: self.status.set(
                                f"Papelera: {n} archivo(s) de más de {days} días eliminados"
                            )
                        )
            except Exception:
                logging.info("Sincronización automática no disponible ahora", exc_info=True)

        asyncio.run_coroutine_threadsafe(job(), self.loop)

    def download(self):
        s = self.tree.selection()
        if not s or not s[0].startswith("f"):
            return
        dest = filedialog.askdirectory(parent=self.r)
        if dest:
            self.run(self.receive(int(s[0][1:]), dest))

    async def receive(self, i, dest):
        await self.receive_meta(i, self.items[i], dest)

    def wait_close(self):
        if self.disk_active():
            self.r.after(200, self.wait_close)
        else:
            self.close(force=True)

    # Base de métodos que la interfaz Qt extiende con super().
    def update_dashboard(self):
        import time

        try:
            # 0.22.0: la tarjeta del disco T: pasa a ser la cola de subida
            left = int(getattr(self, "upload_left", 0) or 0) + int(getattr(self, "_pending_count", 0) or 0)
            self.disk_value.configure(text=f"{left} archivos" if left else "Vacía")
            self.disk_detail.configure(text="Subiendo a Telegram" if left else "Todo está en Telegram")
            if time.monotonic() - self._last_transfer > 3:
                self.rate_label.configure(text="Transferencia actual  ·  —")
                self.transfer_value.configure(text="En proceso" if self.busy else "—")
                self.transfer_detail.configure(
                    text="Operación activa" if self.busy else "Sin tráfico reciente"
                )
                self._transfer_sample = None
            if not self._cache_job and time.monotonic() - self._cache_last >= 2:  # 0.21.1: antes 5 s
                self._cache_job = True
                self._cache_last = time.monotonic()
                # 0.22.1: sin disco T: no hay caché del disco que medir (en 0.22.0 esto fallaba y la
                # cola de subida y la caché dejaban de actualizarse)
                threading.Thread(target=self.measure_local, args=(None,), daemon=True).start()
        except Exception:
            logging.exception("Indicadores de interfaz")
        finally:
            self.r.after(1000, self.update_dashboard)

    def measure_local(self, cache):
        # Inspect only the application's own temporary cache and pending directory; never T:.
        size = 0
        count = 0
        ok = True
        try:
            seen = set()
            for root in (HOME / "CacheDisco", HOME / "CacheMiniaturas", cache):
                if not root:
                    continue
                for base, _dirs, files in os.walk(root, followlinks=False):
                    for name in files:
                        try:
                            p = Path(base) / name
                            st = p.stat()
                            key = (st.st_dev, st.st_ino) if st.st_ino else str(p.resolve())
                            if key not in seen:
                                size += st.st_size
                                seen.add(key)
                        except OSError:
                            pass
            pending = HOME / "Pendientes"
            count = sum(1 for p in pending.iterdir() if p.is_dir()) if pending.is_dir() else 0
        except OSError:
            ok = False

        def show():
            self._cache_job = False
            self._pending_count = count if ok else 0
            self.cache_value.configure(text=self.human_size(size) if ok else "—")
            self.pending_label.configure(
                text=self.pending_text(count, time.monotonic()) if ok else "Pendientes locales: —"
            )

        self.ui(show)

    def pending_text(self, count, now):
        """0.21.3: pendientes con ritmo y tiempo estimado, y aviso junto al reloj cuando se vacían."""
        hist = [(t, c) for t, c in getattr(self, "_pending_hist", []) if now - t <= 600]
        previous = hist[-1][1] if hist else None
        if previous is not None and count > previous:
            hist = []  # entraron archivos nuevos: se vuelve a medir
        hist.append((now, count))
        self._pending_hist = hist
        peak = max(getattr(self, "_pending_peak", 0), count)
        self._pending_peak = peak if count else 0
        if count == 0:
            if previous:
                notify = getattr(self, "notify", None)
                if notify:
                    notify("SKYNET Cloud Drive", f"Se terminaron de subir los archivos ({peak} en total).")
                self.status.set(f"Pendientes subidos ({peak})")
            return "Pendientes locales: 0"
        text = f"Pendientes locales: {count}"
        t0, c0 = hist[0]
        if now - t0 >= 60 and c0 > count:
            per_min = (c0 - count) * 60 / (now - t0)
            minutes = count / per_min
            left = f"{minutes:.0f} min" if minutes < 90 else f"{minutes / 60:.1f} h"
            text += f"  ·  {per_min:.0f}/min  ·  faltan ~{left}"
        return text

    # ------------------------------------------------------------- 0.21.0: actualización automática
    def update_tick(self):
        """Revisión periódica (la versión .exe consulta GitHub como mucho cada 6 h)."""
        try:
            self.check_updates()
        finally:
            self.r.after(3600 * 1000, self.update_tick)

    def check_updates(self, manual=False):
        from . import autoupdate

        state = HOME / "actualizacion.json"
        if not manual and (not getattr(sys, "frozen", False) or not autoupdate.due(state)):
            return
        if getattr(self, "_update_check", False):
            return
        self._update_check = True
        if manual:
            self.status.set("Buscando actualizaciones…")

        def work():
            info = error = None
            try:
                info = autoupdate.latest()
            except Exception as e:
                error = e
                logging.info("No se pudo consultar actualizaciones", exc_info=True)
            autoupdate.mark_checked(state)
            self.ui(lambda: self._update_found(info, error, manual))

        threading.Thread(target=work, daemon=True).start()

    def _update_found(self, info, error, manual):
        from . import autoupdate, VERSION as current

        self._update_check = False
        if error is not None:
            if manual:
                self.status.set("No se pudo consultar actualizaciones")
                messagebox.showerror(
                    "SKYNET", f"No se pudo consultar las actualizaciones en GitHub.\n\n{error}", parent=self.r
                )
            return
        if not autoupdate.is_newer(info, current):
            if manual:
                self.status.set(f"SKYNET {current} está al día")
                messagebox.showinfo("SKYNET", f"Ya tienes la última versión ({current}).", parent=self.r)
            return
        notes = info["notes"][:700] + ("…" if len(info["notes"]) > 700 else "")
        if messagebox.askyesno(
            "Actualización disponible",
            f"Hay una versión nueva: {info['version']} (tienes {current}).\n\n{notes}\n\n"
            "¿Descargar e instalar ahora? SKYNET se cerrará y se volverá a abrir solo en menos de un minuto.",
            parent=self.r,
        ):
            self.install_update(info)
        else:
            self.status.set(f"Versión {info['version']} disponible: instálala desde Actualizaciones")

    def install_update(self, info):
        from . import autoupdate
        from .drive import active_uploads

        if self.busy:
            messagebox.showwarning(
                "SKYNET",
                "Hay una operación en curso. Espera a que termine y vuelve a intentar.",
                parent=self.r,
            )
            return
        if (active_uploads() or getattr(self, "retrying", False)) and not messagebox.askyesno(
            "SKYNET",
            "Hay archivos subiéndose a Telegram. No se pierden: están guardados en tu PC (Pendientes) y "
            "se siguen subiendo solos cuando SKYNET se vuelva a abrir.\n\nAntes de seguir, comprueba que "
            "no haya ninguna copia de Windows hacia T: todavía en curso.\n\n¿Actualizar de todos modos?",
            parent=self.r,
        ):
            return
        self.status.set("Descargando actualización…")

        def progress(done, total):
            self.ui(lambda: self.status.set(f"Descargando actualización… {100 * done // max(total, 1)}%"))

        def work():
            try:
                path = autoupdate.download(info, HOME / "Actualizaciones", progress)
            except Exception as e:
                logging.exception("Descarga de actualización")
                self.ui(lambda e=e: self.fail(f"No se pudo descargar la actualización: {e}"))
                return
            self.ui(lambda: self._apply_downloaded(path, 0))

        threading.Thread(target=work, daemon=True).start()

    def _apply_downloaded(self, path, attempt):
        from . import autoupdate

        if self.disk_active():
            if attempt == 0:
                self.mount_attempted = True
                self.mount_thread.stop()
                self.status.set("Desmontando T: para actualizar…")
            if attempt >= 150:
                self.fail("No se pudo desmontar T:. Cierra los archivos abiertos en T: y vuelve a intentar.")
                return
            self.r.after(200, lambda: self._apply_downloaded(path, attempt + 1))
            return
        try:
            autoupdate.launch_installer(path, HOME)
        except Exception as e:
            logging.exception("No se pudo iniciar el instalador")
            self.fail(f"No se pudo iniciar el instalador: {e}")
            return
        logging.info("Actualización %s: instalador lanzado; SKYNET se cierra", path.name)
        self.status.set("Instalando actualización…")
        # 0.21.2: asegura que el proceso termine (el instalador espera a que desaparezca)
        killer = threading.Timer(6, os._exit, (0,))
        killer.daemon = True
        killer.start()
        self.close(force=True)

    def apply_update(self, win, restore):
        if getattr(sys, "frozen", False):
            # 0.21.0: la versión instalada (.exe) se actualiza sola desde GitHub
            self.check_updates(manual=True)
            return
        if self.busy:
            messagebox.showwarning("SKYNET", "Termina las transferencias antes de actualizar.", parent=win)
            return
        path = (
            None
            if restore
            else filedialog.askopenfilename(
                parent=win,
                title="Selecciona la actualización SKYNET (.zip)",
                filetypes=[("Actualización ZIP", "*.zip")],
            )
        )
        if not restore and not path:
            return
        if not messagebox.askyesno(
            "SKYNET",
            "¿Aplicar el cambio y reiniciar SKYNET? Utiliza únicamente archivos de confianza.",
            parent=win,
        ):
            return
        if self.busy:
            messagebox.showwarning("SKYNET", "Hay una operación activa. Intenta nuevamente.", parent=win)
            return
        if self.disk_active():
            if not messagebox.askyesno(
                "SKYNET",
                "Cierra los documentos abiertos en T:. ¿Desmontar y actualizar? Se cancelarán las descargas del disco.",
                parent=win,
            ):
                return
            self.mount_attempted = True
            self.mount_thread.stop()
            self.update_dialog_open = True
            self.update_waiting = True
            self.r.after(200, lambda: self.finish_update(path, restore, 0))
            return
        self.finish_update(path, restore, 0)

    def finish_update(self, path, restore, attempt):
        win = self.r
        if self.disk_active():
            self.update_dialog_open = True
            if attempt >= 100:
                self.update_dialog_open = False
                self.fail("No se pudo desmontar T:. Actualización cancelada.")
                return
            self.r.after(200, lambda: self.finish_update(path, restore, attempt + 1))
            return
        self.update_dialog_open = False
        if self.busy:
            self.fail("Hay una operación activa. Actualización cancelada.")
            return
        try:
            from updater import schedule

            schedule(path, restore)
        except Exception as e:
            logging.exception("No se pudo programar la actualización")
            messagebox.showerror("SKYNET", str(e), parent=win)
            return
        self.close(force=True)
