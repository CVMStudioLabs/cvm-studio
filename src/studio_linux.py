"""Per-user installation for extracted Studio bundles and AppImages."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

RECEIPT = '.studio-files.json'


def inventory(folder):
    """Track each owned file and symlink so user additions block deletion."""
    result = {}
    for path in folder.rglob('*'):
        if path == folder/RECEIPT:
            continue
        key = path.relative_to(folder).as_posix()
        if path.is_symlink():
            result[key] = 'link ' + os.readlink(path)
        elif path.is_file():
            result[key] = hashlib.sha256(path.read_bytes()).hexdigest()
        elif path.is_dir():
            result[key] = 'directory'
        else:
            raise ValueError('Unexpected file in Studio installation')
    return result


def location():
    return Path.home()/'.local/opt/cvmstudio'


def integrate(source, remove=False, launcher=False):
    dest = location()
    data = Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share')
    desktop = data/'applications/io.github.embedded-vm.cvmstudio.desktop'
    shortcut = Path.home()/'.local/bin/cvmstudio'
    app = dest/'AppRun'
    if not data.is_absolute() or any(c in str(dest) for c in '\r\n%"$\\`'):
        raise ValueError('Unsupported desktop entry path')
    entry = ('[Desktop Entry]\nType=Application\nName=CVM Studio\n'
             f'Exec="{app}" %f\nIcon={dest}/studio.svg\nCategories=Development;IDE;\n')
    if dest.is_symlink() or desktop.is_symlink():
        raise ValueError('Unexpected symbolic link at Studio destination')
    installed = dest.exists()
    if installed:
        receipt = dest/RECEIPT
        if (not receipt.is_file() or receipt.is_symlink()
                or json.loads(receipt.read_text()) != inventory(dest)):
            raise ValueError('Studio folder contains changes. Move it aside before continuing.')
    if desktop.exists() and desktop.read_text() != entry:
        raise ValueError('Existing desktop entry belongs to another installation')
    owned = shortcut.is_symlink() and os.readlink(shortcut) == str(app)
    if launcher and not owned and (shortcut.is_symlink() or shortcut.exists()):
        raise ValueError('A cvmstudio command already exists')
    if remove:
        if not installed:
            raise ValueError('No local Studio installation found')
        if owned:
            shortcut.unlink()
        desktop.unlink(missing_ok=True)
        shutil.rmtree(dest)
        return
    if not all((source/name).is_file() for name in ('AppRun', 'CVMStudio', 'studio.svg')):
        raise ValueError('Open the complete Linux bundle to install')
    if source.resolve() in dest.resolve().parents or (source/RECEIPT).is_symlink():
        raise ValueError('Choose a separate distribution folder')
    if source.resolve() == dest.resolve():
        raise ValueError('Open the newly downloaded bundle to upgrade')
    dest.parent.mkdir(parents=True, exist_ok=True)
    desktop.parent.mkdir(parents=True, exist_ok=True)
    if launcher:
        shortcut.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as work:
        stage, backup = Path(work)/'new', Path(work)/'old'
        shutil.copytree(source, stage, symlinks=True)
        (stage/RECEIPT).write_text(json.dumps(inventory(stage)))
        if installed:
            dest.rename(backup)
        try:
            stage.rename(dest)
        except OSError:
            if installed:
                backup.rename(dest)
            raise
    desktop.write_text(entry)
    if launcher and not owned:
        shortcut.symlink_to(app)


def offer(menu):
    if not (sys.platform.startswith('linux') and getattr(sys, 'frozen', False)):
        return
    from tkinter import messagebox
    source = Path(sys.executable).parent

    def apply(remove):
        action = 'Remove' if remove else 'Install or update'
        if not messagebox.askokcancel(action + ' Studio', f'{action} Studio in {location()}?'):
            return
        launcher = not remove and messagebox.askyesno('Optional command',
            'Create ~/.local/bin/cvmstudio for terminal use?')
        try:
            integrate(source, remove, launcher)
        except (OSError, ValueError) as error:
            messagebox.showerror(action + ' Studio', str(error))
            return
        messagebox.showinfo('CVM Studio', 'Installation removed. Close Studio now.' if remove
                            else 'Installed. Open CVM Studio from your applications menu.')

    if source.resolve() != location().resolve():
        menu.add_command(label='Install or update Studio…', command=lambda: apply(False))
    if (location()/RECEIPT).is_file():
        menu.add_command(label='Remove local installation…', command=lambda: apply(True))
