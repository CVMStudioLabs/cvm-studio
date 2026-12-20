"""Offline SDK manual, example descriptions and contextual hints."""
import platform
import re
import sys
import tkinter as tk
from tkinter import messagebox, ttk

from cvmproject import ROOT, SDK, VERSION


def build_label():
    try:
        return (SDK/'build.txt').read_text(encoding='utf-8').strip()
    except (OSError, UnicodeError):
        return 'Local SDK'


def diagnostic_report(app):
    """Include only reproducibility metadata, never editor or console contents."""
    lines = ['CVM Studio ' + VERSION, build_label(), 'OS ' + platform.system() + ' ' + platform.release(),
             'Architecture ' + platform.machine(), 'Python ' + sys.version.split()[0],
             'Tk ' + app.root.tk.call('info', 'patchlevel'),
             'Display %d x %d' % (app.root.winfo_screenwidth(), app.root.winfo_screenheight())]
    if app.session and app.session.plan:
        plan = app.session.plan
        lines.extend(['Target ' + plan.options[1], 'Build ' + plan.build_type,
                      'Source diagnostics %d' % len(app.session.issues)])
    return '\n'.join(lines)


def copy_report(app):
    app.root.clipboard_clear()
    app.root.clipboard_append(diagnostic_report(app))
    app.status.set('Environment report copied. Review before sharing.')


def manuals():
    docs = ROOT / 'share/doc/cvm'
    if docs.is_dir():
        license_file = docs/'LICENSE'
    else:
        docs = ROOT/'docs'
        license_file = ROOT/'LICENSE'
    pages = sorted(docs.glob('*.md'))
    if license_file.is_file():
        pages.append(license_file)
    return pages


def full_size(parent, image, title):
    """Open an illustration at native resolution on any screen size."""
    window = tk.Toplevel(parent)
    window.title(title)
    window.bind('<Escape>', lambda event: window.destroy())
    canvas = tk.Canvas(window, width=min(image.width(), window.winfo_screenwidth()-100),
                       height=min(image.height(), window.winfo_screenheight()-150),
                       scrollregion=(0, 0, image.width(), image.height()))
    xbar = ttk.Scrollbar(window, orient='horizontal', command=canvas.xview)
    ybar = ttk.Scrollbar(window, command=canvas.yview)
    canvas.configure(xscrollcommand=xbar.set, yscrollcommand=ybar.set)
    xbar.pack(side='bottom', fill='x')
    ybar.pack(side='right', fill='y')
    canvas.pack(fill='both', expand=True)
    canvas.create_image(0, 0, image=image, anchor='nw')
    canvas.picture = image


def heading_id(title):
    """Match the simple Markdown anchors used in the Studio manual."""
    return re.sub(r'[^\w -]', '', title.lower()).replace(' ', '-')


def manual_lines(data, reflow):
    """Join wrapped prose for the Studio book. Preserve examples and lists."""
    pending = []
    fenced = False
    for line in data.splitlines():
        literal = not reflow or fenced or not line or line.startswith(('```', '#', '![', '|'))
        if line.startswith('```'):
            fenced = not fenced
        if pending and (literal or re.match(r'^(?:- |[0-9]+\. )', line)):
            yield ' '.join(pending)
            pending.clear()
        if literal:
            yield line
        else:
            pending.append(line.strip())
    if pending:
        yield ' '.join(pending)


