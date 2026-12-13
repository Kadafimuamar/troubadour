"""Attended node session. Tk runs on the foreground thread."""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk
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
        ttk.Label(box, textvariable=self.status).pack(anchor="w", pady=12)
        actions = ttk.Frame(box)
        actions.pack(fill="x")
        self.toggle = ttk.Button(actions, text="Pause", command=self.pause)
        self.toggle.pack(side="left")
        self.end = ttk.Button(actions, text="Stop node", command=self.stop)
        self.end.pack(side="right")
        root.protocol("WM_DELETE_WINDOW", self.stop)
        daemon.screen_notice = self.notice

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


def run_panel(daemon):
    root = tk.Tk()
    panel = SessionPanel(root, daemon)

    def run():
        try:
            daemon.run_forever()
        finally:
            if not panel.stopped:
                root.after(0, panel.stop)

    root.after_idle(threading.Thread(target=run, daemon=True).start)
    try:
        root.mainloop()
    finally:
        daemon.stop()
