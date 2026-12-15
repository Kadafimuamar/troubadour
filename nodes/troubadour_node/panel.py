"""Attended node session. Tk runs on the foreground thread."""
from __future__ import annotations

import os
import sys
import threading
import tkinter as tk
from tkinter import ttk, messagebox
from urllib.parse import urlsplit


class SessionPanel:
    def __init__(self, root, daemon):
        self.root = root
        self.daemon = daemon
        self.paused = False
        self.stopped = False
        root.title("Troubadour • Local session")
        root.attributes("-topmost", True)
        root.resizable(False, False)
        box = ttk.Frame(root, padding=18)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text=daemon.name, font="TkHeadingFont").pack(anchor="w")
        ttk.Label(box, text=urlsplit(daemon.server_url).hostname).pack(anchor="w")
        self.status = tk.StringVar(value="Waiting for a screen request")
        # Keep this window stationary across the observation and its action.
        status_box = ttk.Frame(box)
        status_box.pack(anchor="w", pady=12)
        for message in ("Waiting for a screen request", "Last request: share a screenshot",
                        "Last request: screen input", "Paused on this device"):
            size = ttk.Label(status_box, text=message)
            status_box.columnconfigure(0, minsize=max(size.winfo_reqwidth(),
                                       status_box.columnconfigure(0)["minsize"]))
            size.destroy()
        ttk.Label(status_box, textvariable=self.status).grid(row=0, column=0, sticky="w")
        actions = ttk.Frame(box)
        actions.pack(fill="x")
        self.toggle = ttk.Button(actions, text="Pause", command=self.pause)
        self.toggle.pack(side="left")
        self.end = ttk.Button(actions, text="Stop node", command=self.stop)
        self.end.pack(side="right")
        root.protocol("WM_DELETE_WINDOW", self.stop)
        daemon.screen_notice = self.notice
        if sys.platform == "darwin":
            from . import macos
            from .attended import Attended
            daemon.attended = Attended(self.confirm, macos)
        elif sys.platform == "win32":
            from . import windows
            from .attended import Attended
            daemon.attended = Attended(self.confirm, windows)
        elif sys.platform.startswith("linux") and os.getenv("WAYLAND_DISPLAY"):
            from .wayland import AttendedWayland
            daemon.attended = AttendedWayland(self.confirm)
        elif sys.platform.startswith("linux"):
            from .x11 import AttendedX11
            daemon.attended = AttendedX11(self.confirm)

    def confirm(self, display, params):
        request = "Share a screenshot"
        if params is not None:
            request = (f"Click at ({params['x']}, {params['y']})" if params["action"] == "click"
                       else f"Type {params['text']!r} into the focused window")
            request += " and share the resulting screenshot"
        return messagebox.askyesno(
            "Troubadour • One request",
            f"{urlsplit(self.daemon.server_url).hostname}\n{request} on {display} "
            "with the configured model provider?", default="no", parent=self.root)


    def notice(self, method):
        # Tk synchronizes calls from the RPC worker with its event loop.
        # A closed or minimized panel never grants a screen request.
        if self.stopped or self.paused or not self.root.winfo_viewable():
            return False
        self.status.set("Last request: share a screenshot" if method == "desktop.screenshot" else "Last request: screen input")
        return not self.paused and not self.stopped

    def pause(self):
        self.paused = not self.paused
        if self.paused:
            self.status.set("Paused on this device")
            self.toggle.configure(text="Resume")
            self.daemon.trigger_local_interrupt()
        else:
            self.daemon.resume_local()
            self.status.set("Waiting for a screen request")
            self.toggle.configure(text="Pause")

    def stop(self):
        if self.stopped:
            return
        self.stopped = True
        self.daemon.stop()
        self.root.destroy()


def _panel_poll_ms() -> int:
    """Return a positive Tk polling cadence so an idle panel wakes for SIGTERM without spinning."""
    try:
        ms = int(tk._tkinter.getbusywaitinterval())
    except (AttributeError, TypeError, ValueError):
        ms = 20
    return ms if ms > 0 else 20


def run_panel(daemon):
    root = tk.Tk()
    panel = SessionPanel(root, daemon)

    worker = threading.Thread(target=daemon.run_forever, daemon=True)
    poll_ms = _panel_poll_ms()

    def observe_worker():
        # An idle native Tk loop can otherwise postpone Python's SIGTERM
        # handler indefinitely. Use a positive Tk polling cadence and
        # keep window teardown on its owning thread.
        if daemon.stop_event.is_set() or not worker.is_alive():
            panel.stop()
        else:
            root.after(poll_ms, observe_worker)

    def start():
        worker.start()
        observe_worker()

    root.after_idle(start)
    try:
        root.mainloop()
    finally:
        daemon.stop()