def manual(app, topic='studio', section=''):
    paths = {p.stem: p for p in manuals()}
    if not paths:
        messagebox.showerror('Help', 'SDK manuals are missing. Reinstall the SDK.')
        return
    win = tk.Toplevel(app.root)
    win.title('CVM Studio · Offline manuals')
    win.geometry('%dx%d' % (min(960, win.winfo_screenwidth()-50),
                              min(730, win.winfo_screenheight()-100)))
    controls = ttk.Frame(win, padding=8)
    controls.pack(fill='x')
    book = ttk.Combobox(controls, values=list(paths), state='readonly')
    book.set(topic if topic in paths else next(iter(paths)))
    book.pack(side='left')
    query = ttk.Entry(controls)
    query.pack(side='left', fill='x', expand=True, padx=8)
    text = tk.Text(win, wrap='word', padx=18, pady=12, bg=app.theme['background'],
                   fg=app.theme['text'], font='TkDefaultFont', spacing3=3)
    bar = ttk.Scrollbar(win, command=text.yview)
    text.configure(yscrollcommand=bar.set)
    bar.pack(side='right', fill='y')
    text.pack(fill='both', expand=True)
    for level in range(1, 5):
        text.tag_configure('h%d' % level, foreground=app.theme['accent'],
                           font=('TkDefaultFont', 18-2*level, 'bold'), spacing1=12, spacing3=6)
    text.tag_configure('link', foreground=app.theme['accent'], underline=True)
    text.tag_configure('bold', font='TkHeadingFont')
    text.tag_configure('code', font=app.mono, background=app.theme['panel'])
    text.tag_configure('row', lmargin2=18, spacing3=5)
    text.tag_configure('hit', background=app.theme['accent'], foreground=app.theme['button_text'])
    anchors = {}
    targets = {}

    def jump(anchor=''):
        pos = anchors.get(anchor, '1.0')
        text.mark_set('insert', pos)
        text.yview(pos)

    def follow(event):
        for tag in text.tag_names('@%d,%d' % (event.x, event.y)):
            if tag in targets:
                target = targets[tag]
                if isinstance(target, tuple):
                    full_size(win, *target)
                else:
                    page, _, anchor = target.partition('#')
                    if page:
                        book.set(page[:-3])
                        show()
                    jump(anchor)
                return 'break'

    text.bind('<Button-1>', follow)
    text.tag_bind('link', '<Enter>', lambda event: text.configure(cursor='hand2'))
    text.tag_bind('link', '<Leave>', lambda event: text.configure(cursor='xterm'))

    def link(label, target):
        tag = 'target%d' % len(targets)
        targets[tag] = target
        text.insert('end', label, ('link', tag))

    def illustration(page, name, caption):
        try:
            image = tk.PhotoImage(master=win, file=str(page.parent/'images'/name))
        except tk.TclError:
            text.insert('end', caption + '\n')
            return
        preview = image.subsample(2) if image.width() > 730 else image
        text.pictures.append(preview)
        text.image_create('end', image=preview)
        text.insert('end', '\n')
        link('View full size', (image, caption))
        text.insert('end', '   ' + caption + '\n')

    def inline(line):
        # Only navigate to headings and known offline books. Never execute
        # a path or open a URL supplied by Markdown.
        start = 0
        for match in re.finditer(r'`([^`]+)`|\*\*(.+?)\*\*|\[([^]]+)\]\(([^)]+)\)', line):
            text.insert('end', line[start:match.start()])
            code, bold, label, dest = match.groups()
            if dest:
                page = dest.partition('#')[0]
                if dest.startswith('#') or (page.endswith('.md') and page[:-3] in paths):
                    link(label, dest)
                else:
                    text.insert('end', label)
            else:
                text.insert('end', code or bold, 'code' if code else 'bold')
            start = match.end()
        text.insert('end', line[start:] + '\n')

    def show(event=None):
        text.configure(state='normal')
        text.delete('1.0', 'end')
        text.configure(cursor='xterm')
        anchors.clear()
        targets.clear()
        text.pictures = []
        page = paths[book.get()]
        try:
            data = page.read_text(encoding='utf-8')
        except (OSError, UnicodeError) as error:
            data = str(error)
        fenced = False
        for line in manual_lines(data, page.stem in ('studio', 'install')):
            if line.startswith('```'):
                fenced = not fenced
                continue
            if fenced:
                text.insert('end', line + '\n', 'code')
                continue
            heading = re.fullmatch(r'(#{1,4}) (.+)', line)
            picture = re.fullmatch(r'!\[([^]]+)\]\(images/(studio-[a-z-]+\.png)\)', line)
            if heading:
                title = heading[2]
                anchors[heading_id(title)] = text.index('end-1c')
                text.insert('end', title + '\n', 'h%d' % len(heading[1]))
            elif picture:
                illustration(page, picture[2], picture[1])
            elif page.stem not in ('studio', 'install'):
                text.insert('end', line + '\n', 'code' if line.startswith('|') else '')
            elif line.startswith('|'):
                if not re.fullmatch(r'[| -]+', line):
                    first, rest = line.strip('|').split('|', 1)
                    pos = text.index('end-1c')
                    text.insert('end', first.strip().replace('`', '') + '   ', 'bold')
                    inline(rest.strip().replace(' | ', '   ·   '))
                    text.tag_add('row', pos, 'end-1c')
            else:
                inline(line)
        text.configure(state='disabled')
        jump()

    def find(event=None):
        word = query.get()
        text.tag_remove('hit', '1.0', 'end')
        if word:
            pos = text.search(word, 'insert', nocase=True)
            if pos:
                end = pos + '+%dc' % len(word)
                text.tag_add('hit', pos, end)
                text.mark_set('insert', end)
                text.see(pos)
            else:
                win.bell()
    book.bind('<<ComboboxSelected>>', show)
    query.bind('<Return>', find)
    ttk.Button(controls, text='Top', command=jump).pack(side='right')
    ttk.Button(controls, text='Find next', command=find).pack(side='right')
    show()
    if section:
        jump(section)
    query.focus_set()
    return win


