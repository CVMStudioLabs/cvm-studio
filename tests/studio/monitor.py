"""Exercise hosted deployment and optional USB loopback against a real SDK."""
import os
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
from unittest.mock import patch

os.environ['CVM_SDK_ROOT'] = str(Path(sys.argv[1]).resolve())
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
from studio_desktop import Desktop
from studio_session import create


def wait(condition):
    deadline = time.monotonic() + 12
    while not condition():
        root.update()
        time.sleep(.01)
        assert time.monotonic() < deadline, (panel.state_text.get(), app.status.get(), output())


def output():
    return panel.console.get("1.0", "end")


def press(label):
    panel.buttons[label].invoke()
    wait(lambda: not panel.busy and not app.job)


with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, HOME=home, APPDATA=home,
                                                       USERPROFILE=home):
    root = tk.Tk()
    root.report_callback_exception = lambda typ, exc, tb: sys.exit(str(exc))
    app = Desktop(root)
    app.load(create("thermometer", Path(home) / "Demo"))
    root.update()
    app.menus["Build"].invoke("Hosted monitor…")
    panel = app.monitor
    wait(lambda: not panel.busy)
    assert panel.oled == 0x3d and "MON1" in output(), output()
    panel.name.set("demo")
    press("Build & run")
    wait(lambda: "halted" in panel.state_text.get())
    assert "result=0 " in panel.state_text.get() and "25 C" in output(), output()
    press("Verify")
    press("Debug")
    assert "paused" in panel.state_text.get()
    press("Step")
    press("Regs")
    assert "depth=0" in output()
    press("Stop")
    panel.name.set("second")
    press("Build & debug")
    assert "paused" in panel.state_text.get(), output()
    press("Stop")
    assert "second" in panel.slots.get()
    panel.destroy()
    if len(sys.argv) > 2:
        import pty
        import subprocess
        import tty
        master, slave = pty.openpty()
        tty.setraw(slave)
        peer = subprocess.Popen([sys.argv[2]], stdin=master, stdout=master)
        try:
            with patch("studio_monitor.simpledialog.askstring", return_value=None):
                app.menus["Build"].invoke("Pico 2 USB monitor…")
                assert not app.monitor.winfo_exists()
            with patch("studio_monitor.simpledialog.askstring", return_value=os.ttyname(slave)):
                app.menus["Build"].invoke("Pico 2 USB monitor…")
            panel = app.monitor
            wait(lambda: not panel.busy)
            assert "Cortex-M33" in output() and panel.ram.get(), output()
            press("Build & run")
            wait(lambda: "halted" in panel.state_text.get())
            assert "25 C" in output() and "No applications" in panel.slots.get()
            panel.ram.set(False)
            panel.name.set("demo")
            press("Build & debug")
            assert "paused" in panel.state_text.get() and "demo" in panel.slots.get()
            press("Stop")
            panel.destroy()
        finally:
            peer.terminate()
            peer.wait()
            os.close(master)
            os.close(slave)
    root.destroy()
