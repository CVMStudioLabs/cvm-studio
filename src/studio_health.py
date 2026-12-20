"""Offline install checks. Keep this module independent of SDK imports."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def writable(folder):
    """Probe the nearest existing ancestor without creating a project."""
    try:
        while not folder.exists() and folder.parent != folder:
            folder = folder.parent
        with tempfile.NamedTemporaryFile(dir=folder):
            return True
    except OSError:
        return False


def problems(full=False, projects=None):
    from cvmproject import BIN, ROOT, SDK, VERSION, SOURCES, user_directory
    issues = []
    windows = sys.platform == 'win32'
    tools = ['cvmpp', 'cvmscan', 'cvmparse', 'cvmgen', 'cvmld', 'cvm', 'cvmdbg']
    if '.bas' in SOURCES:
        tools.append('cvmbasic')
    for name in tools:
        tool = BIN/(name + ('.exe' if windows else ''))
        if not tool.is_file() or not os.access(tool, os.X_OK):
            issues.append('Missing or disabled tool ' + name)
        elif full:
            try:
                result = subprocess.run([tool, '--version'], capture_output=True, timeout=5)
                if result.returncode or result.stdout.strip() != ('CVM ' + VERSION).encode():
                    issues.append('Incompatible tool ' + name)
            except (OSError, subprocess.TimeoutExpired):
                issues.append('Cannot start ' + name)
    files = [BIN/('studio_build.py' if windows else 'cvmcc'), SDK/'include/stdio.h',
             SDK/'examples/simulation/thermometer.c', SDK/'examples/desktop/main.c',
             SDK/'themes/light.json', (ROOT/'share/doc/cvm' if SDK != ROOT else ROOT/'docs')/'studio.md']
    files.extend(ROOT/'lib'/('lib' + name + '.cva') for name in ('guest', 'fixed', 'peripherals'))
    issues.extend('Missing ' + path.name for path in files if not path.is_file())
    if full:
        for label, path in [('Preferences', user_directory()),
                            ('Projects', projects),
                            ('Temporary builds', Path(tempfile.gettempdir()))]:
            if path is not None and not writable(path):
                issues.append(label + ' folder is not writable')
    return issues


def report():
    from studio_workspace import preferences, project_directory
    issues = problems(True, project_directory(preferences()['project_directory']))
    return ('\n'.join(issues) + '\nCheck folder permissions or reinstall the complete package.'
            if issues else 'Compiler, VM and debugger versions match.\n'
            'Core libraries, examples and manual found. Workspace folders are writable.')


def startup_error(reason):
    """Show a useful error even when importing the installed SDK fails."""
    message = (reason + '\n\nExtract the entire archive or reinstall CVM Studio. '
               'Keep the sdk and runtime folders together with the launcher. '
               'Check that the temporary directory is writable.')
    if sys.stderr:
        print(message, file=sys.stderr)
    if len(sys.argv) == 1 or not sys.argv[1].startswith('--'):
        try:
            from tkinter import messagebox
            messagebox.showerror('CVM Studio installation problem', message)
        except (ImportError, RuntimeError):
            pass
        except Exception:
            # Tk can itself be missing a display or a runtime component.
            pass
    return 2