def install(app, menu):
    help_menu = tk.Menu(menu, tearoff=False)
    menu.add_cascade(label='Help', menu=help_menu)
    help_menu.add_command(label='Studio manual', accelerator='F1', command=lambda: manual(app))
    help_menu.add_command(label='Installation guide', command=lambda: manual(app, 'install'))
    help_menu.add_command(label='Getting started', command=lambda: manual(app, section='working-with-individual-files'))
    help_menu.add_command(label='Multi-file tutorial',
                          command=lambda: manual(app, section='build-and-debug-a-multi-file-project'))
    help_menu.add_command(label='Pico 2 tutorial',
                          command=lambda: manual(app, section='build-a-pico-2-thermometer'))
    help_menu.add_separator()
    for label, topic in [('Debugger', 'debugger'), ('Simulator', 'simulation'), ('Compiler', 'compiler')]:
        help_menu.add_command(label=label, command=lambda t=topic: manual(app, t))
    library = tk.Menu(help_menu, tearoff=False)
    help_menu.add_cascade(label='Runtime library', menu=library)
    for label, topic in [('Desktop C library', 'libc'), ('Floating point', 'floating-point'),
                         ('Fixed-point math', 'fixed')]:
        library.add_command(label=label, command=lambda t=topic: manual(app, t))
    help_menu.add_separator()
    help_menu.add_command(label='Keyboard shortcuts', command=lambda: manual(app, section='keyboard-shortcuts'))
    help_menu.add_separator()
    import studio_linux
    studio_linux.offer(help_menu)
    from studio_health import report
    help_menu.add_command(label='Check installation', command=lambda: messagebox.showinfo(
        'Check installation', report(), parent=app.root))
    help_menu.add_command(label='Copy diagnostic report', command=lambda: copy_report(app))
    from studio_updates import check
    help_menu.add_command(label='Check for updates…', command=lambda: check(app, VERSION))
    help_menu.add_command(label='MIT License', command=lambda: manual(app, 'LICENSE'))
    help_menu.add_command(label='Component notices', command=lambda: manual(app, 'notices'))
    help_menu.add_command(label='About', command=lambda: messagebox.showinfo(
        'CVM Studio', 'CVM Studio %s\n%s\nANSI C compiler and VM\nPython %s · Tk %s' %
        (VERSION, build_label(), sys.version.split()[0], app.root.tk.call('info', 'patchlevel'))))
    used = app.prefs['keys'].values()
    if 'F1' not in used:
        app.root.bind('<F1>', lambda event: manual(app, 'debugger' if app.ready else 'studio'))
    toolbar_help(app)


def toolbar_help(app):
    descriptions = {
        'New': 'Create an untitled C file', 'Open': 'Open an individual file',
        'Save': 'Save the active file', 'Build': 'Compile, link and verify',
        'Run': 'Build and run the program', 'Debug': 'Start the source debugger',
        'Stop': 'Stop the current operation', 'Continue': 'Resume execution',
        'Next': 'Step over the next statement', 'Step': 'Step into a call'}
    tip = tk.Toplevel(app.root)
    tip.withdraw()
    tip.overrideredirect(True)
    label = ttk.Label(tip, padding=6, relief='solid')
    label.pack()
    timer = None

    def hide(event):
        nonlocal timer
        if timer:
            app.root.after_cancel(timer)
            timer = None
        tip.withdraw()

    def enter(event, name):
        nonlocal timer
        hide(event)
        button = event.widget
        key = app.prefs['keys'].get(name)
        label.configure(text=descriptions[name] + ('  ·  ' + key if key else ''))

        def show():
            if button.winfo_exists() and button.winfo_viewable():
                x = min(button.winfo_rootx(), button.winfo_screenwidth()-label.winfo_reqwidth())
                y = button.winfo_rooty()+button.winfo_height()+4
                tip.geometry('+%d+%d' % (max(0, x), max(0, y)))
                tip.deiconify()
        timer = app.root.after(450, show)

    for name, button in app.buttons.items():
        button.bind('<Enter>', lambda e, n=name: enter(e, n))
        button.bind('<Leave>', hide)
        button.bind('<ButtonPress>', hide)
