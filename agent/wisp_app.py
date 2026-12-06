"""Wisp desktop app: a small window and tray icon around the Wisp agent.

Shows this computer's ID and password, lets the user pick the server,
switch remote control on or off, and see or end active sessions.
The agent itself runs on an asyncio loop in a background thread.
"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import logging
import logging.handlers
import queue
import sys
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import messagebox
from urllib.parse import urlsplit, urlunsplit

import updater
import wisp_agent  # sets DPI awareness before any window exists
from capture import tune_encoders
from icon import DOT_GREEN, make_icon
from version import __version__
from wisp_agent import CONFIG_DIR, Agent, load_config, random_password, save_config, viewer_url

APP_NAME = "Wisp"
DEFAULT_SERVER = "ws://localhost:8080/ws"
UPDATE_DIR = CONFIG_DIR / "update"

BG = "#0d1017"
PANEL = "#151a24"
LINE = "#263041"
TEXT = "#e7ecf3"
MUTED = "#8b96a8"
ACCENT = "#8aa6ff"
DANGER = "#f2697a"
OK = "#5fd39a"
WARN = "#e8c06a"

log = logging.getLogger("wisp.app")


def normalize_server(raw: str) -> str:
    """Accepts '192.168.1.10:8080', 'http://host', 'wss://host/ws' and returns a WebSocket URL."""
    raw = raw.strip()
    if not raw:
        return DEFAULT_SERVER
    if "://" not in raw:
        raw = "ws://" + raw
    parts = urlsplit(raw)
    scheme = {"http": "ws", "https": "wss"}.get(parts.scheme, parts.scheme)
    if scheme not in ("ws", "wss") or not parts.netloc:
        raise ValueError("Enter an address such as 192.168.1.10:8080 or wss://example.com")
    path = parts.path if parts.path not in ("", "/") else "/ws"
    return urlunsplit((scheme, parts.netloc, path, "", ""))


def single_instance() -> int | None:
    """Returns a mutex handle (0 off Windows), or None if Wisp is already running."""
    if sys.platform != "win32":
        return 0
    handle = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\WispAgentApp")
    if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        ctypes.windll.kernel32.CloseHandle(handle)
        return None
    return handle


def release_instance(handle: int | None) -> None:
    if handle and sys.platform == "win32":
        ctypes.windll.kernel32.CloseHandle(handle)


def setup_logging() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(CONFIG_DIR / "wisp.log", maxBytes=1_000_000,
                                                   backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    for noisy in ("aiortc", "aioice", "aiohttp"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


class AgentThread:
    """Runs the agent's event loop off the UI thread and relays its status events."""

    def __init__(self, agent_args: argparse.Namespace, events: queue.Queue) -> None:
        self.events = events
        self.loop = asyncio.new_event_loop()
        self.agent = Agent(agent_args, on_status=lambda e, d: events.put((e, d)))
        self.thread = threading.Thread(target=self._run, name="wisp-agent", daemon=True)
        self.task: asyncio.Task | None = None

    def start(self) -> None:
        self.thread.start()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.task = self.loop.create_task(self.agent.run())
        try:
            self.loop.run_until_complete(self.task)
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # never let the UI hang on a dead agent
            log.exception("Agent crashed")
            self.events.put(("fatal", f"Wisp stopped unexpectedly: {exc}"))

    def call(self, coro) -> None:
        asyncio.run_coroutine_threadsafe(coro, self.loop)

    def stop(self, timeout: float = 3.0) -> None:
        if self.task is not None and self.loop.is_running():
            self.loop.call_soon_threadsafe(self.task.cancel)
            self.thread.join(timeout)


