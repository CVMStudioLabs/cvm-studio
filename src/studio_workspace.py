"""Machine preferences and disposable per-project editor state."""
import hashlib
import json
from pathlib import Path
import re
import tkinter as tk
from tkinter import filedialog, font, messagebox, ttk

from cvmproject import SDK, user_directory
from studio_session import save_json
from studio_settings import load_theme

KEYS = {'Run': 'F5', 'Debug': 'F6', 'Build': 'F7', 'Next error': 'F8',
        'Next': 'F10', 'Step': 'F11', 'Stop': 'Escape'}
TEMPLATES = ('Minimal main', 'Empty file', 'Hello World', 'Custom')
DEFAULTS = dict(template='Hello World', family='', size=0, palette='Personal', indent=2, tabs=False,
                startup='Welcome', keys=KEYS, project_directory='~/CVM')


def read_state(path):
    try:
        if path.stat().st_size <= 16384:
            value = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(value, dict):
                return value
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def preferences():
    data = {**DEFAULTS, **read_state(user_directory()/'preferences.json')}
    if data.pop('reopen', False) is True:
        data['startup'] = 'Restore workspace'
    return data if valid_preferences(data) else DEFAULTS.copy()


def project_directory(name):
    """Expand the machine-local parent shared by new projects and examples."""
    if not isinstance(name, str) or not name.strip() or '\0' in name:
        raise ValueError('Choose a project folder.')
    path = Path(name)
    if path.parts and path.parts[0] == '~':
        path = Path.home().joinpath(*path.parts[1:])
    if not path.is_absolute():
        raise ValueError('Use an absolute path or start with ~/ followed by a folder name.')
    return path


def check_example_location(path):
    """Keep automatic working copies outside the bundled source tree."""
    originals = (SDK/'examples').resolve()
    destination = path.resolve()
    if destination == originals or originals in destination.parents:
        raise ValueError('Choose a project folder outside the bundled examples.')


def valid_preferences(data):
    if not isinstance(data, dict) or data.keys() != DEFAULTS.keys():
        return False
    try:
        project_directory(data['project_directory'])
    except ValueError:
        return False
    keys = data['keys']
    if (not isinstance(keys, dict) or keys.keys() != KEYS.keys() or
            not all(isinstance(k, str) and re.fullmatch(r'F(?:[2-9]|1[01])|Escape', k)
                    for k in keys.values()) or len(set(keys.values())) != len(KEYS) or
            not isinstance(data['family'], str) or data['palette'] not in ('Personal', 'Light', 'Dark')
            or type(data['size']) is not int or data['size'] not in (0, *range(8, 25))
            or type(data['indent']) is not int or not 1 <= data['indent'] <= 8
            or type(data['tabs']) is not bool or data['template'] not in TEMPLATES or data['startup'] not in ('Welcome', 'Empty document', 'Restore workspace')):
        return False
    return True


def personal_theme():
    palette = preferences()['palette']
    if palette == 'Personal':
        path = user_directory()/'theme.json'
        return load_theme(path if path.is_file() else None)
    return load_theme(SDK/'themes'/('%s.json' % palette.lower()))


def state_file(session):
    return session.local.with_name(session.local.name.replace('settings.json', 'workspace.json'))


def fingerprint(buf):
    return hashlib.sha256(buf.text.encode()).hexdigest()


def location(editor):
    return dict(cursor=editor.text.index('insert'), points=sorted(editor.points),
                digest=fingerprint(editor.buf))


def standalone_location(editor):
    settings = editor.buf.execution
    return dict(location(editor), mode=settings.mode, interactive=settings.interactive)


