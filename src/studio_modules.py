"""Project file creation and data-only templates for ANSI C modules."""
import re
import tkinter as tk
from tkinter import messagebox, ttk
from cvmproject import user_directory, require, SOURCES


def module_files(name, kind, comments, guards):
    """Render all files before writing either member of a pair."""
    stem = re.sub(r'\.[ch]$', '', name.strip())
    require(re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', stem), 'Start with a letter and use letters, digits, - or _.')
    guard = stem.upper().replace('-', '_') + '_H'
    if kind == 'BASIC source':
        require('.bas' in SOURCES and re.fullmatch(r'[a-zA-Z][A-Za-z0-9_]*', stem),
                'Choose a BASIC function name with letters, numbers and underscores')
        return {stem+'.bas': 'FUNCTION '+stem+'()\n    RETURN 0\nEND FUNCTION\n'}
    files = {}
    for suffix in {'C source': ['c'], 'C header': ['h'], 'Source and header': ['h', 'c'],
                   'Text file': ['txt']}[kind]:
        filename = stem + '.' + suffix
        if suffix == 'txt':
            files[filename] = ''
            continue
        defaults = {
            'comment': '/** @file $file\n *  @brief $module module.\n */\n',
            'source': '$comment$include',
            'header': '$comment$begin\n$end'
        }

        def template(key):
            path = user_directory()/('module-' + key + '.txt')
            return path.read_text(encoding='utf-8') if path.is_file() else defaults[key]

        text = template('header' if suffix == 'h' else 'source')
        text = text.replace('$comment', template('comment') if comments else '')
        text = text.replace('$include', '#include "$module.h"\n' if kind == 'Source and header' else '')
        text = text.replace('$begin', '#ifndef $guard\n#define $guard\n' if guards else '')
        text = text.replace('$end', '#endif /* $guard */\n' if guards else '')
        files[filename] = text.replace('$file', filename).replace('$module', stem).replace('$guard', guard)
    return files


class NewModule(tk.Toplevel):
    def __init__(self, app, kind='C source'):
        super().__init__(app.root)
        self.title('New file')
        self.transient(app.root)
        self.app = app
        self.name = tk.StringVar()
        self.kind = tk.StringVar(value=kind)
        self.member = tk.BooleanVar(value=True)
        self.comments = tk.BooleanVar(value=True)
        self.guards = tk.BooleanVar(value=True)
        form = ttk.Frame(self, padding=16)
        form.pack()
        ttk.Label(form, text='File name without extension').pack(anchor='w')
        entry = ttk.Entry(form, width=40, textvariable=self.name)
        entry.pack(fill='x', pady=6)
        ttk.Combobox(form, state='readonly', textvariable=self.kind,
                     values=('C source', 'C header', 'Source and header', 'Text file') +
                     (('BASIC source',) if '.bas' in SOURCES else ())).pack(fill='x')
        self.options = []
        for label, var in [('Add to current project', self.member),
                           ('Generate Doxygen comments', self.comments),
                           ('Generate header guards', self.guards)]:
            box = ttk.Checkbutton(form, text=label, variable=var)
            box.pack(anchor='w', pady=4)
            self.options.append(box)
        self.kind.trace_add('write', self.adjust)
        self.adjust()
        ttk.Button(form, text='Create', command=self.create).pack(side='right')
        ttk.Button(form, text='Cancel', command=self.destroy).pack(side='right', padx=6)
        self.bind('<Return>', lambda event: self.create())
        self.bind('<Escape>', lambda event: self.destroy())
        self.grab_set()
        entry.focus_set()

    def adjust(self, *args):
        text = self.kind.get() == 'Text file'
        self.member.set(not text)
        for index, box in enumerate(self.options):
            disabled = text or (index > 0 and self.kind.get() == 'BASIC source') or (index == 2 and self.kind.get() == 'C source')
            box.configure(state='disabled' if disabled else 'normal')

    def create(self):
        app = self.app
        if app.job:
            return
        try:
            files = module_files(self.name.get(), self.kind.get(), self.comments.get(), self.guards.get())
            app.session.create_files(files, self.member.get())
        except (ValueError, OSError, TypeError) as error:
            messagebox.showerror('New file', str(error), parent=self)
            return
        self.destroy()
        app.refresh_files()
        app.reset()
        app.show_document(app.session.documents[app.session.active])
        app.status.set(('Added to project: ' if self.member.get() else 'Created outside build: ')
                       + ', '.join(files))
