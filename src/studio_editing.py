"""Editor commands, project search and private crash recovery."""
import difflib
import json
import hashlib
import os
from pathlib import Path
import re
import tempfile
import tkinter as tk
import studio_workspace as workspace
from tkinter import messagebox, ttk

from studio_session import Buffer, recovery_path


def replace(text, start, end, value):
    text.edit_separator()
    text.replace(start, end, value)
    text.edit_separator()


def transform(app, mode):
    if app.job or not app.editors:
        return
    e = app.editors[app.tabs.index('current')]
    t = e.text
    if mode in ('LF', 'CRLF'):
        e.buf.eol = '\n' if mode == 'LF' else '\r\n'
        app.labels()
        return
    first, last = 'insert', 'insert'
    if t.tag_ranges('sel'):
        first, last = 'sel.first', 'sel.last-1c'
    start, end = t.index(first+' linestart'), t.index(last+' lineend')
    if mode == 'trim':
        start, end = '1.0', 'end-1c'
    lines = t.get(start, end).split('\n')
    if mode == 'comment':
        remove = all(not s.strip() or s.strip().startswith('/* ') and s.strip().endswith(' */')
                     for s in lines)
        if not remove and any('*/' in s for s in lines):
            return app.status.set('Selection contains a comment terminator')
        lines = [(s.replace('/* ', '', 1).rsplit(' */',1)[0] if remove else '/* '+s+' */')
                 if s.strip() else s for s in lines]
    elif mode == 'trim':
        lines = [s.rstrip(' \t') for s in lines]
    elif mode == 'indent':
        lines = [e.unit+s for s in lines]
    else:
        lines = [re.sub(r'^(?:\t| {1,%d})' % app.prefs['indent'], '', s) for s in lines]
    # These operations preserve line count. Keep line anchors even when
    # Tk relocates every mark in the replaced range to its final character.
    replace(t, start, end, '\n'.join(lines))
    e.anchor_points()
    if mode != 'trim':
        t.tag_add('sel', start, '%d.end' % (int(start.split('.')[0])+len(lines)-1))


def cursor(editor):
    editor.app.position()
    t = editor.text
    for tag in ('pair', 'cursorline'):
        t.tag_remove(tag, '1.0', 'end')
    t.tag_add('cursorline', 'insert linestart', 'insert lineend+1c')
    pairs = '()[]{}'
    for pos in ('insert', 'insert-1c'):
        char = t.get(pos)
        if char and char in pairs and not set(t.tag_names(pos)).intersection(('comment','string')):
            break
    else:
        return
    i = pairs.index(char)
    other = pairs[i ^ 1]
    step = 1 if i%2 == 0 else -1
    where = t.index(pos)
    depth = 1
    while depth:
        where = t.search('[\\'+char+'\\'+other+']', where+'+1c' if step>0 else where,
                         'end' if step>0 else '1.0', regexp=True, backwards=step<0)
        if not where:
            return
        if not set(t.tag_names(where)).intersection(('comment','string')):
            depth += 1 if t.get(where) == char else -1
    for location in (where, pos):
        t.tag_add('pair', location)


