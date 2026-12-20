"""Project member navigation, file actions and build inventory."""
import os
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox, ttk
from studio_modules import NewModule


class Explorer(ttk.Frame):
    def __init__(self, app, parent):
        super().__init__(parent)
        self.app = app
        self.tree = tree = ttk.Treeview(self, show='tree', selectmode='browse', height=10)
        tree.column('#0', width=185, minwidth=160)
        bar = ttk.Scrollbar(self, command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        bar.pack(side='right', fill='y')
        tree.pack(fill='both', expand=True)
        tree.bind('<<TreeviewSelect>>', self.activate)
        tree.bind('<Return>', self.activate)
        tree.bind('<Button-3>', self.context)
        if sys.platform == 'darwin':
            tree.bind('<Control-Button-1>', self.context)
        self.items = {}

    def refresh(self):
        app, tree = self.app, self.tree
        state = {node: tree.item(node, 'open') for node in tree.get_children()}
        tree.delete(*tree.get_children())
        self.items.clear()
        if not app.session or not app.session.project:
            return
        for group, label in [('sources', 'Source files'), ('headers', 'Header files'),
                             ('libraries', 'Libraries'), ('outputs', 'Build outputs'),
                             ('other', 'Other open files')]:
            tree.insert('', 'end', group, text=label,
                        open=state.get(group, group not in ('libraries', 'outputs')))
        for index, buf in enumerate(app.rows):
            group = 'other'
            if buf in app.session.buffers:
                group = 'headers' if buf.path.suffix == '.h' else 'sources'
            self.items[buf] = tree.insert(group, 'end', 'file'+str(index), text=app.titles[buf])
        tree.insert('', 'end', 'manifest', text=app.session.path.name)
        self.inventory()
        self.labels()

    def inventory(self):
        session, tree = self.app.session, self.tree
        if not session or not session.project or not tree.exists('libraries'):
            return
        for group in ('libraries', 'outputs'):
            tree.delete(*tree.get_children(group))
        for name in session.plan.libraries:
            tree.insert('libraries', 'end', text=name)
        stem = session.path.parent/session.plan.output
        dest = stem.parent/session.plan.build_type
        for ext in ('.cvm', '.cvmd', '.cvm.json'):
            path = dest/(stem.name+ext)
            if path.is_file():
                tree.insert('outputs', 'end', text=path.name)

    def labels(self):
        for buf, item in self.items.items():
            title = self.app.titles[buf] + (' *' if buf.dirty else '')
            if self.tree.item(item, 'text') != title:
                self.tree.item(item, text=title)

    def select(self, buf):
        if buf in self.items:
            item = self.items[buf]
            if self.tree.selection() != (item,):
                self.tree.selection_set(item)
            self.tree.focus(item)
            self.tree.see(item)

    def activate(self, event):
        selected = self.tree.selection()
        if selected == ('manifest',):
            if event.type == tk.EventType.KeyPress:
                self.app.preferences()
            return
        for buf, item in self.items.items():
            if selected == (item,):
                app = self.app
                if not app.editors or app.editors[app.tabs.index('current')].buf is not buf:
                    app.show_document(buf)
                return

    def context(self, event):
        app = self.app
        node = self.tree.identify_row(event.y)
        buf = next((b for b, item in self.items.items() if item == node), None)
        menu = tk.Menu(self, tearoff=False)
        if buf:
            app.show_document(buf)
            menu.add_command(label='Open', command=lambda: app.show_document(buf))
            if not app.job:
                if buf in app.session.buffers:
                    menu.add_command(label='Rename…', command=lambda: app.manage('rename'))
                    if buf.path != app.session.plan.sources[0]:
                        menu.add_command(label='Remove from project', command=lambda: app.manage('remove'))
                else:
                    menu.add_command(label='Add current file', command=lambda: app.manage('current'))
            if not buf.untitled:
                menu.add_command(label='Open containing folder', command=lambda: self.folder(buf.path.parent))
                menu.add_command(label='File properties', command=lambda: self.properties(buf))
            menu.add_separator()
        if not app.job:
            for kind in ('C source', 'C header', 'Source and header'):
                menu.add_command(label='New ' + kind, command=lambda k=kind: NewModule(app, k))
            menu.add_command(label='Add existing file…', command=lambda: app.manage('add'))
            menu.add_command(label='Project settings…', command=app.preferences)
        menu.add_command(label='Open project folder', command=lambda: self.folder(app.session.path.parent))
        menu.bind('<Unmap>', lambda e: self.after_idle(menu.destroy))
        menu.tk_popup(event.x_root, event.y_root)
        return 'break'

    def properties(self, buf):
        membership = 'Project member' if buf in self.app.session.buffers else 'Outside build'
        messagebox.showinfo('File properties', '%s\n%s\n%d bytes in editor%s' % (
            buf.path, membership, len(buf.text.encode()), ' (edited)' if buf.dirty else ''),
            parent=self.app.root)

    def folder(self, path):
        try:
            if sys.platform == 'win32':
                os.startfile(str(path))
            else:
                subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', str(path)])
        except OSError as error:
            messagebox.showerror('Open folder', str(error), parent=self.app.root)