def remember(app):
    try:
        state = dict(app.window.snapshot(), panes=app.panes.choices, paths=list(map(str, app.paths)),
                     recent_files=list(map(str, app.file_paths)))
        if app.session:
            app.store_inputs()
            if app.session.project:
                state['project'] = str(app.session.path)
            state['open'] = [str(e.buf.path) for e in app.editors
                             if not e.buf.untitled and e.buf not in app.session.buffers]
            state['positions'] = {str(e.buf.path): standalone_location(e) for e in app.editors
                                  if not e.buf.untitled and e.buf not in app.session.buffers}
            if app.editors:
                state['selected'] = str(app.editors[app.tabs.index('current')].buf.path)
        save_json(user_directory()/'windows.json', state)
        if not app.session or not app.session.project or app.session.local.parent.is_symlink():
            return
        files = {}
        for e in app.editors:
            if e.buf not in app.session.buffers:
                continue
            name = e.buf.path.relative_to(app.session.path.parent).as_posix()
            files[name] = location(e)
        tabs = list(files)
        for buf in app.session.buffers:
            if buf.points and buf not in app.session.documents:
                files[app.session.title(buf)] = dict(points=sorted(buf.points), digest=fingerprint(buf))
        panels = {key: widget.winfo_width() if str(widget) in app.layout.panes() else 0
                  for key, widget in [('project', app.side), ('target', app.right)]}
        save_json(state_file(app.session), dict(panels=panels, tabs=tabs,
                  active=app.tabs.index('current') if app.editors else 0,
                  divider=app.center.sashpos(0) if app.visible(app.lower) else 0, files=files))
    except (OSError, ValueError, tk.TclError):
        app.status.set('Unable to write workspace state')


def paths(values):
    if not isinstance(values, list):
        return []
    return [Path(p) for p in values if isinstance(p, str) and '\0' not in p and Path(p).is_absolute()]


def restore_members(session):
    tabs = read_state(state_file(session)).get('tabs')
    if isinstance(tabs, list):
        members = {session.title(b): b for b in session.buffers}
        session.documents = [members.pop(k) for k in tabs if isinstance(k, str) and k in members]
        session.active = 0


def reopen(app):
    state = app.history
    projects = paths([state.get('project')]) if 'project' in state else (
        [] if 'open' in state else app.paths[:1])
    if projects and projects[0].is_file():
        app.load(projects[0])
    for path in paths(state.get('open')):
        if path.is_file():
            app.open_file(path)
    for i, e in enumerate(app.editors):
        positions = state.get('positions')
        if isinstance(positions, dict):
            row = positions.get(str(e.buf.path))
            restore_position(e, row)
            if (isinstance(row, dict) and row.get('digest') == fingerprint(e.buf)
                    and not app.session.project):
                if row.get('mode') in ('Debug', 'Release'):
                    e.buf.execution.mode = row['mode']
                e.buf.execution.interactive = row.get('interactive') is True
        if str(e.buf.path) == state.get('selected'):
            app.tabs.select(i)
    if app.editors and not app.session.project:
        app.last_source = None
        app.tab_changed(None)


def valid_points(buf, row):
    points = row.get('points')
    if not isinstance(points, list):
        return set()
    limit = buf.text.count('\n') + 1
    return {i for i in points if type(i) is int and 0 < i <= limit}


def restore_position(e, row):
    if not isinstance(row, dict) or row.get('digest') != fingerprint(e.buf):
        return
    cursor = row.get('cursor')
    if isinstance(cursor, str) and re.fullmatch(r'\d{1,8}\.\d{1,8}', cursor):
        e.text.mark_set('insert', cursor)
        e.text.see(cursor)
    if isinstance(row.get('points'), list):
        e.points = valid_points(e.buf, row)
        e.anchor_points()
        e.lines()


def restore(app):
    data = read_state(state_file(app.session))
    if isinstance(data.get('panels'), dict):
        app.restore_panels(data['panels'])
    if not isinstance(data.get('files'), dict):
        return
    for buf in app.session.buffers:
        if buf not in app.session.documents:
            row = data['files'].get(app.session.title(buf))
            if isinstance(row, dict) and row.get('digest') == fingerprint(buf):
                buf.points = valid_points(buf, row)
    for e in app.editors:
        row = data['files'].get(e.buf.path.relative_to(app.session.path.parent).as_posix())
        restore_position(e, row)
    n = data.get('active')
    if type(n) is int and 0 <= n < len(app.editors):
        app.tabs.select(n)
    pos = data.get('divider')
    if type(pos) is int and pos > 60 and app.visible(app.lower):
        app.center.sashpos(0, min(pos, max(90, app.center.winfo_height()-95)))


