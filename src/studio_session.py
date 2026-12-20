"""Editor and simulator session. This module also runs without a terminal."""
from dataclasses import dataclass
from functools import cached_property
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import shlex
import time
import subprocess
import tempfile

from cvmproject import (BIN, SDK, SOURCES, catalog, local_settings, merge_settings, project,
                        project_data, read_settings, render_oled, require, user_directory,
                        validate_project)

EXAMPLES = {
    'thermometer': ('Pico 2, TMP102 and OLED', 'simulation/thermometer.c'),
    'tmp102': ('TMP102 temperature sensor', 'peripherals/tmp102.c'),
    'weather': ('Sensor, disconnect and OLED', 'simulation/weather.c'),
    'counter': ('Two C files and a header', 'counter/main.c'),
    'hello': ('Console output', 'simulation/hello.c'),
    'blink': ('Blink twice', 'simulation/blink.c'),
    'led': ('Toggle the board LED', 'simulation/led.c'),
    'timer': ('Virtual delay', 'simulation/timer.c'),
    'events': ('Inject a debugger event', 'hal/events.c'),
    'emc2101': ('Temperature sensor', 'peripherals/temperature.c'),
    'ssd1306': ('OLED greeting', 'simulation/display.c'),
    'desktop': ('Desktop VM program', 'desktop/main.c'),
    'resistor': ('Desktop VM: resistor color codes', 'desktop/resistor/project.json'),
    'parts': ('Desktop VM: parts shopping list', 'desktop/parts/project.json'),
    'maze': ('Desktop VM: shortest path', 'desktop/maze/project.json'),
}

if '.bas' in SOURCES and (SDK/'examples/basic/project.json').is_file():
    EXAMPLES['basic'] = ('BASIC and C functions', 'basic/project.json')


def save_json(path, data):
    text = json.dumps(data, indent=2, ensure_ascii=False) + '\n'
    require(len(text.encode()) <= 16384, 'Settings file too large')
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temp = Path(output.name)
    try:
        temp.write_bytes(text.encode())
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def defaults():
    path = user_directory()/'settings.json'
    if not path.exists():
        save_json(path, dict(board='vm', build_type='Debug', build=dict(flags=['-Wall'])))
    return read_settings(path)


def board_defaults(data):
    """Drop unused service wrappers in every generated board configuration."""
    if data.get('board', 'vm') != 'vm':
        flags = data.setdefault('build', {}).setdefault('flags', [])
        require(isinstance(flags, list), 'Compiler flags must be a list')
        if '--gc-sections' not in flags:
            flags.append('--gc-sections')


def new_project(folder, target=None, mode=None, sources=None):
    """Snapshot user defaults. A requested starting target takes precedence."""
    settings = defaults()
    if target:
        settings['board'] = target
    if mode:
        settings['build_type'] = mode
    board = settings.get('board', 'vm')
    board_defaults(settings)
    template = 'desktop' if board == 'vm' else 'hello'
    # Stage the project so malformed defaults cannot leave a partial project.
    require(not folder.exists(), 'Choose a new project directory')
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as work:
        stage = Path(work)/'project'
        path = create(template, stage) if sources is None else import_project(stage, sources)
        data = json.loads(path.read_text(encoding='utf-8'))
        data['board'] = board
        board_defaults(data)
        save_json(path, data)
        save_json(local_settings(path), settings)
        project(str(path), catalog(SDK))
        path.parent.rename(folder)
    return folder/'project.json'


