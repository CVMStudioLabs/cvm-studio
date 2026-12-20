"""Read the same SDK release identifier used by the C compiler."""
from pathlib import Path
import re

# Use a narrow SemVer subset that also fits native package version fields.
NUMBER = r'(?:0|[1-9][0-9]*)'
FORMAT = re.compile(rf'{NUMBER}\.{NUMBER}\.{NUMBER}(?:-(?:dev|alpha|beta|rc)\.{NUMBER})?')


def read_version(sdk):
    header = Path(sdk)/'include/cvm_version.h'
    definitions = re.findall(r'^#define CVM_VERSION (.*)$', header.read_text(encoding='ascii'), re.M)
    if len(definitions) != 1 or not re.fullmatch(r'"' + FORMAT.pattern + '"', definitions[0]):
        raise ValueError('Invalid SDK version in ' + str(header))
    return definitions[0][1:-1]
