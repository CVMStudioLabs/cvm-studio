"""Keep the selected output tab while the standalone client drives an SDK."""
import os
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk

os.environ['CVM_SDK_ROOT'] = str(Path(sys.argv[1]).resolve())
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
from studio_desktop import Desktop
from studio_session import create
from studio_settings import load_theme


def wait(condition):
    deadline = time.monotonic() + 15
    while not condition():
        root.update()
        if time.monotonic() > deadline:
            raise AssertionError(app.status.get())
        time.sleep(0.01)
    root.update()


with tempfile.TemporaryDirectory() as tmp:
    os.environ.update(HOME=tmp, USERPROFILE=tmp, APPDATA=tmp)
    root = tk.Tk()
    app = Desktop(root, load_theme())
    app.load(create('desktop', Path(tmp)/'example'))
    root.update()
    app.start('debug')
    wait(lambda: app.ready)
    assert app.logs.select() == str(app.views['Debugger'])
    app.show_output(app.views['Console'])
    root.update()
    for button in ('Next', 'Continue'):
        app.buttons[button].invoke()
        wait(lambda: app.ready)
        assert app.logs.select() == str(app.views['Console']), button
    assert app.exit_status == 0
    app.stop()
    wait(lambda: not app.job)
    root.destroy()
