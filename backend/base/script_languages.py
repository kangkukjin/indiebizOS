"""Local file interpreters. The shell and IBL run the same unmodified source."""
from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import tempfile

INTERPRETERS = {'.py': 'python', '.sh': 'bash', '.js': 'node', '.wl': 'wolframscript'}
TURN_SUFFIXES = {'.py', '.wl'}


def wolfram_path():
    from common.platform_utils import find_binary
    found = find_binary('wolframscript')
    return os.path.abspath(found) if found and os.access(found, os.X_OK) else None


def wolfram_identity(executable=None):
    """Observe the CLI without starting or licensing a kernel during planning."""
    path = executable or wolfram_path()
    if not path or not os.path.isfile(path) or not os.access(path, os.X_OK):
        return {'interpreter': 'wolframscript', 'environment_fingerprint': 'missing'}
    real = Path(path).resolve()
    stat = real.stat()
    stamp = f'{real}:{stat.st_size}:{stat.st_mtime_ns}'
    return {'interpreter': str(path), 'environment_fingerprint': sha256(stamp.encode()).hexdigest()}


def wolfram_command(interpreter, source, input_path):
    return [interpreter, '-local', '-file', str(source), str(input_path)]


@contextmanager
def registered_command(interpreter, source, stdin):
    """Keep user data off argv. Only a private input file name crosses into WL."""
    if Path(source).suffix.lower() != '.wl':
        yield [interpreter, str(source)], stdin
        return
    with tempfile.TemporaryDirectory(prefix='indiebiz-wl-') as tmp:
        path = Path(tmp) / 'input.json'
        path.write_text(stdin or '{}', encoding='utf-8')
        yield wolfram_command(interpreter, source, path), None