class WispWindow:
    def __init__(self, root: tk.Tk, worker: AgentThread, events: queue.Queue, mutex: int | None = None) -> None:
        self.root = root
        self.mutex = mutex
        self.update_info: updater.UpdateInfo | None = None
        self.update_busy = False
        self.install_when_found = False  # set by --update
        self.worker = worker
        self.agent = worker.agent
        self.events = events
        self.tray = None
        self.sessions = 0
        self.hidden_notice_shown = False

        root.title(APP_NAME)
        root.configure(bg=BG)
        root.resizable(False, False)
        self._icon_photo = self._photo(make_icon(64))
        root.iconphoto(True, self._icon_photo)
        root.protocol("WM_DELETE_WINDOW", self.hide)

        self._build()
        self._dark_title_bar()
        root.after(100, self._poll_events)

    def _dark_title_bar(self) -> None:
        if sys.platform != "win32":
            return
        try:
            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            value = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
        except (AttributeError, OSError):
            pass

    # ------------------------------------------------------------------ layout

    @staticmethod
    def _photo(image):
        from PIL import ImageTk
        return ImageTk.PhotoImage(image)

    def _button(self, parent, text, command, accent=False, danger=False):
        fg = BG if accent else (DANGER if danger else TEXT)
        bg = ACCENT if accent else LINE
        b = tk.Button(parent, text=text, command=command, font=("Segoe UI", 9, "bold"),
                      fg=fg, bg=bg, activeforeground=fg, activebackground=MUTED,
                      relief="flat", bd=0, padx=12, pady=5, cursor="hand2",
                      highlightthickness=1, highlightbackground=LINE)
        return b

    def _build(self) -> None:
        pad = {"padx": 22}
        root = self.root

        header = tk.Frame(root, bg=BG)
        header.pack(fill="x", pady=(20, 4), **pad)
        self._logo = self._photo(make_icon(32))
        tk.Label(header, image=self._logo, bg=BG).pack(side="left")
        tk.Label(header, text="Wisp", font=("Segoe UI Semibold", 17), fg=TEXT, bg=BG).pack(side="left", padx=10)
        self.status_dot = tk.Label(header, text="●", font=("Segoe UI", 11), fg=WARN, bg=BG)
        self.status_text = tk.Label(header, text="Connecting…", font=("Segoe UI", 10), fg=MUTED, bg=BG)
        self.status_text.pack(side="right")
        self.status_dot.pack(side="right", padx=(0, 4))

        tk.Label(root, text="Share this computer: give the ID and password to the person\n"
                            "who will connect. Only share them with people you trust.",
                 justify="left", font=("Segoe UI", 9), fg=MUTED, bg=BG).pack(anchor="w", pady=(6, 12), **pad)

        card = tk.Frame(root, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        card.pack(fill="x", **pad)

        self.id_value = self._field(card, "YOUR ID", self._format_id(self.agent.agent_id),
                                    ("Segoe UI Semibold", 22), [("Copy", self.copy_id)])
        tk.Frame(card, bg=LINE, height=1).pack(fill="x", padx=16)
        self.pw_value = self._field(card, "PASSWORD", self.agent.password, ("Consolas", 20, "bold"),
                                    [("New", self.new_password), ("Copy", self.copy_password)])

        options = tk.Frame(root, bg=BG)
        options.pack(fill="x", pady=(14, 0), **pad)
        self.allow_control = tk.BooleanVar(value=not self.agent.view_only)
        tk.Checkbutton(options, text="Allow remote control (mouse and keyboard)", variable=self.allow_control,
                       command=self.toggle_control, font=("Segoe UI", 10), fg=TEXT, bg=BG,
                       activebackground=BG, activeforeground=TEXT, selectcolor=PANEL,
                       highlightthickness=0, bd=0).pack(anchor="w")

        server_row = tk.Frame(root, bg=BG)
        server_row.pack(fill="x", pady=(12, 0), **pad)
        tk.Label(server_row, text="Server", font=("Segoe UI", 9), fg=MUTED, bg=BG).pack(anchor="w")
        entry_row = tk.Frame(server_row, bg=BG)
        entry_row.pack(fill="x", pady=(3, 0))
        self.server_var = tk.StringVar(value=self.agent.server)
        entry = tk.Entry(entry_row, textvariable=self.server_var, font=("Segoe UI", 10), fg=TEXT, bg=PANEL,
                         insertbackground=TEXT, relief="flat", highlightthickness=1,
                         highlightbackground=LINE, highlightcolor=ACCENT)
        entry.pack(side="left", fill="x", expand=True, ipady=5)
        entry.bind("<Return>", lambda _e: self.apply_server())
        self._button(entry_row, "Apply", self.apply_server).pack(side="left", padx=(8, 0))
        self.viewer_hint = tk.Label(server_row, text="", font=("Segoe UI", 9), fg=MUTED, bg=BG)
        self.viewer_hint.pack(anchor="w", pady=(4, 0))
        self._update_viewer_hint()

        footer = tk.Frame(root, bg=BG)
        footer.pack(fill="x", pady=(14, 14), **pad)
        self.session_text = tk.Label(footer, text="No one is connected.", font=("Segoe UI", 10),
                                     fg=MUTED, bg=BG)
        self.session_text.pack(side="left")
        self.end_button = self._button(footer, "End sessions", self.end_sessions, danger=True)
        self.end_button.config(state="disabled", disabledforeground=MUTED)
        self.end_button.pack(side="right")

        tk.Frame(root, bg=LINE, height=1).pack(fill="x", **pad)
        about = tk.Frame(root, bg=BG)
        about.pack(fill="x", pady=(8, 14), **pad)
        tk.Label(about, text=f"Wisp {__version__}", font=("Segoe UI", 9), fg=MUTED, bg=BG).pack(side="left")
        self.update_link = tk.Label(about, text="Check for updates", font=("Segoe UI", 9, "underline"),
                                    fg=MUTED, bg=BG, cursor="hand2")
        self.update_link.pack(side="right")
        self.update_link.bind("<Button-1>", lambda _e: self.on_update_link())

    def _field(self, parent, label, value, font, buttons):
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=16, pady=12)
        left = tk.Frame(row, bg=PANEL)
        left.pack(side="left")
        tk.Label(left, text=label, font=("Segoe UI", 8, "bold"), fg=MUTED, bg=PANEL).pack(anchor="w")
        value_label = tk.Label(left, text=value, font=font, fg=TEXT, bg=PANEL)
        value_label.pack(anchor="w")
        for text, command in reversed(buttons):
            self._button(row, text, command).pack(side="right", padx=(6, 0))
        return value_label

    @staticmethod
    def _format_id(agent_id: str) -> str:
        return " ".join(agent_id[i:i + 3] for i in range(0, 9, 3))

    def _update_viewer_hint(self) -> None:
        host = urlsplit(self.agent.server).hostname or ""
        url = viewer_url(self.agent.server)
        if host in ("localhost", "127.0.0.1"):
            self.viewer_hint.config(text="Viewers on other devices use this computer's network address.")
        else:
            self.viewer_hint.config(text=f"Connect from any browser at {url}")

    # ------------------------------------------------------------------ actions

    def _copy(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def copy_id(self) -> None:
        self._copy(self.agent.agent_id)

    def copy_password(self) -> None:
        self._copy(self.agent.password)

    def new_password(self) -> None:
        # Existing sessions stay connected; the new password applies to the next connection.
        self.agent.password = random_password()
        self.pw_value.config(text=self.agent.password)

    def toggle_control(self) -> None:
        self.agent.view_only = not self.allow_control.get()
        save_config(view_only=self.agent.view_only)

    def apply_server(self) -> None:
        try:
            server = normalize_server(self.server_var.get())
        except ValueError as exc:
            messagebox.showerror(APP_NAME, str(exc), parent=self.root)
            return
        self.server_var.set(server)
        if server == self.agent.server:
            return
        save_config(server=server)
        self.worker.call(self.agent.change_server(server))
        self._update_viewer_hint()

    def end_sessions(self) -> None:
        self.worker.call(self.agent.disconnect_all())

    # ------------------------------------------------------------------ status

    def _set_status(self, color: str, text: str) -> None:
        self.status_dot.config(fg=color)
        self.status_text.config(text=text)

    def _poll_events(self) -> None:
        try:
            while True:
                event, detail = self.events.get_nowait()
                self._on_event(event, detail)
        except queue.Empty:
            pass
        self.root.after(150, self._poll_events)

    def _on_event(self, event: str, detail) -> None:
        if event.startswith("update_"):
            self._on_update_event(event, detail)
        elif event == "connecting":
            self._set_status(WARN, "Connecting…")
        elif event == "online":
            self._set_status(OK, "Ready")
        elif event == "offline":
            self._set_status(WARN, "Server unreachable, retrying")
        elif event == "fatal":
            self._set_status(DANGER, "Stopped")
            messagebox.showerror(APP_NAME, str(detail), parent=self.root)
        elif event == "rejected":
            self.notify("Someone tried to connect with a wrong password.")
        elif event == "sessions":
            previous, self.sessions = self.sessions, int(detail)
            if self.sessions:
                who = "1 viewer" if self.sessions == 1 else f"{self.sessions} viewers"
                self.session_text.config(text=f"● Connected: {who}", fg=ACCENT)
                self.end_button.config(state="normal")
                if self.sessions > previous:
                    self.notify("Someone connected to this computer.")
            else:
                self.session_text.config(text="No one is connected.", fg=MUTED)
                self.end_button.config(state="disabled")
            if self.tray is not None:
                self.tray.icon = make_icon(64, DOT_GREEN if self.sessions else None)

    # ------------------------------------------------------------------ updates

    def _set_update_link(self, text: str, color: str = MUTED, bold: bool = False) -> None:
        weight = "bold" if bold else "normal"
        self.update_link.config(text=text, fg=color, font=("Segoe UI", 9, weight, "underline"))

    def check_for_updates(self, user: bool) -> None:
        """Checks GitHub in the background. user=False is the quiet daily check."""
        if self.update_busy:
            return
        self.update_busy = True
        if user:
            self._set_update_link("Checking…")

        def run() -> None:
            try:
                info = updater.check()
                save_config(last_update_check=time.time())
                self.events.put(("update_checked", (info, user)))
            except Exception as exc:
                log.warning("Update check failed: %s", exc)
                self.events.put(("update_check_failed", (str(exc), user)))

        threading.Thread(target=run, name="wisp-update-check", daemon=True).start()

    def schedule_auto_check(self) -> None:
        config = load_config()
        if config.get("auto_update_check", True) and updater.due_for_check(config.get("last_update_check")):
            self.root.after(8000, lambda: self.check_for_updates(user=False))
        # Check again later for apps left running in the tray for days.
        self.root.after(6 * 3600 * 1000, self.schedule_auto_check)

    def on_update_link(self) -> None:
        if self.update_busy:
            return
        if self.update_info is None:
            self.check_for_updates(user=True)
        else:
            self.install_update()

    def install_update(self, confirm: bool = True) -> None:
        info = self.update_info
        if info is None:
            return
        reason = updater.cannot_self_update()
        if not confirm and reason:
            log.warning("Cannot update: %s", reason)
            return
        if confirm:
            self.show()
        if reason:
            if messagebox.askyesno(APP_NAME, f"{reason}\n\nOpen the download page?", parent=self.root):
                webbrowser.open(info.page_url)
            return
        warning = "\n\nThe active session will end." if self.sessions else ""
        if confirm and not messagebox.askyesno(
                APP_NAME,
                f"Update Wisp from {__version__} to {info.version}?\n\n"
                f"Wisp downloads the new version from GitHub, checks it, and restarts. "
                f"Your ID and settings stay the same.{warning}", parent=self.root):
            return
        self.update_busy = True
        self._set_update_link("Downloading…", ACCENT)

        def progress(fraction: float) -> None:
            self.events.put(("update_progress", fraction))

        def run() -> None:
            try:
                path = updater.download(info, UPDATE_DIR, progress)
                self.events.put(("update_downloaded", path))
            except Exception as exc:
                log.warning("Update download failed: %s", exc)
                self.events.put(("update_failed", str(exc)))

        threading.Thread(target=run, name="wisp-update-download", daemon=True).start()

    def _on_update_event(self, event: str, detail) -> None:
        if event == "update_checked":
            self.update_busy = False
            info, user = detail
            self.update_info = info
            if info is None:
                if user:
                    self._set_update_link("Wisp is up to date")
                    self.root.after(4000, lambda: self.update_info is None and not self.update_busy
                                    and self._set_update_link("Check for updates"))
                return
            self._set_update_link(f"Update to {info.version}", ACCENT, bold=True)
            if self.install_when_found:
                self.install_update(confirm=False)
                return
            config = load_config()
            if config.get("notified_update") != info.version:
                save_config(notified_update=info.version)
                self.notify(f"Wisp {info.version} is available. Open Wisp to update.")
        elif event == "update_check_failed":
            self.update_busy = False
            message, user = detail
            if user and not self.install_when_found:
                self._set_update_link("Check for updates")
                messagebox.showwarning(APP_NAME, f"Could not check for updates.\n\n{message}", parent=self.root)
        elif event == "update_progress":
            self._set_update_link(f"Downloading… {int(detail * 100)}%", ACCENT)
        elif event == "update_failed":
            self.update_busy = False
            self._set_update_link(f"Update to {self.update_info.version}" if self.update_info else
                                  "Check for updates", ACCENT, bold=True)
            messagebox.showerror(APP_NAME, f"The update failed.\n\n{detail}", parent=self.root)
        elif event == "update_downloaded":
            self._set_update_link("Restarting…", ACCENT)
            self.root.update_idletasks()
            self.restart_into(detail)

    def restart_into(self, downloaded) -> None:
        """Stops everything, swaps in the new exe and starts it."""
        self.worker.stop()
        if self.tray is not None:
            self.tray.stop()
        release_instance(self.mutex)  # let the new copy start right away
        try:
            updater.apply_and_restart(downloaded)
        except Exception as exc:
            log.exception("Could not apply the update")
            messagebox.showerror(APP_NAME, f"The update could not be installed: {exc}\n\n"
                                           "Wisp will close; start it again to keep using this version.",
                                 parent=self.root)
        self.root.destroy()

    def notify(self, message: str) -> None:
        if self.tray is not None and self.root.state() == "withdrawn":
            try:
                self.tray.notify(message, APP_NAME)
            except Exception:
                pass

    # ------------------------------------------------------------------ window / tray

    def attach_tray(self) -> None:
        try:
            import pystray
        except ImportError:
            return
        menu = pystray.Menu(
            pystray.MenuItem("Show Wisp", lambda: self.root.after(0, self.show), default=True),
            pystray.MenuItem("End sessions", lambda: self.root.after(0, self.end_sessions)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Wisp", lambda: self.root.after(0, self.quit)),
        )
        self.tray = pystray.Icon("wisp", make_icon(64), "Wisp", menu)
        self.tray.run_detached()

    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide(self) -> None:
        if self.tray is None:
            self.quit()
            return
        self.root.withdraw()
        if not self.hidden_notice_shown:
            self.hidden_notice_shown = True
            self.notify("Wisp is still running. Right-click the tray icon to quit.")

    def quit(self) -> None:
        if self.sessions and not messagebox.askyesno(
                APP_NAME, "Someone is connected. End the session and quit Wisp?", parent=self.root):
            return
        self.worker.stop()
        if self.tray is not None:
            self.tray.stop()
        self.root.destroy()


def main() -> None:
    setup_logging()
    for arg in sys.argv[1:]:
        if arg.startswith("--wait="):
            try:
                updater.wait_for_process(int(arg[7:]))
            except ValueError:
                pass
    updated = "--updated" in sys.argv[1:]
    updater.clean_up(UPDATE_DIR)
    log.info("Wisp %s starting%s", __version__, " after an update" if updated else "")

    mutex = single_instance()
    if mutex is None:
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo(APP_NAME, "Wisp is already running. Look for its icon in the system tray.")
        return

    config = load_config()
    args = argparse.Namespace(
        server=config.get("server") or DEFAULT_SERVER,
        password=None,
        view_only=bool(config.get("view_only", False)),
        monitor=int(config.get("monitor", 1)),
        fps=int(config.get("fps", 30)),
        max_width=int(config.get("max_width", 1920)),
    )
    tune_encoders(int(float(config.get("max_bitrate", 8)) * 1_000_000))

    events: queue.Queue = queue.Queue()
    try:
        worker = AgentThread(args, events)
    except (SystemExit, Exception) as exc:  # e.g. the screen cannot be captured
        log.exception("Cannot start the agent")
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(APP_NAME, f"Wisp cannot start: {exc}")
        return

    root = tk.Tk()
    window = WispWindow(root, worker, events, mutex)
    worker.start()
    window.attach_tray()
    if updated:
        root.after(1500, lambda: window.tray and window.tray.notify(f"Wisp was updated to {__version__}.",
                                                                    APP_NAME))
    if "--update" in sys.argv[1:]:
        # Unattended update: check now and install a newer version without asking.
        window.install_when_found = True
        root.after(2000, lambda: window.check_for_updates(user=True))
    else:
        window.schedule_auto_check()
    root.mainloop()


if __name__ == "__main__":
    main()