def create(name, folder):
    """Copy a starter into a new directory. Never edit SDK examples in place."""
    examples = SDK / 'examples'
    source = examples / EXAMPLES[name][1]
    if source.name == 'project.json':
        # Copy only declared members. An SDK checkout may also have local
        # settings, editor recovery files or builds alongside the example.
        data = json.loads(source.read_text(encoding='utf-8'))
        root = source.parent.resolve()
        plan = validate_project(root, data, catalog(SDK))
        folder.mkdir(parents=True)
        for member in plan.sources + plan.headers:
            dest = folder/member.relative_to(root)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(member, dest)
        return Path(shutil.copyfile(source, folder/'project.json'))
    folder.mkdir(parents=True)
    shutil.copyfile(source, folder / source.name)
    path = folder / 'project.json'
    data = dict(schema=1, board='sim-pico2', source=source.name,
                devices={}, requires=[], pins=[], trace=None)
    if name in ('weather', 'thermometer'):
        data = json.loads(source.with_suffix('.json').read_text(encoding='utf-8'))
        shutil.copyfile(source.with_suffix('.trace'), folder/(name + '.trace'))
    elif name == 'desktop':
        data.update(board='vm', build_type='Debug', build=dict(flags=['-Wall']))
    elif name == 'counter':
        data['build'] = dict(sources=['counter.c'], headers=['counter.h'])
        for filename in ('counter.c', 'counter.h'):
            shutil.copyfile(source.parent / filename, folder / filename)
    elif name in ('tmp102', 'emc2101', 'ssd1306'):
        item = catalog(SDK)[name]
        if name == 'ssd1306':
            data['oled_address'] = 0x3d
        data.update(devices={name: item['version']}, requires=item['requires'])
    else:
        data['requires'] = {'blink': ['CVM_GPIO_TOGGLE', 'CVM_DELAY_MS'],
                            'timer': ['CVM_MILLIS', 'CVM_DELAY_MS'],
                            'events': ['CVM_EVENT_POLL'],
                            'led': ['CVM_GPIO_TOGGLE']}.get(name, [])
    board_defaults(data)
    save_json(path, data)
    return path


def recovery_path(local, source):
    name = hashlib.sha256(str(source).encode()).hexdigest()
    return local.parent/('recover-' + name + '.txt')


class Buffer:
    def __init__(self, path):
        self.path = path
        self.untitled = False
        self.points = set()
        self.original = path.read_bytes()
        raw = self.original.decode('utf-8')
        self.saved_eol = self.eol = '\r\n' if '\r\n' in raw else '\n'
        self.saved = self.text = raw.replace('\r\n', '\n')
        self.pos = self.top = self.left = 0
        self.history = []

    @cached_property
    def execution(self):
        return RunSettings()

    @property
    def dirty(self):
        return self.text != self.saved or self.eol != self.saved_eol

    @property
    def location(self):
        return (self.text.count('\n', 0, self.pos),
                self.pos - self.text.rfind('\n', 0, self.pos) - 1)

    def goto(self, row, col):
        lines = self.text.split('\n')
        row = max(0, min(row, len(lines) - 1))
        self.pos = sum(len(s) + 1 for s in lines[:row]) + max(0, min(col, len(lines[row])))

    def edit(self, value='', before=0, after=0):
        start = max(0, self.pos - before)
        self.history.append((self.text, self.pos))
        del self.history[:-100]
        self.text = self.text[:start] + value + self.text[self.pos + after:]
        self.pos = start + len(value)

    def check(self):
        require(self.path.read_bytes() == self.original,
                self.path.name + ' changed on disk. Compare with disk or reopen before saving or building.')

    def save(self):
        if self.dirty:
            data = self.text.replace('\n', self.eol).encode('utf-8')
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as out:
                temp = Path(out.name)
                try:
                    out.write(data)
                    out.close()
                    shutil.copymode(self.path, temp)
                    self.check()
                    os.replace(temp, self.path)
                finally:
                    if temp.exists():
                        temp.unlink()
            self.saved_eol = self.eol
            self.original, self.saved = data, self.text


@dataclass
class Diagnostic:
    path: Path
    row: int
    col: int
    message: str


def diagnostics(log):
    for line in log.splitlines():
        match = re.match(r'^(.+?):(\d+)(?::(\d+))?: (.+)$', line)
        if match:
            path, row, col, message = match.groups()
            yield Diagnostic(Path(path), int(row), int(col or 1), message)


def decode(output):
    return output.decode('utf-8', errors='replace')


@dataclass
class RunSettings:
    """Per-document Desktop VM inputs. Only mode and interactive may be restored."""
    mode: str = ''
    interactive: bool = False
    stdin: str = ''
    arguments: str = ''


def include_dirs(plan):
    return tuple(Path(flag[2:]) for flag in plan.flags if flag.startswith('-I'))


def local_includes(source, text, edits, root=None, directories=()):
    """Yield quoted dependencies once, following the current editor text."""
    pending = [(source, text, 0)]
    seen = {source}
    while pending:
        parent, text, depth = pending.pop()
        if depth >= 24:
            continue
        for name in re.findall(r'^[ \t]*#[ \t]*include\s*"([^"\n]+)"', text, re.M):
            try:
                path = next(((folder/name).resolve() for folder in (parent.parent, *directories)
                             if (folder/name).is_file()), None)
                if path is None or path in seen:
                    continue
                seen.add(path)
                if root is not None and root not in path.parents:
                    continue
                content = edits[path] if path in edits else path.read_text(encoding='utf-8')
                yield path, content
                pending.append((path, content, depth+1))
            except (OSError, ValueError, RuntimeError):
                # The compiler reports unreadable include paths.
                continue


