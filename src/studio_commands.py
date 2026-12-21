"""Common keyboard, menu and panel behavior for the Studio window."""
import sys
from cvmproject import SOURCES
import tkinter as tk

import studio_workspace as workspace


def popup(widget, menu):
    def show(event):
        menu.tk_popup(event.x_root, event.y_root)
        return 'break'
    widget.bind('<Button-3>', show)
    if sys.platform == 'darwin':
        widget.bind('<Control-Button-1>', show)


def install(app, primary, mod):
    root = app.root
    view = app.menus['View']
    keys = app.prefs['keys']
    initial = int(app.mono.cget('size'))

    def zoom(delta):
        size = int(app.mono.cget('size')) + delta if delta else initial
        app.mono.configure(size=max(6, min(48, size)))
        for e in app.editors:
            e.text.configure(tabs=(app.mono.measure(' ' * app.prefs['indent']),))
            e.lines()

    view.add_separator()
    for title, delta, key, symbol in [('Zoom in', 1, 'plus', '+'), ('Zoom out', -1, 'minus', '-'),
                                      ('Reset zoom', 0, '0', '0')]:
        view.add_command(label=title, accelerator=primary+symbol, command=lambda d=delta: zoom(d))
        root.bind('<%s-%s>' % (mod, key), lambda e, d=delta: zoom(d))

    def reset_layout():
        app.panes.reset()
        if app.session:
            app.panes.enter(app.job.action if app.job else "edit")
        for w in (app.tools, app.bottom, app.lower):
            if not app.visible(w):
                app.toggle_panel(w)
        app.restore_panels(dict(project=160, target=260))
        app.center.sashpos(0, int(app.center.winfo_height()*0.66))

    view.add_separator()
    view.add_command(label='Reset window layout', command=reset_layout)

    def refresh(name, menu):
        for widget, variable in app.visibility.items():
            variable.set(app.visible(widget))
        idle = not app.job
        has = bool(app.editors)
        project = bool(app.session and app.session.project)
        buildable = bool(app.session and app.session.plan)
        buf = app.editors[app.tabs.index('current')].buf if has else None
        source = has and buf.path.suffix in SOURCES
        member = has and buf in app.session.buffers
        for i in range(menu.index('end')+1):
            if menu.type(i) == 'separator':
                continue
            item = menu.entrycget(i, 'label')
            enabled = idle
            if name == 'File':
                if item in ('Preferences…', 'Quit'):
                    enabled = True
                elif item.startswith(('Save', 'Close')):
                    enabled = idle and has
                elif item in ('Compare with disk…', 'Reload from disk'):
                    enabled = idle and has and not buf.untitled
                elif item == 'Open recent':
                    enabled = idle and bool(app.paths or app.file_paths)
            elif name == 'Edit':
                enabled = has and (idle or item in ('Copy', 'Find…', 'Select all', 'Go to line…'))
            elif name == 'View':
                enabled = bool(has or project)
                if item == 'Program input…':
                    enabled = idle and (has or project) and (not project or app.session.plan.desktop)
                if item == 'Simulator':
                    enabled = project and not app.session.plan.desktop
                if item in ('Next file', 'Previous file'):
                    enabled = len(app.editors) > 1
            elif name == 'Project':
                if item == 'Project tree…':
                    enabled = project
                elif item == 'Create project from file…':
                    enabled = idle and source
                elif item == 'Open recent project':
                    enabled = idle and bool(app.paths)
                elif item not in ('New project…', 'Open project…'):
                    enabled = idle and project
                    if item in ('Rename current file…', 'Remove from project…'):
                        enabled = enabled and member
                    if item == 'Add current file':
                        enabled = enabled and has and not member
            elif name == 'Build':
                enabled = idle and buildable
                if item == 'Stop':
                    enabled = not idle
                if item == 'Target':
                    enabled = idle and project
                if item in ('Hosted monitor…', 'Pico 2 USB monitor…'):
                    enabled = idle
                if item == 'Run current file':
                    enabled = idle and source
                if item.endswith('diagnostic'):
                    enabled = idle and app.session and app.session.issues
            elif name == 'Debug':
                enabled = app.ready
                if item == 'Start debugging':
                    enabled = idle and buildable and app.session.plan.debuggable
                elif item == 'Stop':
                    enabled = not idle
                elif item == 'Pause':
                    enabled = app.inspector.running
                elif item in ('Toggle breakpoint', 'Clear all breakpoints'):
                    enabled = ((idle or app.ready) and has if item == 'Toggle breakpoint'
                               else idle and (has or project))
            menu.entryconfigure(i, state='normal' if enabled else 'disabled')

    app.refresh_menu = refresh
    for title, menu in app.menus.items():
        menu.configure(postcommand=lambda m=menu, n=title: refresh(n, m))

    if sys.platform == 'darwin':
        root.createcommand('tk::mac::ShowPreferences', lambda: workspace.Preferences(app))
        root.createcommand('tk::mac::Quit', app.close)

    if 'F9' not in keys.values():
        root.bind('<F9>', lambda e: app.breakpoints())
    root.bind('<Shift-F5>', lambda e: app.stop() if app.job else None)
    root.bind('<Control-Shift-F5>', lambda e: app.send('restart') if app.ready else None)
    root.bind('<Control-F10>', lambda e: app.inspector.location('until'))
    root.bind('<Shift-F11>', lambda e: app.send('finish') if app.ready else None)
    root.bind('<Shift-F8>', lambda e: app.next_error(direction=-1))
    if 'F3' not in keys.values():
        root.bind('<F3>', lambda e: app.find_match(1))
    root.bind('<Shift-F3>', lambda e: app.find_match(-1))
