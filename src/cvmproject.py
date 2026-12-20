"""Project loading and argument construction shared by Studio and the lab."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys

from studio_sdk import locate, describe

ROOT, SDK = locate()
BIN = ROOT/'bin'
CAPABILITIES = describe(ROOT, SDK)
VERSION = CAPABILITIES['version']
SOURCES = tuple(CAPABILITIES['languages'].values())
SOURCE_FILTER = " ".join("*"+suffix for suffix in (*SOURCES, ".h"))

# Only the host can select executable models and switches. Manifests are data.
MODELS = {
    'tmp102': ('CvmSimTmp102', 0x48, 'sensors/tmp102.h', ['CVM_I2C_RECEIVE'],
               ['--tmp102', '23']),
    'emc2101': ('CvmSimEmc2101', 0x4c, 'sensors/emc2101.h', ['CVM_I2C_READ'],
                ['--emc2101', '23']),
    'ssd1306': ('CvmSimOled', 0x3c, 'displays/ssd1306.h', ['CVM_I2C_SEND'],
                ['--ssd1306']),
}
BOARDS = {'sim': {0, 5}, 'sim-feather': {2, 3, 7}, 'sim-pico2': {4, 5, 25},
          'sim-f446re': {5, 13}}
SERVICES = {'CVM_' + name for name in (
    'I2C_READ I2C_WRITE I2C_RECEIVE I2C_SEND GPIO_READ GPIO_CLEAR GPIO_SET '
    'GPIO_TOGGLE UART_WRITE MILLIS DELAY_MS SPI_TRANSFER EVENT_POLL '
    'HAL_VERSION HAL_AVAILABLE').split()}
TMP102_INPUT = dict(id='temperature16', unit='1/16degC', min=-640, max=2000, step=1)
TEMPERATURE = dict(id='temperature', unit='degC', min=-64, max=127, step=1)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    result = {}
    for name, value in pairs:
        require(name not in result, 'duplicate field ' + name)
        result[name] = value
    return result


def read(path, fields, optional=()):
    require(path.stat().st_size <= 16384, 'description too large')
    data = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique)
    require(isinstance(data, dict) and set(data).difference(optional) == set(fields.split()),
            'unexpected or missing fields in ' + str(path))
    require(type(data['schema']) is int and data['schema'] == 1, 'unsupported schema')
    return data


def inside(root, name, suffix):
    require(isinstance(name, str) and name.endswith(suffix) and
            not Path(name).is_absolute() and '..' not in Path(name).parts and
            not any(ord(c) < 32 for c in name), 'unsafe path')
    path = (root / name).resolve()
    require(root.resolve() in path.parents and path.is_file(), 'invalid file ' + name)
    return path


def catalog(root):
    entries = {}
    for path in sorted((root / 'libraries').glob('*/device.json')):
        item = read(inside(root, str(path.relative_to(root)), '.json'),
                    'schema id version name bus address requires header library '
                    'model inputs example hardware_verified')
        key = item['id']
        require(key in MODELS and path.parent.name == key and key not in entries,
                'unknown or duplicate model')
        model, address, header, services, _ = MODELS[key]
        require(item['model'] == model and item['bus'] == 'i2c' and
                type(item['address']) is int and item['address'] == address,
                'unsupported model or address for ' + key)
        require(item['version'] == '0.1.0' and item['requires'] == services and
                item['library'] == 'peripherals' and item['header'] == header,
                'unsupported driver, service or version for ' + key)
        require(item['hardware_verified'] is False and isinstance(item['name'], str)
                and item['name'].isprintable(), 'invalid device metadata')
        expected = {'emc2101': [TEMPERATURE], 'tmp102': [TMP102_INPUT]}
        require(item['inputs'] == expected.get(key, []),
                'incompatible controls')
        inside(root / 'include', header, '.h')
        inside(root, item['example'], '.c')
        entries[key] = item
    require(entries, 'empty device catalog')
    return entries


def settings_directory(parent, prefix=''):
    """Move the old directory once, keeping existing Studio settings authoritative."""
    current = parent/(prefix + 'cvmstudio')
    if current.exists() or current.is_symlink():
        return current
    legacy = parent/(prefix + 'cvmbench')
    if legacy.is_dir() and not legacy.is_symlink():
        try:
            legacy.rename(current)
        except OSError as error:
            # Another Studio process may have completed the migration.
            if not current.is_dir() or current.is_symlink():
                raise OSError(f'Could not move {legacy} to {current}. '
                              f'Check directory permissions. {error}') from error
    return current


def user_directory():
    if sys.platform == 'win32':
        parent = Path(os.environ.get('APPDATA') or Path.home()/'AppData/Roaming')
    elif sys.platform == 'darwin':
        parent = Path.home()/'Library/Application Support'
    else:
        parent = Path.home()/'.config'
    return settings_directory(parent)


def local_settings(path):
    # Arbitrary manifest names can share a directory with project.json.
    name = 'settings.json' if path.name == 'project.json' else path.name + '.settings.json'
    return settings_directory(path.parent, '.')/name


def read_settings(path):
    require(path.stat().st_size <= 16384, 'Settings file too large')
    data = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique)
    require(isinstance(data, dict) and set(data) <= {
        'board', 'build_type', 'execution', 'oled_address', 'build', 'devices', 'pins', 'requires', 'trace'
    }, 'Invalid settings in ' + str(path))
    build = data.get('build', {})
    require(isinstance(build, dict) and not {'sources', 'headers'}.intersection(build),
            'Project files belong in the project description')
    return data


def merge_settings(config, settings):
    result = {**config, **settings}
    if 'build' in settings:
        require(isinstance(config.get('build', {}), dict), 'Invalid build fields')
        result['build'] = {**config.get('build', {}), **settings['build']}
    return result


def project_data(path):
    data = read(path, 'schema board source devices requires pins trace', ('build', 'build_type', 'execution', 'oled_address'))
    local = local_settings(path)
    if local.exists():
        data = merge_settings(data, read_settings(local))
    return data


def project(name, entries, catalog_root=SDK):
    if name in entries:
        item = entries[name]
        base = catalog_root
        config = dict(board='sim-pico2', source=item['example'], pins=[],
                      oled_address=0x3d if name == 'ssd1306' else None,
                      devices={name: item['version']}, requires=item['requires'], trace=None)
    else:
        path = (SDK/'examples/simulation'/(name + '.json')
                if name in ('weather', 'thermometer') else Path(name))
        base = path.resolve().parent
        config = project_data(path.resolve())
    return validate_project(base, config, entries)


def validate_project(base, config, entries):
    board = config['board']
    oled = config.get('oled_address')
    if oled is not None:
        require(type(oled) is int and oled in (0x3c, 0x3d) and
                isinstance(config['devices'], dict) and 'ssd1306' in config['devices'],
                'Select SSD1306 and address 60 or 61')
    if board == 'vm':
        require(config['pins'] == [] and config['devices'] == {} and
                config['requires'] == [] and config['trace'] is None,
                'Desktop VM projects cannot bind simulated peripherals or replay traces')
        return build_plan(base, config, ['--target', 'vm'])
    require(board in BOARDS, 'unknown simulation target')
    pins = set(BOARDS[board])
    require(isinstance(config['pins'], list), 'pins must be a list')
    for pin in config['pins']:
        require(type(pin) is int and 0 <= pin <= 31, 'Use a GPIO number from 0 to 31')
        owner = 'another reservation'
        if pin in BOARDS[board]:
            owner = board
            if board == 'sim-pico2':
                owner = {25: 'onboard LED', 4: 'I2C0 SDA', 5: 'I2C0 SCL'}[pin]
        require(pin not in pins, 'GP%d is already assigned to %s' % (pin, owner))
        pins.add(pin)
    available = SERVICES.copy()
    if board in ('sim', 'sim-f446re'):
        available.add('CVM_GPIO_GET')
    require(isinstance(config['requires'], list) and
            set(config['requires']) <= available, 'unavailable HAL service')
    options = ['--target', board]
    addresses = {0x50}
    require(isinstance(config['devices'], dict), 'devices must pin driver versions')
    for key, version in config['devices'].items():
        require(key in entries and version == entries[key]['version'],
                'missing device or incompatible version for ' + key)
        address = oled if key == 'ssd1306' and oled else entries[key]['address']
        require(address not in addresses, 'I2C address conflict')
        addresses.add(address)
        if key == 'ssd1306' and oled:
            options.append('--ssd1306=' + hex(oled))
        else:
            options.extend(MODELS[key][-1])
    if config['trace'] is not None:
        options.extend(['--replay', str(inside(base, config['trace'], '.trace'))])
    return build_plan(base, config, options)


def build_plan(base, config, options):
    build_type = config.get('build_type', 'Debug')
    require(build_type in ('Debug', 'Release'), 'unknown build type')
    build = config.get('build', {})
    require(isinstance(build, dict) and set(build) <= {
        'sources', 'headers', 'includes', 'library_paths', 'libraries', 'flags', 'defines'
    }, 'invalid build fields')
    for values in build.values():
        require(isinstance(values, list) and all(isinstance(v, str) for v in values),
                'build fields must be lists of strings')
    sources = [inside(base, config['source'], SOURCES)]
    sources.extend(inside(base, name, SOURCES) for name in build.get('sources', []))
    headers = [inside(base, name, '.h') for name in build.get('headers', [])]
    require(len(set(sources + headers)) == len(sources + headers), 'duplicate project file')
    flags = list(build.get('flags', []))
    allowed = ('-Wall', '-Wshadow', '-Werror', '-std=c89', '-O0', '-O1',
               '-mcvm1', '-mcvm2', '--gc-sections')
    for flag in flags:
        require(flag in allowed, 'unsupported flag ' + flag)
    for key, prefix in [('includes', '-I'), ('library_paths', '-L')]:
        for name in build.get(key, []):
            directory = (base / name).resolve()
            require(name and name.isprintable() and not Path(name).is_absolute()
                    and '..' not in Path(name).parts and directory.is_dir()
                    and (base == directory or base in directory.parents), 'unsafe directory')
            flags.append(prefix + str(directory))
    for macro in build.get('defines', []):
        require(re.fullmatch(r'[A-Za-z_]\w*(?:=[A-Za-z0-9_.+-]+)?', macro, re.ASCII),
                'Use NAME or NAME=value for a definition')
        flags.append('-D' + macro)
    if config.get('oled_address'):
        require(not any(f.split('=')[0] == '-DCVM_OLED_ADDRESS' for f in flags),
                'Set oled_address instead of defining CVM_OLED_ADDRESS')
        flags.append('-DCVM_OLED_ADDRESS=' + hex(config['oled_address']))
    settings = config.get('execution', {})
    require(isinstance(settings, dict) and set(settings) <= {
        'output', 'budget', 'ram', 'frames', 'registers'}, 'Invalid execution settings')
    output = settings.get('output', 'build/app')
    require(isinstance(output, str) and all(re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_ -]*', s)
                                           for s in output.split('/')), 'Use a relative output stem')
    for key in ('ram', 'frames', 'registers', 'budget'):
        if key in settings:
            n = settings[key]
            require(type(n) is int and 0 < n <= 4294967295, 'Invalid ' + key + ' limit')
            if key != 'budget':
                options.extend(['--' + key, str(n)])
    libraries = build.get('libraries', ['guest'] if config['board'] == 'vm' else ['peripherals'])
    require(all(re.fullmatch('[A-Za-z0-9_]+', lib) for lib in libraries),
            'invalid library name')
    return Project(sources, headers, flags, libraries, options, list(config['devices']), build_type,
                   output, settings.get('budget', 1000000))


@dataclass
class Project:
    sources: list
    headers: list
    flags: list
    libraries: list
    options: list
    devices: list
    build_type: str
    output: str = 'build/app'
    budget: int = 1000000

    @property
    def desktop(self):
        return self.options[1] == 'vm'

    @property
    def debuggable(self):
        return self.build_type == 'Debug'

    def compile(self, image):
        flags = list(self.flags)
        if self.build_type == 'Release':
            flags = ['-O2'] + [f for f in flags if f not in ('-O0', '-O1')]
        else:
            flags.insert(0, '-g')
        driver = ([sys.executable, BIN/'studio_build.py'] if sys.platform == 'win32'
                  else [BIN/'cvmcc'])
        if sys.platform == 'win32' and getattr(sys, 'frozen', False):
            driver = [sys.executable, '--studio-build']
        return [*driver, *flags, *self.sources,
                *('-l' + lib for lib in self.libraries), '-o', image]


def render_oled(pixels):
    """Crop a 128 by 64 monochrome frame to its lit pixels."""
    rows = [''.join('#' if byte & (128 >> bit) else ' '
                    for byte in pixels[y:y+16] for bit in range(8))
            for y in range(0, 1024, 16)]
    lit = [i for i, row in enumerate(rows) if '#' in row]
    if not lit:
        return '(blank)'
    start = min(row.index('#') for row in rows if '#' in row)
    return '\n'.join(row[start:].rstrip() for row in rows[lit[0]:lit[-1]+1])