class Documents:
    """Open tabs have their own order and lifetime, independent of build inputs."""

    project = False
    plan = None
    local = None

    def __init__(self, members=()):
        self.issues = []
        self.buffers = list(members)
        self.documents = list(self.buffers)
        self.active = 0

    def show(self, buf):
        if buf not in self.documents:
            self.documents.append(buf)
        self.active = self.documents.index(buf)
        return buf

    def open_file(self, path):
        path = path.resolve()
        for buf in self.documents + self.buffers:
            if buf.path == path:
                return self.show(buf)
        return self.show(Buffer(path))

    def close_file(self, buf):
        require(not buf.dirty, 'Save or discard changes before closing')
        current = self.documents[self.active]
        self.documents.remove(buf)
        self.active = (self.documents.index(current) if current in self.documents
                       else max(0, min(self.active, len(self.documents)-1)))

    def title(self, buf):
        if buf in self.buffers:
            return buf.path.relative_to(self.path.parent).as_posix()
        return buf.path.name


class Session(Documents):
    project = True

    def __init__(self, path):
        self.path = path.resolve()
        self.local = local_settings(self.path)
        self.original_settings = self.settings_bytes()
        self.data = project_data(self.path)
        self.plan = validate_project(self.path.parent, self.data, catalog(SDK))
        self.manifest = Buffer(self.path)
        super().__init__([Buffer(p) for p in self.plan.sources + self.plan.headers])
        self.reset()

    def settings_bytes(self):
        return self.local.read_bytes() if self.local.exists() else None

    def check_settings(self):
        self.manifest.check()
        require(self.settings_bytes() == self.original_settings,
                'Local settings changed on disk. Reopen the project.')

    def load(self):
        self.check_settings()
        return project(str(self.path), catalog(SDK))

    def shared_data(self):
        """Prepare a portable board and toolchain configuration for review."""
        self.check_settings()
        shared = json.loads(self.manifest.saved)
        for key in ('board', 'devices', 'pins', 'requires', 'trace', 'oled_address'):
            if key in self.data:
                shared[key] = self.data[key]
        shared['build'] = self.data.get('build', {}).copy()
        validate_project(self.path.parent, shared, catalog(SDK))
        return shared

    def share(self, reviewed):
        """Publish only reviewed fields. Keep execution preferences local."""
        require(self.shared_data() == reviewed, 'Settings changed. Review the configuration again.')
        self.update_membership(reviewed)
        # Until this cleanup succeeds the old overrides still select the same plan.
        if self.original_settings is not None:
            local = read_settings(self.local)
            save_json(self.local, {k: local[k] for k in ('build_type', 'execution') if k in local})
            self.original_settings = self.settings_bytes()

    def update(self, data):
        self.check_settings()
        plan = validate_project(self.path.parent, data, catalog(SDK))
        settings = {k: v for k, v in data.items() if k not in ('source', 'schema', 'build')}
        build = {k: v for k, v in data.get('build', {}).items() if k not in ('sources', 'headers')}
        # Explicit defaults must override any library list in the shared manifest.
        if 'libraries' in json.loads(self.manifest.saved).get('build', {}) and 'libraries' not in build:
            build['libraries'] = plan.libraries
        settings['build'] = build
        require(not self.local.parent.is_symlink(), 'Choose a regular .cvmstudio directory')
        save_json(self.local, settings)
        self.original_settings = self.settings_bytes()
        self.data, self.plan = data, plan
        self.reset()

    def configure(self, build_type, board):
        self.update(dict(self.data, build_type=build_type, board=board))

    def update_membership(self, data):
        self.check_settings()
        current = merge_settings(data, read_settings(self.local)) if self.local.exists() else data
        plan = validate_project(self.path.parent, current, catalog(SDK))
        text = json.dumps(data, indent=2, ensure_ascii=False) + '\n'
        require(len(text.encode()) <= 16384, 'Project file too large')
        self.manifest.text = text
        self.manifest.save()
        self.data, self.plan = current, plan
        self.reset()

    def create_files(self, files, member=True):
        """Publish a whole module with one manifest change. Never replace a file."""
        self.check_settings()
        root = self.path.parent
        data = json.loads(self.manifest.saved)
        paths = []
        for name in files:
            path = root/name
            require(path.parent == root and not path.exists() and not path.is_symlink(),
                    'Choose a new filename: ' + name)
            require(path not in [b.path for b in self.buffers + self.documents], 'Already open')
            if member:
                require(path.suffix in SOURCES + ('.h',), 'Only supported sources and headers are project members')
                key = 'sources' if path.suffix in SOURCES else 'headers'
                data.setdefault('build', {}).setdefault(key, []).append(name)
            paths.append(path)
        created = []
        try:
            for path in paths:
                with path.open('x', encoding='utf-8') as handle:
                    created.append(path)
                    handle.write(files[path.name])
            buffers = [Buffer(path) for path in paths]
            if member:
                self.update_membership(data)
        except Exception:
            for path in created:
                path.unlink(missing_ok=True)
            raise
        if member:
            by_path = {b.path: b for b in self.buffers + buffers}
            self.buffers = [by_path[p] for p in self.plan.sources + self.plan.headers]
        for buf in buffers:
            self.show(buf)

    def change_file(self, action, path, destination=None):
        """Change membership without deleting a removed file from disk."""
        self.check_settings()
        root = self.path.parent
        old = path.resolve()
        new = destination.resolve() if destination else old
        require(root in old.parents and root in new.parents, 'Choose a file in this project')
        require(old.suffix in SOURCES + ('.h',) and old.suffix == new.suffix,
                'Use a supported source or header and keep its extension')
        require(not path.is_symlink() and not (destination and destination.is_symlink()),
                'Choose a regular file')
        data = json.loads(self.manifest.saved)
        key = 'sources' if old.suffix in SOURCES else 'headers'
        names = data.setdefault('build', {}).setdefault(key, [])
        relative = new.relative_to(root).as_posix()
        files = self.plan.sources + self.plan.headers
        if action in ('add', 'create'):
            require(old not in files, 'Already in project')
            names.append(relative)
        elif action in ('rename', 'remove'):
            require(old in files, 'File is outside this project')
            if old == self.plan.sources[0]:
                require(action == 'rename', 'Keep the primary source in the project')
                data['source'] = relative
            else:
                index = next(i for i, name in enumerate(names) if (root/name).resolve() == old)
                if action == 'rename':
                    names[index] = relative
                else:
                    names.pop(index)
        else:
            raise ValueError('Unknown file operation')
        self.save()
        if action == 'create':
            old.touch(exist_ok=False)
        elif action == 'rename':
            require(not new.exists(), 'Destination already exists')
            old.rename(new)
        try:
            if action == 'add':
                old.read_text(encoding='utf-8')
            self.update_membership(data)
        except Exception:
            if action == 'create':
                old.unlink()
            elif action == 'rename':
                new.rename(old)
            raise
        kept = {buf.path: buf for buf in self.buffers + self.documents}
        if action == 'rename':
            kept[new] = kept.pop(old)
            kept[new].path = new
        self.buffers = [kept.get(p) or Buffer(p) for p in self.plan.sources + self.plan.headers]
        if action != 'remove':
            self.open_file(new)

    def reset(self):
        self.build = self.console = self.runtime = self.display = ''
        self.snapshot = []
        self.pixels = b''
        self.resources = {}
        self.artifact = None
        self.issues = []
        self.issue = -1

    def save(self):
        for buf in self.buffers:
            buf.check()
        for buf in self.buffers:
            if buf.dirty:
                buf.save()
                # Automatic saves also commit edits. Invalidate before launching a guest.
                if not self.local.parent.is_symlink():
                    try:
                        recovery_path(self.local, buf.path).unlink(missing_ok=True)
                    except OSError:
                        pass  # Recovery verifies the base digest independently.

    def jump(self):
        if not self.issues:
            return 'No source diagnostics'
        self.issue = (self.issue + 1) % len(self.issues)
        item = self.issues[self.issue]
        for index, buf in enumerate(self.buffers):
            if item.path == buf.path:
                if buf in self.documents:
                    self.active = self.documents.index(buf)
                buf.goto(item.row - 1, item.col - 1)
                return item.message
        return '%s:%d %s' % (item.path.name, item.row, item.message)

    def outputs(self, clean=False):
        return self.output_files(self.path.parent, clean)

    def output_files(self, root, clean):
        stem = root/self.plan.output
        dest = stem.parent/self.plan.build_type
        require(root in dest.resolve().parents, 'Output directory outside project')
        image = dest/(stem.name + '.cvm')
        receipt = image.with_suffix('.cvm.json')
        files = [image, image.with_suffix('.cvmd')]
        for path in [*files, receipt]:
            require(not path.is_symlink(), 'Refusing linked output ' + str(path))
        hashes = json.loads(receipt.read_text('utf-8')) if receipt.exists() else {}
        require(not receipt.exists() or (isinstance(hashes, dict) and image.name in hashes and
                set(hashes) <= {p.name for p in files}), 'Invalid build receipt')
        for path in files:
            if path.exists():
                expected = hashes.get(path.name)
                # During publication each file may still be the previous
                # version or already be the newly verified one.
                allowed = expected if isinstance(expected, list) else [expected]
                require(len(allowed) <= 2 and hashlib.sha256(path.read_bytes()).hexdigest() in allowed,
                        'Move unrecognized or modified output first: ' + str(path))
        if clean:
            for path in [*files, receipt]:
                if path.exists():
                    path.unlink()
        return image, receipt

    def build_summary(self, started, failed=False):
        self.issues = list(diagnostics(self.build))
        warnings = sum('warning:' in item.message.lower() for item in self.issues)
        # Linker and verifier failures may have no source location.
        errors = sum('error:' in line.lower() or line.startswith(('undefined symbol:', 'duplicate symbol:'))
                     for line in self.build.splitlines())
        if failed and not errors:
            errors = 1
        self.build += '\nBuild time %.3f s   %d warnings   %d errors   %d source diagnostics\n' % (
            time.monotonic() - started, warnings, errors, len(self.issues))

    def execute(self, action, debug=None, run=subprocess.run, input_data=b'', arguments=''):
        """Build every time. Only a freshly verified image reaches either runner."""
        self.reset()
        require(self.load() == self.plan, 'Project changed. Reopen before building.')
        require(action != 'debug' or self.plan.debuggable,
                'Select Debug before starting the debugger')
        if action == 'clean':
            self.outputs(clean=True)
            return 'Clean complete'
        if action == 'rebuild':
            # Every build starts from scratch in a new temporary directory.
            # Preserve the last verified output through save and compilation.
            action = 'build'
        self.save()
        started = time.monotonic()
        self.build = self.plan.build_type + ' build for ' + self.plan.options[1] + '\n'
        self.build += 'Sources: ' + ', '.join(p.name for p in self.plan.sources) + '\n'
        with tempfile.TemporaryDirectory(prefix='cvmstudio-') as folder:
            image = Path(folder) / (Path(self.plan.output).name + '.cvm')
            vm = [BIN/'cvm', *self.plan.options]
            build = self.plan.compile(image)
            if self.plan.desktop:
                args = shlex.split(arguments) if action in ('run', 'debug') else []
                require(len(args) <= 64 and len(arguments.encode()) <= 2048,
                        'Use up to 64 arguments and 2048 bytes')
                header = ['#define CVM_ARGC %d' % len(args)]
                for i, arg in enumerate(args):
                    literal = ''.join('\\%03o' % byte for byte in arg.encode())
                    header.append('#define CVM_ARG_%d "%s"' % (i, literal))
                (image.parent/'cvm_args.h').write_text('\n'.join(header) + '\n', encoding='ascii')
                build.insert(build.index(self.plan.sources[0]), '-I' + str(image.parent))
            for command in (build, vm + ['--verify', '--resources', image]):
                result = run(command, capture_output=True, stdin=subprocess.DEVNULL)
                self.build += decode(result.stderr)
                if result.returncode:
                    self.build_summary(started, failed=True)
                    return 'Build failed'
            self.resources = dict(line.split() for line in decode(result.stdout).splitlines())
            self.build += 'Verified ' + self.resources['checksum'] + '\n' + decode(result.stdout)
            self.build_summary(started)
            if action == 'build':
                artifact, receipt = self.outputs()
                dest = artifact.parent
                hashes = {}
                dest.mkdir(parents=True, exist_ok=True)
                # Publish only verified outputs. Run and Debug always use fresh images.
                with tempfile.TemporaryDirectory(dir=dest) as stage:
                    for file in (image.with_suffix('.cvmd'), image):
                        if file.exists():
                            shutil.copy2(file, stage)
                            hashes[file.name] = hashlib.sha256(file.read_bytes()).hexdigest()
                    # Write the transition receipt before touching any output.
                    # Clean and retry can recognize either side after a crash.
                    files = [artifact.with_suffix('.cvmd'), artifact]
                    transition = {}
                    for file in files:
                        variants = []
                        if file.exists():
                            variants.append(hashlib.sha256(file.read_bytes()).hexdigest())
                        if file.name in hashes:
                            variants.append(hashes[file.name])
                        if variants:
                            transition[file.name] = variants
                    self.outputs()  # Recheck ownership after staging.
                    save_json(receipt, transition)
                    for file in files:
                        if file.name in hashes:
                            os.replace(Path(stage)/file.name, file)
                        elif file.exists():
                            file.unlink()
                    save_json(receipt, hashes)
                self.artifact = dest/image.name
                self.build += 'Built ' + str(self.artifact) + '\n'
                return 'Build passed'
            if action == 'debug':
                command = [BIN/'cvmdbg', '--tui', *self.plan.options]
                if input_data:
                    fixture = Path(folder)/'stdin'
                    fixture.write_bytes(input_data)
                    command.extend(['--input', fixture])
                status, output = debug([*command, image])
                self.console = decode(output)
                return 'Debugger exit %d' % status
            snapshot = Path(folder)/'board.state'
            if not self.plan.desktop:
                vm.extend(['--snapshot', snapshot])
            started = time.monotonic()
            result = run(vm + ['--budget', str(self.plan.budget), image],
                         input=input_data, capture_output=True)
            self.build += 'Run time %.3f s\n' % (time.monotonic() - started)
            self.console = decode(result.stdout)
            self.runtime = decode(result.stderr)
            if not self.runtime and snapshot.exists():
                for record in snapshot.read_bytes().split(b'\x1e')[1:]:
                    key, value = record.decode('ascii').strip().split(' ', 1)
                    self.snapshot.append((key, value))
                    if key == 'oled':
                        self.pixels = bytes.fromhex(value)
                        self.display = render_oled(self.pixels)
            return 'Guest exit %d' % result.returncode


