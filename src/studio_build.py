"""Native Windows bridge for the Studio project flag subset and SDK archives."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

BIN = (Path(sys.executable).parent/'sdk/bin' if getattr(sys, 'frozen', False)
       else Path(__file__).resolve().parent)
if getattr(sys, 'frozen', False) and os.getenv('CVM_SDK_ROOT'):
    BIN = Path(os.environ['CVM_SDK_ROOT'])/'bin'
ROOT = BIN.parent
SDK = ROOT / 'share/cvm' if (ROOT / 'share/cvm').is_dir() else ROOT


def stage(name, args, data=b''):
    return subprocess.run([BIN/name, *args], input=data, stdout=subprocess.PIPE,
                          check=True).stdout


def compile_unit(source, flags, folder, debug, sites=True):
    if source.suffix == ".bas":
        options = [s for s in flags if s in ("-O0", "-O1", "-O2", "-mcvm1", "-mcvm2")]
        return stage("cvmbasic", (["-g"] if debug else []) + options + [source.as_posix()])
    # Forward slashes keep the same include and source-map paths on every host.
    locations = (folder/'locations').as_posix()
    include = ['-I' + Path(s[2:]).as_posix() for s in flags if s.startswith('-I')]
    include.extend(s for s in flags if s.startswith('-D'))
    source_text = stage('cvmpp', [source.as_posix(), (SDK/'include').as_posix(),
                                  locations, *include])
    tokens = stage('cvmscan', [], source_text)
    symbols = ['-g'] if debug else []
    mapping = ['--link-locations'] if sites else []
    tree = stage('cvmparse', [*symbols, *mapping, '--locations', locations], tokens)
    options = [s for s in flags if s in ('-Werror', '-O0', '-O1', '-O2', '-mcvm1', '-mcvm2')]
    if '-Wall' in flags or '-Wshadow' in flags:
        options.append('-Wshadow')
    return stage('cvmgen', [*symbols, '-O0' if debug else '-O2', *options], tree)


def build(args, folder):
    if args[0] == '--archive':
        flags = ['-DCVM_NO_FLOAT'] if os.getenv('CVM_FLOAT') == 'OFF' else []
        if Path(args[1]).name == 'libfixed_hal.cva':
            flags.append('-DCVM_FIXED_HAL')
        objects = [compile_unit(Path(name), flags, folder, False, sites=False) for name in args[2:]]
        Path(args[1]).write_bytes(b'CVA1\n' + b''.join(objects))
        return
    image = Path(args[-1])
    flags = args[:-2]
    debug = '-g' in flags
    inputs = []
    for source in flags:
        if source.startswith('-'):
            continue
        obj = folder / ('unit%d.cvo' % len(inputs))
        obj.write_bytes(compile_unit(Path(source), flags, folder, debug))
        inputs.append(obj)
    dirs = [Path(s[2:]) for s in flags if s.startswith('-L')] + [ROOT/'lib']
    for name in (s[2:] for s in flags if s.startswith('-l')):
        for directory in dirs:
            archive = directory / ('lib' + name + '.cva')
            if archive.is_file():
                inputs.append(archive)
                break
        else:
            sys.exit('library not found: ' + name)
    target = next((s for s in reversed(flags) if s.startswith('-mcvm')), '-mcvm2')
    gc = ['--gc-sections'] if '--gc-sections' in flags else []
    symbols = ['-g', image.with_suffix('.cvmd')] if debug else []
    image.write_bytes(stage('cvmld', [target, *gc, *symbols, *inputs]))


def main():
    if sys.argv[1:] == ['--version']:
        from cvmproject import VERSION
        print('CVM ' + VERSION)
        return
    try:
        with tempfile.TemporaryDirectory() as scratch:
            build(sys.argv[1:], Path(scratch))
    except (OSError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))


if __name__ == '__main__':
    main()