class Search(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.title('Search and replace')
        self.transient(app.root)
        self.app = app
        self.query = tk.StringVar(self, app.search)
        self.value = tk.StringVar(self)
        self.scope = tk.BooleanVar(self, True)
        for name, var in [('Find', self.query), ('Replace with', self.value)]:
            ttk.Label(self,text=name).pack(anchor='w',padx=10)
            box = ttk.Entry(self,textvariable=var)
            box.pack(fill='x',padx=10,pady=4)
            if var is self.query:
                box.focus_set()
        bar = ttk.Frame(self)
        bar.pack(fill='x',padx=10)
        ttk.Checkbutton(bar,text='All open files',variable=self.scope).pack(side='left')
        for name, action in [('Find all',self.scan),('Replace',self.one),('Replace all',self.all)]:
            ttk.Button(bar,text=name,command=action).pack(side='left')
        self.results = tk.Listbox(self,width=65,height=13,exportselection=False)
        self.results.pack(fill='both',expand=True,padx=10,pady=10)
        self.results.bind('<<ListboxSelect>>',self.jump)
        self.bind('<Return>',lambda e:self.scan())
        self.bind('<Escape>',lambda e:self.destroy())
        self.matches = []
        self.grab_set()

    def scan(self):
        self.matches.clear()
        self.results.delete(0,'end')
        term = self.app.search = self.query.get()
        if not term:
            return
        for e in self.targets():
            for n,line in enumerate(e.text.get('1.0','end-1c').split('\n'),1):
                for m in re.finditer(re.escape(term),line):
                    self.matches.append((e,'%d.%d'%(n,m.start())))
                    self.results.insert('end','%s:%d  %s'%(e.buf.path.name,n,line.strip()[:120]))
                    if len(self.matches) >= 2000:
                        return

    def targets(self):
        if self.scope.get():
            return self.app.editors
        return [self.app.editors[self.app.tabs.index('current')]]

    def jump(self,event=None):
        if self.results.curselection():
            e,pos = self.matches[self.results.curselection()[0]]
            self.app.tabs.select(e.frame)
            e.text.mark_set('insert',pos)
            e.text.see(pos)
            e.text.tag_remove('sel','1.0','end')
            e.text.tag_add('sel',pos,pos+'+%dc'%len(self.app.search))

    def one(self):
        if self.results.curselection() and self.query.get()==self.app.search:
            e,pos = self.matches[self.results.curselection()[0]]
            replace(e.text,pos,pos+'+%dc'%len(self.app.search),self.value.get())
        self.scan()

    def all(self):
        term = self.query.get()
        if term and messagebox.askyesno('Replace all','Replace every match in the chosen scope?', parent=self):
            for e in self.targets():
                data = e.text.get('1.0','end-1c')
                if term in data:
                    replace(e.text,'1.0','end-1c',data.replace(term,self.value.get()))
                    e.anchor_points()
            self.scan()


def recovery_file(e):
    if e.buf in e.app.session.buffers:
        return recovery_path(e.app.session.local, e.buf.path)
    folder = workspace.user_directory()/'recovery'
    if e.buf.untitled:
        if not hasattr(e.buf, 'draft'):
            e.buf.draft = 'draft-' + os.urandom(16).hex() + '.json'
        return folder/e.buf.draft
    return recovery_path(folder/'settings.json', e.buf.path)


def checkpoint(app):
    if app.session and not app.job:
        for e in app.editors:
            path = recovery_file(e)
            if path.parent.is_symlink():
                continue
            try:
                if e.buf.dirty:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as out:
                        out.write(json.dumps(dict(
                            base=hashlib.sha256(e.buf.original).hexdigest(), suffix=e.buf.path.suffix,
                            text=e.buf.text, eol=e.buf.eol), ensure_ascii=False).encode())
                    os.replace(out.name,path)
                else:
                    path.unlink(missing_ok=True)
            except OSError:
                app.status.set('Could not save recovery copy')
    app.root.after(5000,lambda:checkpoint(app))


def recover_drafts(app):
    folder = workspace.user_directory()/'recovery'
    if folder.is_symlink():
        return
    for path in sorted(folder.glob('draft-*.json')):
        if path.is_file() and not path.is_symlink():
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                data = {}
            suffix = data.get('suffix') if isinstance(data, dict) else None
            if suffix not in ('.h', '.bas'):
                suffix = '.c'
            app.new_file(suffix, blank=True)
            e = app.editors[-1]
            e.buf.draft = path.name
            recover(app, [e])
            if not e.buf.dirty and not path.exists():
                app.close_files()


def recover(app, editors=None):
    for e in app.editors if editors is None else editors:
        path = recovery_file(e)
        if path.is_file() and not path.is_symlink() and not path.parent.is_symlink():
            try:
                text = path.read_text(encoding='utf-8')
                try:
                    record = json.loads(text)
                except ValueError:
                    record = None
                digest = hashlib.sha256(e.buf.original).hexdigest()
                if (not isinstance(record, dict) or record.get('base') != digest or
                        not isinstance(record.get('text'), str) or
                        record.get('eol') not in ('\n', '\r\n')):
                    # Preserve legacy and divergent copies for manual review.
                    archive = path.with_name('conflict-' + os.urandom(8).hex() + '-' + path.name)
                    path.rename(archive)
                    messagebox.showwarning('Recovery', 'Disk version differs or origin unknown. '
                                           'Saved recovery copy for comparison at ' + str(archive))
                    continue
                if ((record['text'], record['eol']) != (e.buf.text, e.buf.eol)
                        and messagebox.askyesno('Recovery','Restore edits to '+e.buf.path.name+'?')):
                    e.buf.eol = record['eol']
                    replace(e.text,'1.0','end-1c',record['text'])
                    e.buf.text = record['text']
                    app.labels()
                else:
                    path.unlink()
            except (OSError, UnicodeError):
                app.status.set('Cannot read recovery copy')


def discard(app, editors=None):
    for e in app.editors if editors is None else editors:
        path = recovery_file(e)
        if not path.parent.is_symlink():
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def reload_file(app):
    if app.job or not app.editors:
        return
    e = app.editors[app.tabs.index('current')]
    if e.buf.dirty and not messagebox.askyesno('Reload','Discard edits to '+e.buf.path.name+'?'):
        return
    try:
        fresh = Buffer(e.buf.path)
    except (OSError, UnicodeError) as error:
        return messagebox.showerror('Reload',str(error))
    e.buf.__dict__.update(vars(fresh))
    e.points.clear()
    e.anchor_points()
    replace(e.text,'1.0','end-1c',fresh.text)
    e.text.edit_reset()
    app.labels()


def compare_disk(app):
    """Resolve against the exact snapshot shown. Later writes still recheck it."""
    if app.job or not app.editors:
        return
    e = app.editors[app.tabs.index('current')]
    try:
        disk = Buffer(e.buf.path)
    except (OSError, UnicodeError) as error:
        return messagebox.showerror('Compare', str(error))
    view = tk.Toplevel(app.root)
    view.title('Compare with disk — ' + disk.path.name)
    view.transient(app.root)
    bar = ttk.Frame(view)
    bar.pack(side='bottom', fill='x')
    diff = tk.Text(view, width=80, height=24)
    diff.pack(fill='both', expand=True)
    lines = difflib.unified_diff(disk.text.splitlines(True), e.buf.text.splitlines(True),
                                 fromfile='Disk', tofile='Editor')
    diff.insert('end', ''.join(lines) or 'Text is identical')
    diff.configure(state='disabled')

    def keep():
        e.buf.original, e.buf.saved, e.buf.saved_eol = disk.original, disk.text, disk.eol
        app.labels()
        view.destroy()
        app.status.set('Editor retained. Save to overwrite the compared disk version.')

    ttk.Button(bar, text='Keep editor', command=keep).pack(side='left')
    ttk.Button(bar, text='Reload from disk',
               command=lambda: (view.destroy(), reload_file(app))).pack(side='left')
    ttk.Button(bar, text='Cancel', command=view.destroy).pack(side='right')
    view.grab_set()


class FindBar(ttk.Frame):
    """Modeless literal search in the selected editor."""
    def __init__(self, app):
        super().__init__(app.workbench, padding=3)
        self.app = app
        self.entry = ttk.Entry(self)
        self.entry.pack(side='left', fill='x', expand=True)
        self.case = tk.BooleanVar(self, True)
        ttk.Checkbutton(self, text='Match case', variable=self.case,
                        command=self.count).pack(side='left')
        self.total = tk.StringVar(self)
        ttk.Label(self, textvariable=self.total, width=15).pack(side='left')
        for label, fn in [('Previous', self.previous), ('Next', self.next), ('Close', self.close)]:
            ttk.Button(self, text=label, command=fn).pack(side='left')
        self.entry.bind('<KeyRelease>', self.count)
        self.entry.bind('<Return>', self.next)
        self.entry.bind('<Shift-Return>', self.previous)
        self.entry.bind('<Escape>', self.close)

    def show(self):
        self.pack(fill='x', before=self.app.layout)
        self.entry.delete(0, 'end')
        self.entry.insert(0, self.app.search)
        self.entry.selection_range(0, 'end')
        self.entry.focus_set()
        self.count()

    def close(self, event=None):
        self.pack_forget()
        if self.app.editors:
            self.app.editors[self.app.tabs.index('current')].text.focus_set()
        return 'break'

    def next(self, event=None):
        return self.count(direction=1)

    def previous(self, event=None):
        return self.count(direction=-1)

    def count(self, event=None, direction=0):
        if not self.app.editors or not self.winfo_manager():
            return
        e = self.app.editors[self.app.tabs.index('current')]
        t = e.text
        term = self.app.search = self.entry.get()
        flags = ['-all', '-exact']
        if not self.case.get():
            flags.append('-nocase')
        hits = t.tk.call(t._w, 'search', *flags, '--', term, '1.0', 'end-1c') if term else ()
        self.total.set('%d matches' % len(hits))
        if direction and hits:
            if direction > 0:
                index = next((i for i, p in enumerate(hits) if t.compare(p, '>', 'insert')), 0)
            else:
                index = next((i for i in reversed(range(len(hits)))
                              if t.compare(hits[i], '<', 'insert')), len(hits)-1)
            pos = hits[index]
            t.mark_set('insert', pos)
            t.tag_remove('sel', '1.0', 'end')
            t.tag_add('sel', pos, '%s+%dc' % (pos, len(term)))
            t.see(pos)
            self.app.position()
        return 'break'
