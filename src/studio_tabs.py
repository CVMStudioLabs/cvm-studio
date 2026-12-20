"""Document tab close buttons, context actions and deferred path tips."""
import sys
import tkinter as tk
from tkinter import ttk


def install(app):
    tabs = app.tabs
    style = ttk.Style(tabs)
    if 'documentclose' not in style.element_names():
        icon = app.root.close_icon = tk.PhotoImage(master=app.root, width=14, height=12)
        for i in range(2, 10):
            for x in (i+1, 12-i):
                icon.put('#586576', to=(x, i, x+2, i+1))
        style.element_create('documentclose', 'image', icon)
        style.layout('Documents.TNotebook.Tab', [
            ('Notebook.tab', {'sticky': 'nswe', 'children': [
                ('Notebook.padding', {'sticky': 'nswe', 'children': [
                    ('Notebook.label', {'side': 'left'}),
                    ('documentclose', {'side': 'left', 'sticky': ''})]})]})])
    tabs.configure(style='TNotebook')
    popup = tk.Menu(tabs, tearoff=False)
    for name, fn in [('Save', app.save_file), ('Save as…', app.save_as),
                     ('Close', app.close_files), ('Close others', lambda: app.close_files('others')),
                     ('Close all', lambda: app.close_files('all'))]:
        if name == 'Close':
            popup.add_separator()
        popup.add_command(label=name, command=fn)

    def index(event):
        try:
            return tabs.index('@%d,%d' % (event.x, event.y)) if app.editors else None
        except tk.TclError:
            return None

    tip = tk.Toplevel(tabs)
    tip.withdraw()
    tip.overrideredirect(True)
    label = ttk.Label(tip, padding=5, relief='solid')
    label.pack()
    timer = None

    def hide(event=None):
        nonlocal timer
        if timer:
            tabs.after_cancel(timer)
            timer = None
        tip.withdraw()

    def hover(event):
        nonlocal timer
        hide()
        i = index(event)
        if i is not None:
            buf = app.editors[i].buf

            def show():
                if buf in app.session.documents:
                    label.configure(text=buf.path.name if buf.untitled else str(buf.path))
                    tip.geometry('+%d+%d' % (event.x_root+12, event.y_root+18))
                    tip.deiconify()
            timer = tabs.after(500, show)

    def click(event, action):
        hide()
        i = index(event)
        if i is None or app.job:
            return
        if action == 'left' and tabs.identify(event.x, event.y) != 'documentclose':
            return
        tabs.select(i)
        if action == 'menu':
            popup.tk_popup(event.x_root, event.y_root)
        else:
            app.close_files()
        return 'break'

    tabs.bind('<Motion>', hover)
    tabs.bind('<Leave>', hide)
    tabs.bind('<Button-1>', lambda e: click(e, 'left'))
    tabs.bind('<Button-2>', lambda e: click(e, 'middle'))
    tabs.bind('<Button-3>', lambda e: click(e, 'menu'))
    if sys.platform == 'darwin':
        tabs.bind('<Control-Button-1>', lambda e: click(e, 'menu'))