class SingleFile(Session):
    """Use the same compiler, verification and runner with private artifacts."""
    project = False

    def __init__(self, buf, scratch, mode='Debug', options=None):
        Documents.__init__(self, [buf])
        self.path = buf.path
        self.scratch = scratch
        options = options or {}
        build = options.get('build', {})
        config = dict(board='vm', devices={}, pins=[], trace=None, requires=[],
                      build_type=mode, source=buf.path.name,
                      build={key: build[key] for key in ('flags', 'defines') if key in build})
        self.plan = validate_project(buf.path.parent, config, {})
        self.reset()

    def load(self):
        return self.plan

    def save(self):
        buf = self.buffers[0]
        if buf.untitled:
            # Keep the original empty baseline for prompting and recovery.
            buf.path.write_bytes(buf.text.encode('utf-8'))
        else:
            buf.check()
            buf.save()

    def outputs(self, clean=False):
        # Namespace artifacts even when two open files share the same basename.
        key = hashlib.sha256(str(self.path).encode()).hexdigest()
        return self.output_files(self.scratch/key, clean)


def import_project(folder, sources):
    """Stage an independent desktop project from named UTF-8 source snapshots."""
    require(sources and not folder.exists(), 'Choose sources and a new project directory')
    seen = set()
    files = {'sources': [], '.h': []}
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as work:
        root = Path(work)/'project'
        root.mkdir()
        for name, content in sources:
            suffix = Path(name).suffix
            require(Path(name).name == name and suffix in SOURCES + ('.h',), 'Choose sources and headers')
            require(name.casefold() not in seen, 'Duplicate filename: ' + name)
            seen.add(name.casefold())
            files['.h' if suffix == '.h' else 'sources'].append(name)
            content.decode('utf-8')
            (root/name).write_bytes(content)
        require(files['sources'], 'Include at least one source')
        data = dict(schema=1, board='vm', source=files['sources'][0], devices={},
                    requires=[], pins=[], trace=None, build_type='Debug',
                    build=dict(sources=files['sources'][1:], headers=files['.h']))
        save_json(root/'project.json', data)
        Session(root/'project.json')
        root.rename(folder)
    return folder/'project.json'
