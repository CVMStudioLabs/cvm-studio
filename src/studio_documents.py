"""File commands shared by standalone and project workspaces."""
from cvmproject import SOURCE_FILTER
from pathlib import Path
import re
import tempfile
from cvmproject import read_settings, SOURCES
from tkinter import filedialog, messagebox

import studio_editing as editing
import studio_workspace as workspace
from studio_session import Buffer, Documents, SingleFile, local_includes, include_dirs

TYPES = [('Sources and headers', SOURCE_FILTER), ('All files', '*')]


def edited_includes(context, documents):
    """Project members already save on build. Prompt for other dependencies."""
    pending = {b.path: b for b in documents
               if b.dirty and not b.untitled and b not in context.buffers}
    if not pending:
        return []
    edits = {b.path: b.text for b in documents if not b.untitled}
    found = {}
    for source in context.buffers:
        if source.path in context.plan.sources:
            for path, _ in local_includes(source.path, source.text, edits,
                                          directories=include_dirs(context.plan)):
                if path in pending:
                    found[path] = pending[path]
    return list(found.values())


class FileCommands:
    def document_titles(self):
        """Use the shortest unique path suffix without exposing scratch directories."""
        titles = {}
        for buf in self.rows:
            title = self.session.title(buf)
            if not buf.untitled and buf not in self.session.buffers:
                parts = buf.path.parts
                others = [b.path.parts for b in self.rows if b is not buf and b.path.name == buf.path.name]
                depth = 1
                while depth < len(parts) and any(p[-depth:] == parts[-depth:] for p in others):
                    depth += 1
                title = Path(*parts[-depth:]).as_posix()
            titles[buf] = title
        return titles

    def update_title(self):
        if self.editors and self.tabs.select():
            buf = self.editors[self.tabs.index('current')].buf
            title = self.titles[buf] + (' *' if buf.dirty else '')
            self.root.title('CVM Studio — ' + self.project.get() + ' — ' + title)

    def ensure_workspace(self):
        if not self.session:
            self.session = Documents()
            self.project.set('Standalone files')
        if not hasattr(self, 'scratch'):
            self.scratch = tempfile.TemporaryDirectory(prefix='studio-files-')
            self.serial = 0

    def single_file(self, buf):
        if buf.path.suffix not in SOURCES:
            self.status.set('Select a source file to build')
            return
        self.ensure_workspace()
        try:
            path = workspace.user_directory()/'settings.json'
            options = read_settings(path) if path.is_file() else {}
            mode = buf.execution.mode or options.get('build_type', 'Debug')
            return SingleFile(buf, Path(self.scratch.name).resolve(), mode, options)
        except (ValueError, OSError, TypeError, AttributeError) as error:
            self.status.set('Cannot prepare file: ' + str(error))

    def save_includes(self, context):
        dirty = edited_includes(context, self.session.documents)
        if not dirty:
            return True
        names = '\n'.join(str(b.path) for b in dirty)
        if not messagebox.askokcancel('Save included files',
                'Save these edited includes before building? Cancel stops the build.\n\n' + names,
                parent=self.root):
            self.status.set('Build cancelled. Included files have unsaved changes.')
            return False
        return all(self.save_file(b) for b in dirty)

    def store_inputs(self):
        if self.last_source is not None:
            settings = self.last_source.execution
            settings.stdin = self.stdin.get('1.0', 'end-1c')
            settings.arguments = self.arguments.get()
            settings.interactive = self.live_mode.get()

    def switch_inputs(self, buf):
        if self.last_source is buf:
            return
        self.store_inputs()
        self.last_source = buf
        self.allow_files.set(False)
        self.stdin.delete('1.0', 'end')
        self.arguments.delete(0, 'end')
        self.live_mode.set(False)
        if buf:
            self.stdin.insert('1.0', buf.execution.stdin)
            self.arguments.insert(0, buf.execution.arguments)
            self.live_mode.set(buf.execution.interactive)

    def select_source(self):
        if self.session.project or self.job:
            return
        buf = self.editors[self.tabs.index('current')].buf if self.editors else None
        changed = (self.last_source is not buf or
                   (buf is not None and getattr(self.session, "path", None) != buf.path))
        self.switch_inputs(buf)
        context = self.single_file(buf) if buf else None
        self.session.plan = context.plan if context else None
        self.session.path = buf.path if buf else None
        self.board.set('Desktop VM')
        self.mode.set(context.plan.build_type if context else '')
        self.sim.pack_forget()
        self.host.pack(fill='x')
        self.controls()
        if changed:
            self.session.issues = []
            self.display_issues([])
            self.code.schedule()

    def starter(self):
        choice = self.prefs['template']
        unit = '\t' if self.prefs['tabs'] else ' ' * self.prefs['indent']
        if choice == 'Empty file':
            return '', '1.0'
        if choice == 'Custom':
            path = workspace.user_directory()/'template.c'
            return path.read_text(encoding='utf-8'), '1.0'
        if choice == 'Hello World':
            return ('#include <stdio.h>\n\nint main(void)\n{\n' + unit +
                    'printf("Hello, world!\\n");\n' + unit + 'return 0;\n}\n'), '5.end'
        return 'int main(void)\n{\n' + unit + '\n' + unit + 'return 0;\n}\n', '3.end'

    def request_file(self, suffix='.c'):
        if self.job:
            return
        if self.session and self.session.project:
            from studio_modules import NewModule
            return NewModule(self, {'.h': 'C header', '.bas': 'BASIC source'}.get(suffix, 'C source'))
        self.new_file(suffix)

    def new_file(self, suffix='.c', blank=False):
        if self.job:
            return
        self.ensure_workspace()
        self.serial += 1
        path = Path(self.scratch.name).resolve()/('Untitled-%d%s' % (self.serial, suffix))
        path.touch()
        buf = Buffer(path)
        buf.untitled = True
        try:
            if suffix == '.bas' and not blank:
                text, cursor = 'FUNCTION main()\n    PRINT 6 * 7\n    RETURN 0\nEND FUNCTION\n', '2.10'
            else:
                text, cursor = ('', '1.0') if blank or suffix == '.h' else self.starter()
        except (OSError, UnicodeError) as error:
            messagebox.showwarning('Custom template', str(error) + '\nStarting with an empty file.')
            text, cursor = '', '1.0'
        buf.text = buf.saved = text
        self.show_document(buf)
        self.editors[self.session.active].text.mark_set('insert', cursor)
        self.position()

    def open(self):
        if self.job:
            return
        folder = workspace.project_directory(self.prefs['project_directory'])
        name = filedialog.askopenfilename(initialdir=folder if folder.is_dir() else Path.home(),
                                          title='Open file', filetypes=TYPES)
        if name:
            self.open_file(Path(name))

    def remember_file(self, path):
        self.file_paths = [path] + [p for p in self.file_paths if p != path][:9]
        self.recent_menu()

    def open_file(self, path):
        if self.job:
            return
        try:
            self.ensure_workspace()
            open_paths = {e.buf.path for e in self.editors}
            buf = self.session.open_file(path)
            self.show_document(buf)
            self.remember_file(buf.path)
            if buf.path not in open_paths:
                editing.recover(self, [self.editors[self.session.active]])
            self.status.set(str(buf.path))
        except (OSError, ValueError) as error:
            messagebox.showerror('Cannot open file', str(error))

    def save_as(self, buf=None):
        if self.job or not self.editors:
            return False
        buf = buf or self.editors[self.tabs.index('current')].buf
        folder = buf.path.parent
        if buf.untitled:
            folder = (self.session.path.parent if self.session.project else
                      workspace.project_directory(self.prefs['project_directory']))
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError as error:
                messagebox.showerror('Cannot create save folder', str(error))
                return False
        name = filedialog.asksaveasfilename(title='Save file as', initialfile=buf.path.name,
                    defaultextension=buf.path.suffix or '.c', filetypes=TYPES, initialdir=folder)
        if not name:
            return False
        path = Path(name).resolve()
        if path == buf.path:
            return self.save_file(buf) if not buf.untitled else False
        session = self.session
        try:
            if path in [b.path for b in session.documents + session.buffers] or (
                    session.project and path == session.path):
                raise ValueError('That path already belongs to an open document or project.')
            if path.exists():
                copy = Buffer(path)
                copy.text, copy.eol = buf.text, buf.eol
                copy.save()
            else:
                with path.open('xb') as out:
                    out.write(buf.text.replace('\n', buf.eol).encode('utf-8'))
                copy = Buffer(path)
            if buf in session.buffers:
                # Save a separate copy without redirecting a project member.
                self.show_document(copy)
            else:
                old = next(e for e in self.editors if e.buf is buf)
                editing.discard(self, [old])
                buf.__dict__.update(vars(copy))
                self.allow_files.set(False)
                self.refresh_files()
            self.remember_file(path)
            self.status.set('Saved ' + str(path))
            return True
        except (OSError, ValueError) as error:
            messagebox.showerror('Cannot save file', str(error))
            return False

    def save_file(self, buf=None):
        if self.job or not self.editors:
            return False
        buf = buf or self.editors[self.tabs.index('current')].buf
        if buf.untitled:
            return self.save_as(buf)
        try:
            buf.save()
            editing.discard(self, [e for e in self.editors if e.buf is buf])
            self.labels()
            self.status.set('Saved ' + str(buf.path))
            return True
        except (OSError, ValueError) as error:
            messagebox.showerror('Cannot save file', str(error))
            return False

    def close_files(self, mode='current'):
        if self.job or not self.editors:
            return
        current = self.editors[self.tabs.index('current')]
        closing = [e for e in self.editors if mode == 'all' or
                   (e is current) == (mode == 'current')]
        # Defer all discards until every prompt has succeeded.
        for e in closing:
            if e.buf.dirty:
                answer = messagebox.askyesnocancel('Close file', 'Save changes to '+e.buf.path.name+'?')
                if answer is None or (answer and not self.save_file(e.buf)):
                    return
        editing.discard(self, closing)
        for e in closing:
            buf = e.buf
            buf.text, buf.eol = buf.saved, buf.saved_eol
            self.session.close_file(buf)
        self.refresh_files()
        self.select_source()
        self.controls()

    def convert_file(self):
        if self.job or not self.editors:
            return
        buf = self.editors[self.tabs.index('current')].buf
        if buf.path.suffix not in SOURCES:
            self.status.set('Select a source to create a project')
            return
        if re.search(r'^[ \t]*#[ \t]*include\s*"', buf.text, re.M):
            if not messagebox.askokcancel('Local includes',
                    'Only the current source will be copied. Add its headers separately, or '
                    'cancel and use New project → sources to copy multiple files.', parent=self.root):
                return
        name = self.choose_project_folder(self.root, buf.path.stem)
        if not name:
            return
        from studio_session import import_project
        try:
            content = buf.text.replace('\n', buf.eol).encode('utf-8')
            if not self.confirm(exclude=buf):
                return
            path = import_project(Path(name), [('main'+buf.path.suffix if buf.untitled else buf.path.name, content)])
            self.load(path, confirmed=True)
        except (OSError, ValueError) as error:
            messagebox.showerror('Create project from file', str(error))

    def close_project(self):
        if self.job or not self.session or not self.session.project:
            return
        members = [e for e in self.editors if e.buf in self.session.buffers]
        for e in members:
            if e.buf.dirty:
                answer = messagebox.askyesnocancel('Close project', 'Save changes to '+e.buf.path.name+'?')
                if answer is None or (answer and not self.save_file(e.buf)):
                    return
        workspace.remember(self)
        editing.discard(self, members)
        remaining = [e.buf for e in self.editors if e not in members]
        self.apply_palette(self.base_theme)
        self.session = Documents()
        self.session.documents = remaining
        self.allow_files.set(False)
        self.live_mode.set(False)
        self.stdin.delete('1.0', 'end')
        self.arguments.delete(0, 'end')
        self.project.set('Standalone files')
        self.refresh_files()
        self.select_source()
        self.reset()
        self.status.set('Project closed')
