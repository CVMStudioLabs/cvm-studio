"""Use a detached Studio client with an independently located SDK."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sdk = Path(sys.argv[1]).resolve()
source = Path(__file__).resolve().parents[2]/'src'
with tempfile.TemporaryDirectory(prefix='separate studio ') as tmp:
    root = Path(tmp)
    for path in [*source.glob('studio_*.py'), source/'cvmstudio.py', source/'cvmproject.py']:
        shutil.copy(path, root)
    env = dict(os.environ, CVM_SDK_ROOT=str(sdk))
    command = [sys.executable, root/'cvmstudio.py']
    def run(*args):
        return subprocess.check_output([*command, *args], text=True, env=env, cwd=root)
    caps = json.loads(run('--capabilities'))
    assert Path(caps['root']) == sdk and caps['languages'] == {'c': '.c', 'basic': '.bas'}
    assert caps['debug_map'] == 'CVMD1' and caps['abi'] == 1
    run('--new', 'basic', root/'starter')
    manifest = root/'starter/project.json'
    assert manifest.is_file()
    subprocess.run([sys.executable, '-c', """
from pathlib import Path
from studio_session import Session, import_project
p = Session(Path('starter/project.json').resolve())
assert p.execute('run') == 'Guest exit 0', p.build
assert p.console.strip() == '42'
p.change_file('rename',p.plan.sources[0],p.path.parent/'other.bas')
assert p.execute('run') == 'Guest exit 0', p.build
p.configure('Release', 'vm')
assert p.execute('run') == 'Guest exit 0', p.build
q = Session(import_project(Path('copy').resolve(), [(f.name, f.read_bytes()) for f in p.plan.sources]))
assert q.execute('run') == 'Guest exit 0', q.build
"""], check=True, cwd=root, env=env)
    fake = root/'incompatible'
    (fake/'include').mkdir(parents=True)
    (fake/'include/cvm_version.h').write_text('#define CVM_VERSION "1.0.0"\n')
    (fake/'sdk.json').write_text('{"schema": 999}')
    bad = subprocess.run([*command, '--sdk', fake, '--capabilities'], cwd=root, env=env,
                         text=True, capture_output=True)
    assert bad.returncode and 'Incompatible SDK' in bad.stderr, bad
    env['CVM_SDK_ROOT'] = str(fake)
    assert json.loads(run('--sdk', sdk, '--capabilities')) == caps
