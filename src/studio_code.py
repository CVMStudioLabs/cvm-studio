"""Compiler checks on disposable editor snapshots and project navigation."""
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import tkinter as tk

from cvmproject import BIN, SDK
from studio_session import diagnostics, local_includes, include_dirs

IDENT = re.compile(r'[A-Za-z_]\w*')
FUNCTION = re.compile(r'^[ \t]*(?:[A-Za-z_]\w*[ \t*]+)+([A-Za-z_]\w*)\s*\([^;{}]*\)\s*\{', re.M)


def check(root, plan, texts):
    """Run the SDK frontend without linking, publishing or saving edits."""
    with tempfile.TemporaryDirectory(prefix='studio-check-') as work:
        folder = Path(work)
        for path, text in texts.items():
            copy = folder/path.relative_to(root)
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(text.encode())
        if plan.desktop:
            (folder/'cvm_args.h').write_text('#define CVM_ARGC 0\n')
        flags = [f for f in plan.flags if f.startswith(('-I', '-D'))]
        includes = ['-I' + folder.as_posix(), *flags, '-I' + root.as_posix()]
        for flag in flags:
            if flag.startswith('-I'):
                includes.insert(0, '-I' + (folder/Path(flag[2:]).relative_to(root)).as_posix())
        messages = []
        symbols = {}
        locations = (folder/'locations').as_posix()
        for path in plan.sources:
            unit = (folder/path.relative_to(root)).as_posix()
            data = b''
            commands = ([BIN/'cvmpp', unit, (SDK/'include').as_posix(), locations, *includes],
                            [BIN/'cvmscan'], [BIN/'cvmparse', '-g', '--locations', locations],
                            [BIN/'cvmgen', '-g', '-O0'])
            if path.suffix == '.bas':
                commands = ([BIN/'cvmbasic', '-g', unit],)
            for command in commands:
                result = subprocess.run(command, input=data, capture_output=True, timeout=8)
                if result.stderr:
                    messages.append(result.stderr.decode('utf-8', 'replace').replace(
                        folder.as_posix(), root.as_posix()))
                if result.returncode:
                    break
                data = result.stdout
            else:
                for name, row in re.findall(rb'^G F (\w+)\r?\nG S (\d+) ', data, re.M):
                    symbols.setdefault(name.decode(), (path, int(row)))
        return ''.join(messages), symbols


class Code:
    def __init__(self, app, menu):
        self.app = app
        self.timer = None
        self.explicit = False
        self.busy = False
        self.version = 0
        self.symbols = {}
        menu.add_separator()
        for label, fn in [('Go to definition', self.definition),
                          ('Find references', self.references), ('Complete name', self.complete),
                          ('Show signature', self.signature)]:
            menu.add_command(label=label, command=fn)
        app.root.bind('<F12>', self.definition)
        app.root.bind('<Control-space>', self.complete)
        self.matches = []
        self.results = tk.Listbox(app.logs, height=5, bg=app.theme['panel'],
                                  fg=app.theme['text'], font=app.mono)
        app.logs.add(self.results, text='References')
        self.results.bind('<Double-1>', self.jump)

    def invalidate(self):
        self.version += 1
        self.explicit = False
        if self.timer:
            self.app.root.after_cancel(self.timer)
            self.timer = None

    def request(self):
        self.explicit = True
        self.app.show_output(self.app.views['Check'])
        self.start()

    def schedule(self):
        self.invalidate()
        self.symbols.clear()
        self.matches = []
        self.results.delete(0, 'end')
        self.timer = self.app.root.after(1100, self.start)

    def start(self):
        app = self.app
        if self.timer:
            app.root.after_cancel(self.timer)
            self.timer = None
        if not app.session or not app.session.plan or app.job:
            return
        if self.busy:
            self.timer = app.root.after(150, self.start)
            return
        self.busy = True
        version = self.version
        session = app.session
        root = session.path.parent
        snapshot = {b.path: b.text for b in session.buffers} if session.project else {
            session.path: session.documents[session.active].text}
        source = session.path
        edits = {
            b.path: b.text for b in session.documents
            if b.dirty and not b.untitled and b.path != source and root in b.path.parents}
        plan = session.plan

        def worker():
            try:
                if edits:
                    # Copy intermediate headers too so nested includes stay in the snapshot.
                    for unit in plan.sources:
                        snapshot.update(local_includes(unit, snapshot[unit], edits, root,
                                                       include_dirs(plan)))
                message, symbols = check(root, plan, snapshot)
            except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                message, symbols = str(error), {}
            app.messages.put(('analysis', (version, session, message, symbols)))
        threading.Thread(target=worker, daemon=True).start()

    def receive(self, version, session, message, symbols):
        self.busy = False
        if version == self.version and session is self.app.session and not self.app.job:
            self.symbols = symbols
            self.app.log('Check', message or 'No frontend errors\n', True)
            session.issues = list(diagnostics(message))
            session.issue = -1
            self.app.display_issues(session.issues, 'Check')
            if self.explicit and session.issues:
                self.app.show_output(self.app.problems)
            self.explicit = False

    def word(self):
        editor = self.app.editors[self.app.session.active]
        return editor.text.get('insert wordstart', 'insert wordend')

    def declarations(self, word):
        if not IDENT.fullmatch(word):
            return
        for buf in self.app.session.buffers or self.app.session.documents:
            for m in FUNCTION.finditer(buf.text):
                if m[1] == word:
                    yield buf, m

    def definition(self, event=None):
        if self.app.editors:
            word = self.word()
            if word in self.symbols:
                self.app.locate(*self.symbols[word])
            else:
                for buf, match in self.declarations(word):
                    self.app.locate(buf.path, buf.text.count('\n', 0, match.start()) + 1)
                    return
                self.references()

    def signature(self):
        if self.app.editors:
            for buf, match in self.declarations(self.word()):
                before = buf.text[:match.start()].rstrip()
                doc = before.rsplit('/**', 1)[-1][:-2] if '/**' in before and before.endswith('*/') else ''
                self.app.status.set(' '.join((match[0][:-1] + '  ' + doc).split())[:150])
                return

    def references(self):
        if not self.app.editors:
            return
        word = self.word()
        self.matches = []
        self.results.delete(0, 'end')
        if IDENT.fullmatch(word):
            for buf in self.app.session.buffers or self.app.session.documents:
                for row, line in enumerate(buf.text.splitlines(), 1):
                    for m in re.finditer(r'\b' + word + r'\b', line):
                        self.matches.append((buf.path, row, m.start()+1))
                        self.results.insert('end', '%s:%d  %s' % (buf.path.name, row, line.strip()))
            self.app.show_output(self.results)

    def jump(self, event):
        selection = self.results.curselection()
        if selection:
            self.app.locate(*self.matches[selection[0]])

    def complete(self, event=None):
        if self.app.editors and not self.app.job:
            text = self.app.editors[self.app.session.active].text
            prefix = re.search(r'\w*$', text.get('insert linestart', 'insert'))[0]
            names = {name for b in self.app.session.buffers or self.app.session.documents for name in IDENT.findall(b.text)
                     if name.startswith(prefix) and name != prefix}
            popup = tk.Menu(text, tearoff=False)
            for name in sorted(names)[:30]:
                popup.add_command(label=name, command=lambda n=name: text.insert('insert', n[len(prefix):]))
            pos = text.bbox('insert')
            if names and pos:
                popup.tk_popup(text.winfo_rootx()+pos[0], text.winfo_rooty()+pos[1]+pos[3])
        return 'break'
