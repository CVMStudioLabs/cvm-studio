"""Locate a trusted installation and negotiate its data-only interface."""
import json
import os
from pathlib import Path
import sys

from studio_version import read_version

LANGUAGES = {'c': ('.c', 'cvmgen'), 'basic': ('.bas', 'cvmbasic')}


def locate():
    """The launcher or user environment selects tools. Projects cannot do so."""
    if os.environ.get('CVM_SDK_ROOT'):
        root = Path(os.environ['CVM_SDK_ROOT']).expanduser()
        if not root.is_absolute():
            raise ValueError('CVM_SDK_ROOT must be an absolute SDK prefix')
        root = root.resolve()
    elif getattr(sys, 'frozen', False):
        launcher = Path(sys.executable).parent
        root = (launcher.parent/'Resources' if sys.platform == 'darwin' else launcher)/'sdk'
    else:
        root = Path(__file__).resolve().parents[1]
    data = root/'share/cvm'
    return root, data if data.is_dir() else root


def describe(root, data):
    """Recognize the unmanifested 0.1.0 distribution as a C-only SDK."""
    version = read_version(data)
    manifest = data/'sdk.json'
    if not manifest.exists() and version == '0.1.0':
        caps = dict(schema=1, abi=1, ir=0, objects=['CVO1', 'CVO2'],
                    images=['CVM1', 'CVM2'], debug_map='CVMD1', remote='DBG1',
                    languages=['c'])
    else:
        if manifest.stat().st_size > 16384:
            raise ValueError('SDK manifest too large')
        caps = json.loads(manifest.read_text(encoding='utf-8'))
    if (not isinstance(caps, dict) or type(caps.get('schema')) is not int
            or caps['schema'] != 1 or type(caps.get('abi')) is not int or caps['abi'] != 1
            or caps.get('debug_map') != 'CVMD1' or caps.get('remote') != 'DBG1'
            or not isinstance(caps.get('images'), list) or 'CVM2' not in caps['images']
            or not isinstance(caps.get('objects'), list) or 'CVO2' not in caps['objects']
            or not isinstance(caps.get('languages'), list) or 'c' not in caps['languages']
            or not all(isinstance(s, str) for s in caps['languages'])):
        raise ValueError('Incompatible SDK manifest at ' + str(manifest))
    supported = {key: suffix for key, (suffix, tool) in LANGUAGES.items()
                 if key in caps['languages'] and (root/'bin'/(tool + ('.exe' if sys.platform == 'win32' else ''))).is_file()}
    return dict(caps, version=version, root=str(root), languages=supported)