def fit_window(geometry, width, height):
    """Keep the saved size even when a previous monitor is unavailable."""
    match = re.fullmatch(r'([0-9]{3,5})x([0-9]{3,5})(?:([+-][0-9]{1,6})([+-][0-9]{1,6}))?',
                         str(geometry))
    if not match:
        return f'{min(1150, width-30)}x{min(750, height-80)}'
    w, h = map(int, match.group(1, 2))
    if w > width:
        w = width - 30
    if h > height:
        h = height - 80
    size = f'{max(850, w)}x{max(560, h)}'
    if match[3] and w >= 850 and h >= 560:
        x, y = map(int, match.group(3, 4))
        if 0 <= x <= width-w and 0 <= y <= height-h:
            return f'{size}+{x}+{y}'
    return size


class WindowSize:
    """Track the normal window separately from the maximized desktop."""
    def __init__(self, root, state):
        self.root = root
        self.x11 = root.tk.call('tk', 'windowingsystem') == 'x11'
        self.normal = fit_window(state.get('geometry'), root.winfo_screenwidth(),
                                 root.winfo_screenheight())
        self.maximized = state.get('maximized') is True
        root.minsize(850, 560)
        root.geometry(self.normal)
        self.pending = None
        root.bind('<Configure>', self.changed, add='+')
        root.bind('<Destroy>', self.cancel, add='+')
        if self.maximized:
            root.after_idle(self.maximize)

    def maximize(self):
        try:
            if self.x11:
                self.root.attributes('-zoomed', True)
            else:
                self.root.state('zoomed')
        except tk.TclError:
            self.maximized = False

    def cancel(self, event):
        if event.widget is self.root and self.pending is not None:
            self.root.after_cancel(self.pending)
            self.pending = None

    def changed(self, event):
        if event.widget is self.root:
            # X11 may deliver the new size before the maximized flag.
            self.cancel(event)
            self.pending = self.root.after(100, self.capture)

    def capture(self):
        self.pending = None
        self.snapshot()

    def snapshot(self):
        root = self.root
        if root.winfo_ismapped() and root.state() in ('normal', 'zoomed'):
            try:
                self.maximized = (bool(root.attributes('-zoomed')) if self.x11
                                  else root.state() == 'zoomed')
            except tk.TclError:
                self.maximized = False
            if not self.maximized and root.winfo_width() >= 850 and root.winfo_height() >= 560:
                self.normal = root.geometry()
        return dict(geometry=self.normal, maximized=self.maximized)


def recent_projects(state):
    paths = state.get('paths')
    return [Path(p) for p in paths[:10] if isinstance(p, str) and Path(p).is_absolute()] if isinstance(paths, list) else []


