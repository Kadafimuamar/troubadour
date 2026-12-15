"""Run under a disposable Xvfb display with Tk installed. No actual screen access."""
from pathlib import Path
import sys
import threading
import tkinter as tk
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "nodes"))
from troubadour_node.client import NodeDaemon
from troubadour_node.panel import SessionPanel

daemon = NodeDaemon("https://node.example.test", name="Test device", keystore=Mock())
ws = daemon._ws = Mock()
root = tk.Tk()
panel = SessionPanel(root, daemon)
root.update()
assert panel.notice("desktop.screenshot")
assert "screenshot" in panel.status.get()
root.update()
geometry = root.winfo_geometry()
assert panel.notice("desktop.input")
root.update()
assert root.winfo_geometry() == geometry
print("PASS panel bounds stable between observation and input")
root.withdraw()
root.update()
assert not panel.notice("desktop.input")
root.deiconify()
root.update()
print("PASS visible request and hidden panel rejection")
event = daemon._cancels["active"] = threading.Event()
panel.toggle.invoke()
assert event.is_set() and daemon._paused
assert not panel.notice("desktop.screenshot")
ws.send_json.assert_called_with({"type": "user_interrupt", "reason": "interrupted by local user"})
daemon._paused = False
assert daemon._paused
daemon._paused = True
panel.toggle.invoke()
assert daemon._paused
ws.send_json.assert_called_with({"type": "user_resume"})
print("PASS local and owner pauses remain independent, active work cancelled")
daemon._paused = False
assert not daemon._paused
daemon._permissions = {"desktop": True}


def capture(*args, **kwargs):
    daemon._permissions["desktop"] = False
    return {"image_b64": "synthetic"}


daemon.attended = None  # Exercise the legacy capture path even on X11.
with patch("troubadour_node.client.execute_rpc", side_effect=capture) as rpc:
    daemon._run_rpc_worker(ws, "test", "desktop.screenshot", {}, {"desktop": True})
rpc.assert_called_once()
reply = ws.send_json.call_args.args[0]
assert reply["ok"] is False and "result" not in reply and "synthetic" not in str(reply)
print("PASS permission removal discards local result")
panel.end.invoke()
assert daemon.stop_event.is_set()
ws.close.assert_called_once()
print("PASS local stop closes transport")

# The native Tk loop must also let Python handle termination while no
# mouse, keyboard or network event is arriving. Sized explicitly for Python +
# Tk startup, a 200 ms idle CPU sample, and SIGTERM drain (independent of
# WebSocket transport defaults; an unpatched idle panel hangs past 15 s).
IDLE_PANEL_TIMEOUT_S = 30.0
if sys.platform.startswith("linux"):
    import subprocess
    subprocess.run([sys.executable, str(Path(__file__).with_name("idle_panel.py"))],
                   check=True, timeout=IDLE_PANEL_TIMEOUT_S)
    print("PASS idle panel responds to SIGTERM and stops its worker")
