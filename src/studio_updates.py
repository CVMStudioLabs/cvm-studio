"""User-initiated stable release lookup. No startup requests or automatic downloads."""
import http.client
import json
import queue
import re
import threading
from studio_version import FORMAT

RELEASES = 'https://github.com/CVMStudioLabs/cvm/releases'


def compare(current, tag):
    """Compare stable releases to stable or prerelease Studio builds."""
    if not isinstance(tag, str) or not tag.startswith('v') or not FORMAT.fullmatch(tag[1:]) or '-' in tag:
        raise ValueError('Unexpected stable release tag')
    installed = tuple(map(int, current.partition('-')[0].split('.')))
    latest = tuple(map(int, tag[1:].split('.')))
    if latest > installed or (latest == installed and '-' in current):
        return 'A newer stable release is available.\n' + tag + '\n' + RELEASES
    return 'No newer stable release found. Latest stable version is ' + tag + '.'


def lookup(version):
    connection = http.client.HTTPSConnection('api.github.com', timeout=8)
    try:
        connection.request('GET', '/repos/CVMStudioLabs/cvm/releases/latest',
                           headers={'User-Agent': 'CVM-Studio', 'Accept': 'application/vnd.github+json'})
        response = connection.getresponse()
        if response.status == 404:
            return 'No stable release was found. Development builds are excluded.'
        if response.status != 200:
            raise ValueError('Release service unavailable')
        data = json.loads(response.read(256 * 1024))
        if not isinstance(data, dict):
            raise ValueError('Unexpected response')
        return compare(version, data.get('tag_name'))
    finally:
        connection.close()


def check(app, version):
    from tkinter import messagebox
    if getattr(app, 'checking_updates', False) or not messagebox.askokcancel(
            'Check for updates', 'Contact GitHub for the latest stable release?\n'
            'No project data is sent. No software will be installed.', parent=app.root):
        return
    result = queue.Queue()
    app.checking_updates = True
    app.status.set('Checking GitHub for a stable release…')

    def worker():
        try:
            result.put(lookup(version))
        except (ValueError, OSError, http.client.HTTPException, RecursionError):
            result.put('Unable to check now. Try again later or visit\n' + RELEASES)

    def poll():
        try:
            text = result.get_nowait()
        except queue.Empty:
            app.root.after(150, poll)
            return
        app.checking_updates = False
        if app.status.get().startswith('Checking GitHub'):
            app.status.set('Update check finished')
        messagebox.showinfo('CVM Studio ' + version, text, parent=app.root)

    threading.Thread(target=worker, daemon=True).start()
    poll()