class Preferences(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.transient(app.root)
        self.title('Studio preferences')
        self.app = app
        pages = ttk.Notebook(self)
        pages.pack(fill='both', expand=True, padx=10, pady=10)
        self.values = {}
        for title, fields in [('Editor', [('family', 'Font', ['', *sorted(font.families())]),
                                          ('size', 'Size (0 uses theme)', [0, *range(8,25)]),
                                          ('palette', 'Theme', ['Personal', 'Light', 'Dark']),
                                          ('indent', 'Indent width', list(range(1,9))),
                                          ('template', 'New C files', TEMPLATES),
                                          ('startup', 'On startup', ['Welcome', 'Empty document', 'Restore workspace'])]),
                              ('Shortcuts', [(k,k, ['Escape', *['F%d'%i for i in range(2,12)]]) for k in KEYS])]:
            page = ttk.Frame(pages, padding=15)
            pages.add(page, text=title)
            for i, (name, label, options) in enumerate(fields):
                var = self.values[name] = tk.StringVar(self)
                ttk.Label(page, text=label).grid(row=i, column=0, sticky='w', padx=6)
                ttk.Combobox(page, textvariable=var, state='readonly', values=options,
                             width=27).grid(row=i, column=1, pady=5)
            if title == 'Editor':
                ttk.Label(page, text='Custom reads ' + str(user_directory()/'template.c'),
                          wraplength=390).grid(columnspan=2, sticky='w', pady=5)
                for key, label in [('tabs', 'Insert literal tabs')]:
                    var = self.values[key] = tk.BooleanVar(self)
                    ttk.Checkbutton(page, text=label, variable=var).grid(columnspan=2, sticky='w', pady=4)
        self.projects = projects = ttk.Frame(pages, padding=15)
        self.save_target = None
        pages.add(projects, text='Projects')
        ttk.Label(projects, text='Default folder for projects and example copies').pack(anchor='w')
        row = ttk.Frame(projects)
        row.pack(fill='x', pady=8)
        folder = self.values['project_directory'] = tk.StringVar(self)
        ttk.Button(row, text='Browse…', command=self.browse).pack(side='right', padx=4)
        ttk.Entry(row, textvariable=folder).pack(side='left', fill='x', expand=True)
        ttk.Label(projects, text='New projects start here. Examples use a subfolder per example.\n'
                  'Changing this folder leaves existing projects in place.').pack(anchor='w')
        self.fill(preferences())
        ttk.Label(self, text='Folder and template apply on Save. Restart for other changes.').pack()
        buttons = ttk.Frame(self, padding=10)
        buttons.pack(fill='x')
        for name, action in [('Import…', self.import_file), ('Export…', self.export_file),
                             ('Restore defaults', lambda: self.fill(DEFAULTS)), ('Cancel', self.destroy), ('Save', self.save)]:
            ttk.Button(buttons, text=name, command=action).pack(side='left', padx=4)
        self.grab_set()

    def browse(self):
        try:
            initial = project_directory(self.values['project_directory'].get())
        except ValueError:
            initial = Path.home()
        name = filedialog.askdirectory(parent=self, title='Default project folder',
                                       initialdir=initial if initial.is_dir() else Path.home())
        if name:
            self.values['project_directory'].set(name)

    def fill(self, data):
        for name, var in self.values.items():
            var.set(data['keys'][name] if name in KEYS else data[name])

    def import_file(self):
        name = filedialog.askopenfilename(parent=self, filetypes=[('Preferences', '*.json')])
        if name:
            data = read_state(Path(name))
            if 'reopen' in data:
                data['startup'] = 'Restore workspace' if data.pop('reopen') else 'Welcome'
            data.setdefault('template', TEMPLATES[0])
            # Portable preference files omit the local project path.
            data['project_directory'] = self.values['project_directory'].get()
            if valid_preferences(data):
                self.fill(data)
            else:
                messagebox.showerror('Preferences', 'Invalid preferences file', parent=self)

    def export_file(self):
        data = self.collect()
        if data:
            del data['project_directory']
            name = filedialog.asksaveasfilename(parent=self, defaultextension='.json')
            if name:
                try:
                    save_json(Path(name), data)
                except (ValueError, OSError) as error:
                    messagebox.showerror('Preferences', str(error), parent=self)

    def collect(self):
        data = {name: var.get() for name,var in self.values.items()}
        data['keys'] = {k:data.pop(k) for k in KEYS}
        if len(set(data['keys'].values())) != len(KEYS):
            messagebox.showerror('Preferences', 'Each shortcut must be unique.', parent=self)
            return None
        for key in ('size', 'indent'):
            data[key] = int(data[key])
        try:
            project_directory(data['project_directory'])
        except ValueError as error:
            messagebox.showerror('Preferences', str(error), parent=self)
            return None
        if valid_preferences(data):
            return data
        messagebox.showerror('Preferences', 'Check preference values.', parent=self)

    def save(self):
        data = self.collect()
        if not data:
            return
        try:
            folder = project_directory(data['project_directory'])
            check_example_location(folder)
            if folder.exists() and not folder.is_dir():
                raise ValueError('Choose a folder instead of a file.')
            if self.save_target:
                self.save_target()
            save_json(user_directory()/'preferences.json', data)
        except (OSError, RuntimeError, ValueError) as error:
            return messagebox.showerror('Preferences', str(error), parent=self)
        self.app.prefs['project_directory'] = data['project_directory']
        self.app.prefs['template'] = data['template']
        self.destroy()
