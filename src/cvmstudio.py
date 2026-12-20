#!/usr/bin/env python3
"""Create a CVM project or open the graphical Studio workspace."""
import argparse
import json
import os
from pathlib import Path
import sys

import studio_health


def main():
    select = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    select.add_argument('--sdk', type=Path, help='trusted SDK installation prefix')
    flags, _ = select.parse_known_args()
    if flags.sdk:
        os.environ['CVM_SDK_ROOT'] = str(flags.sdk.expanduser().resolve())
    try:
        from cvmproject import VERSION, CAPABILITIES
    except (ValueError, OSError) as error:
        if os.environ.get('CVM_SDK_ROOT') or '--capabilities' in sys.argv:
            select.error(str(error))
        raise
    from studio_session import EXAMPLES, create, new_project
    if getattr(sys, 'frozen', False) and sys.argv[1:2] == ['--studio-build']:
        import studio_build
        sys.argv.pop(1)
        return studio_build.main()
    parser = argparse.ArgumentParser(description=__doc__, parents=[select], allow_abbrev=False)
    parser.add_argument('--capabilities', action='store_true', help='print selected SDK interfaces as JSON')
    parser.add_argument('--version', action='version', version='CVM ' + VERSION)
    parser.add_argument('--self-test', action='store_true', help='check bundled Tk, SDK and VM')
    parser.add_argument('project', nargs='?', type=Path, metavar='PATH',
                        help='source file, project JSON or destination directory with --new')
    parser.add_argument('--theme', type=Path, help='JSON appearance overrides')
    parser.add_argument('--new', choices=[*EXAMPLES, 'project'], help='create a project and exit')
    args = parser.parse_args()
    if args.capabilities:
        print(json.dumps(CAPABILITIES, sort_keys=True))
        return
    if args.new:
        if not args.project:
            parser.error('--new needs a destination directory')
        try:
            print(new_project(args.project) if args.new == 'project' else create(args.new, args.project))
        except (ValueError, TypeError, OSError, RecursionError) as error:
            parser.error(str(error))
        return
    issues = studio_health.problems(full=bool(os.environ.get('CVM_SDK_ROOT')))
    if issues:
        return studio_health.startup_error('\n'.join(issues))
    try:
        import tkinter as tk
        from studio_desktop import Desktop
        from studio_workspace import personal_theme
        from studio_settings import load_theme
    except ImportError as error:
        parser.error('Studio requires Python with Tk: ' + str(error))
    try:
        theme = load_theme(args.theme) if args.theme else personal_theme()
    except (ValueError, RecursionError, OSError) as error:
        if args.theme:
            parser.error(str(error))
        print('Ignoring personal theme:', error, file=sys.stderr)
        theme = load_theme()
    try:
        root = tk.Tk()
    except tk.TclError as error:
        parser.error('Studio needs a graphical display: ' + str(error))
    if args.self_test:
        import tempfile
        import subprocess
        from studio_help import manuals
        from studio_session import Session
        root.withdraw()
        if getattr(sys, 'frozen', False):
            from cvmproject import SDK
            pages = {p.name: p for p in manuals()}
            notices = pages.get('notices.md')
            if 'LICENSE' not in pages or not pages['LICENSE'].read_text(encoding='utf-8').startswith('MIT License'):
                parser.error('Missing or invalid CVM license')
            if (not (SDK/'build.txt').is_file() or not notices
                    or f'## Studio {VERSION} ' not in notices.read_text(encoding='utf-8')):
                parser.error('Missing package identification or component inventory')
        def debug(command):
            result = subprocess.run([command[0], '--studio', *command[2:]],
                                    input=b'c\nq\n', capture_output=True, timeout=30)
            if b'\x1eready halted' not in result.stderr:
                parser.error('Packaged debugger did not finish the program')
            return result.returncode, result.stdout

        Desktop(root, theme, fixed_theme=True)
        root.update()
        try:
            with tempfile.TemporaryDirectory(prefix='Studio SDK test ') as folder:
                for name, expected in [('desktop', 'Hello'), ('thermometer', '-5.0625 C'),
                                       ('weather', 'sensor unavailable')]:
                    session = Session(create(name, Path(folder)/name))
                    if (session.execute('run') != 'Guest exit 0' or expected not in session.console
                            or not manuals()):
                        parser.error(session.build + session.runtime + ' SDK self-test failed')
                    if name == 'thermometer':
                        if session.execute('debug', debug) != 'Debugger exit 0' or expected not in session.console:
                            parser.error('Thermometer debugger self-test failed')
        finally:
            root.destroy()
        return
    app = Desktop(root, theme, fixed_theme=bool(args.theme))
    if args.project:
        if args.project.suffix.lower() == '.json':
            app.load(args.project)
        else:
            app.open_file(args.project)
    elif app.prefs['startup'] == 'Empty document':
        app.new_file(blank=True)
    elif app.prefs['startup'] == 'Restore workspace':
        from studio_workspace import reopen
        reopen(app)
    from studio_editing import recover_drafts
    recover_drafts(app)
    root.mainloop()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, ImportError) as error:
        sys.exit(studio_health.startup_error(str(error)))
