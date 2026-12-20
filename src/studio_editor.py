"""C source buffer view with highlighting and breakpoint gutter."""
from bisect import bisect_right

import studio_editing as editing
import re
import tkinter as tk
from tkinter import ttk

LITERAL = r'"(?:[^"\\]|\\[\s\S])*"|' r"'(?:[^'\\]|\\[\s\S])*'"
BLOCK_TOKENS = re.compile(
    r'/\*[\s\S]*?(?:\*/|(?P<unfinished>\Z))|//[^\n]*|' + LITERAL + r'|[{}]')

TOKENS = re.compile(
    r'(?P<comment>/\*[\s\S]*?\*/|//[^\n]*)|(?P<string>' + LITERAL + r')|'
    r'(?P<include>#[ \t]*\w+)|'
    r'(?P<keyword>\b(?:auto|break|case|char|const|continue|default|do|double|else|'
    r'enum|extern|float|for|goto|if|int|long|register|return|short|signed|sizeof|'
    r'static|struct|switch|typedef|union|unsigned|void|volatile|while)\b)|'
    r'(?P<number>\b(?:0x[\da-fA-F]+|\d+)[uUlL]*\b)')


class Editor:
    def __init__(self, app, buf):
        self.app, self.buf = app, buf
        self.theme = app.theme
        self.unit = '\t' if app.prefs['tabs'] else ' ' * app.prefs['indent']
        self.frame = ttk.Frame(app.tabs)
        self.gutter = tk.Canvas(self.frame, width=55, bg=self.theme['gutter'], highlightthickness=0)
        self.gutter.pack(side='left', fill='y')
        bar = ttk.Scrollbar(self.frame)
        bar.pack(side='right', fill='y')
        self.text = t = tk.Text(self.frame, undo=True, maxundo=200, wrap='none',
                                relief='flat', padx=10, pady=6, width=42, height=12,
                                bg=self.theme['background'], fg=self.theme['text'], insertbackground=self.theme['accent'], font=app.mono,
                                selectbackground=self.theme['selection'], selectforeground=self.theme['text'],
                                tabs=(app.mono.measure(' ' * app.prefs['indent']),))
        horizontal = ttk.Scrollbar(self.frame, orient='horizontal', command=t.xview)
        horizontal.pack(side='bottom', fill='x')
        t.configure(xscrollcommand=horizontal.set)
        t.pack(fill='both', expand=True)
        bar.configure(command=t.yview)
        t.configure(yscrollcommand=lambda a, b: (bar.set(a, b), self.lines()))
        for tag in TOKENS.groupindex:
            t.tag_configure(tag, foreground=self.theme[tag])
        t.tag_configure('current', background=self.theme['current_line'])
        t.tag_configure('error', background=self.theme['error_line'])
        t.tag_configure('pair', background=self.theme['accent'], foreground=self.theme['button_text'])
        t.tag_configure('cursorline', background=self.theme['gutter'])
        t.tag_lower('cursorline')
        t.tag_raise('sel')
        self.bookmarks = set()
        for event in ('<KeyRelease>', '<ButtonRelease-1>'):
            t.bind(event, lambda ev: editing.cursor(self))
        t.bind('<Shift-Tab>', lambda ev: self.unindent())
        if t.tk.call('tk', 'windowingsystem') == 'x11':
            t.bind('<ISO_Left_Tab>', lambda ev: self.unindent())
        t.insert('1.0', buf.text)
        t.mark_set('insert', '1.0')
        t.edit_reset()
        t.edit_modified(False)
        self.pending = None
        self.states = {}
        self.point_marks = []
        self.anchor_points()
        self.highlight()
        t.bind('<<Modified>>', self.changed)
        t.bind('<Configure>', self.lines)
        t.bind('<Tab>', self.indent)
        t.bind('<Control-Tab>', lambda e: app.cycle(1))
        t.bind('<Control-Shift-Tab>', lambda e: app.cycle(-1))
        if t.tk.call('tk', 'windowingsystem') == 'x11':
            t.bind('<Control-ISO_Left_Tab>', lambda e: app.cycle(-1))
        for event, handler in app.shortcuts.items():
            t.bind(event, handler)
        from studio_commands import popup
        popup(t, app.menus['Edit'])
        # On X11 Text treats Control+A as a movement key by default.
        primary = 'Command' if t.tk.call('tk', 'windowingsystem') == 'aqua' else 'Control'
        t.bind('<%s-a>' % primary, lambda e: self.edit_command('SelectAll'))
        if primary == 'Control':
            t.bind('<Control-y>', lambda e: self.edit_command('Redo'))
        t.bind('<Return>', self.newline)
        t.bind('<braceright>', self.close_brace)
        self.gutter.bind('<Button-1>', self.toggle)
        app.tabs.add(self.frame, text=buf.path.name)

    @property
    def points(self):
        return self.buf.points

    @points.setter
    def points(self, rows):
        self.buf.points = rows

    def edit_command(self, name):
        self.app.edit(name)
        return 'break'

    def newline(self, event):
        if not self.app.job:
            if self.text.tag_ranges('sel'):
                self.text.delete('sel.first', 'sel.last')
            line = self.text.get('insert linestart', 'insert')
            spaces = re.match(r'[ \t]*', line).group()
            self.text.insert('insert', '\n' + spaces + (self.unit if line.rstrip().endswith('{') else ''))
            self.text.see('insert')
        return 'break'

    def close_brace(self, event):
        """Align a leading closing brace with its block in one undo step."""
        t = self.text
        if self.app.job:
            return 'break'
        indent = t.get('insert linestart', 'insert')
        if t.tag_ranges('sel') or not indent or indent.strip(' \t'):
            return

        # Highlight tags can lag behind typing. Read the current buffer,
        # including any unfinished comment surrounding the insertion point.
        source = t.get('1.0', 'insert')
        stack = []
        for token in BLOCK_TOKENS.finditer(source):
            if token[0] == '{':
                stack.append(token.start())
            elif token[0] == '}':
                if stack:
                    stack.pop()
            elif token['unfinished'] is not None:
                return
        if stack:
            start = source.rfind('\n', 0, stack[-1]) + 1
            target = re.match(r'[ \t]*', source[start:stack[-1]]).group()
        else:
            target = re.sub(r'(?:\t| {1,%d})$' % self.app.prefs['indent'], '', indent)
        if len(target) >= len(indent) or not indent.startswith(target):
            return
        editing.replace(t, 'insert linestart', 'insert', target + '}')
        t.see('insert')
        return 'break'

    def unindent(self):
        editing.transform(self.app, 'unindent')
        return 'break'

    def indent(self, event):
        if self.text.tag_ranges('sel'):
            editing.transform(self.app, 'indent')
            return 'break'

        if not self.app.job:
            self.text.insert('insert', self.unit)
        return 'break'

    def lines(self, event=None):
        t, canvas = self.text, self.gutter
        canvas.delete('all')
        n = int(t.index('@0,0').split('.')[0])
        while True:
            info = t.dlineinfo('%d.0' % n)
            if not info:
                break
            y = info[1] + info[3] // 2
            canvas.create_text(46, y, anchor='e', fill=self.theme['muted'], text=str(n), font=self.app.mono)
            if n in self.bookmarks:
                canvas.create_rectangle(16,y-4,21,y+4,fill=self.theme['accent'],outline='')
            if n in self.points or self.states.get(n) in ('enabled', 'disabled'):
                state = self.states.get(n, 'requested')
                color = self.theme['breakpoint']
                if state == 'rejected':
                    canvas.create_text(9, y, text='×', fill=color, font=self.app.mono)
                else:
                    canvas.create_oval(4, y-5, 14, y+5, outline=color,
                                       fill=color if state == 'enabled' else '')
                    if state == 'disabled':
                        canvas.create_line(3, y+6, 15, y-6, fill=color)
            n += 1

    def toggle(self, event):
        if self.app.job and not self.app.ready:
            self.app.status.set('Pause before changing breakpoints')
            return
        index = '@0,%d' % event.y if event else 'insert'
        line = int(self.text.index(index).split('.')[0])
        if self.app.ready:
            sites = self.app.job.sites.get((self.buf.path, line), {})
            if len(sites) != 1:
                self.app.status.set('Choose an unambiguous executable line')
                return
            pc = next(iter(sites.values()))
            if pc in self.app.active_points:
                self.points.discard(line)
                command = 'delete ' + pc
            else:
                self.points.add(line)
                command = 'break ' + pc
            self.anchor_points()
            self.app.send(command)
            return
        self.points.symmetric_difference_update({line})
        self.app.list_points()
        self.anchor_points()
        self.lines()
        self.app.status.set('Breakpoints apply on Debug')

    def anchor_points(self):
        for name in self.point_marks:
            self.text.mark_unset(name)
        self.point_marks = []
        for line in self.points:
            name = 'break%d' % line
            self.text.mark_set(name, '%d.0' % line)
            self.point_marks.append(name)

    def highlight(self):
        self.pending = None
        for tag in TOKENS.groupindex:
            self.text.tag_remove(tag, '1.0', 'end')
        # Absolute character offsets force Tk to walk from the beginning
        # for every token. Translate offsets once and submit tags in batches.
        starts = [0] + [m.end() for m in re.finditer('\n', self.buf.text)]
        spans = {tag: [] for tag in TOKENS.groupindex}

        def index(offset):
            row = bisect_right(starts, offset)
            return '%d.%d' % (row, offset - starts[row-1])

        for match in TOKENS.finditer(self.buf.text):
            spans[match.lastgroup].extend((index(match.start()), index(match.end())))
        for tag, ranges in spans.items():
            for start in range(0, len(ranges), 512):
                self.text.tag_add(tag, *ranges[start:start+512])

    def changed(self, event):
        t = self.text
        if not t.edit_modified():
            return
        t.edit_modified(False)
        if self.point_marks:
            self.points = {int(t.index(mark).split('.')[0]) for mark in self.point_marks}
        self.app.findbar.count()
        self.buf.text = t.get('1.0', 'end-1c')
        self.app.labels()
        self.app.session.issues = []
        self.app.display_issues([])
        self.app.code.schedule()
        self.app.clear_marks()
        self.app.status.set('Edited   /   ' + self.buf.path.name)
        if self.pending:
            t.after_cancel(self.pending)
        self.pending = t.after(120, self.highlight)
