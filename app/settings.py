"""Reads the settings. Each can be NAME=value, or NAME_FILE=/path/to/a/file that holds the value, for Docker secrets."""
import os
import re
import sys


class Wrong(Exception):
    """A setting that can't work. Its text says what to do."""


def plainly(kind, e, trace):
    """A wrong setting needs its text, not where in the code it was found."""
    if issubclass(kind, Wrong):
        print(f'MultiSub cannot start: {e}', file=sys.stderr)
    else:
        sys.__excepthook__(kind, e, trace)


sys.excepthook = plainly


def get(name, default=''):
    value, file = os.getenv(name) or '', os.getenv(f'{name}_FILE') or ''
    if value and file:
        raise Wrong(f'{name} and {name}_FILE are both set. Remove one of them.')
    if file:
        try:
            with open(file, encoding='utf-8') as f:
                value = f.read().strip()
        except (OSError, ValueError) as e:
            raise Wrong(f'{name}_FILE could not be read: {e}') from e
    return value.strip() or default


def yes(name, default=False):
    value = get(name).lower()
    if value in ('', 'true', 'false', 'yes', 'no', 'on', 'off', '1', '0'):
        return value in ('true', 'yes', 'on', '1') if value else default
    raise Wrong(f'{name} has to be true or false.')


def number(name, default, least=0.0, kind=float):
    try:
        value = kind(get(name) or default)
    except ValueError:
        value = None
    if value is None or not value >= least:
        raise Wrong(f'{name} has to be a number from {least:g}.')
    return value


def folders(name, default):
    """One or more folders with commas between them, as they are in this container."""
    found = tuple(x.strip().rstrip('/') for x in get(name, default).split(',') if x.strip())
    if not found or not all(x.startswith('/') for x in found):
        raise Wrong(f'{name} has to be folders like {default}.')
    return found


def url(name, default=''):
    value = get(name, default).rstrip('/')
    if value and not re.match(r'https?://[^/]', value):
        raise Wrong(f'{name} has to start with http:// or https://.')
    return value


# --- Paths -------------------------------------------------------------------

def slashes(path):
    """Windows paths with forward slashes."""
    return path.replace('\\', '/') if re.match(r'[A-Za-z]:\\|\\\\', path) else path


def path_map(who=''):
    """[(their folder, ours)] for a player or Radarr / Sonarr that sees the videos in other places. Longest first."""
    name = f'{who.upper()}_PATH_MAP' if who and get(f'{who.upper()}_PATH_MAP') else 'PATH_MAP'
    out = []
    for part in filter(None, (x.strip() for x in get(name).split(','))):
        theirs, sign, ours = (x.strip() for x in part.rpartition('='))
        if not sign or not theirs or not ours.startswith('/'):
            raise Wrong(f'{name} has to look like /their/films=/data/movies,/their/shows=/data/tv')
        out.append((theirs.rstrip('/\\'), ours.rstrip('/')))
    return sorted(out, key=lambda x: -len(x[0]))


def swap(path, pairs):
    for old, new in pairs:
        if path == old or path.startswith(f'{old}/'):
            return new + path[len(old):]
    return path


def ours(path, who=''):
    """Where a path of theirs is for us."""
    return swap(slashes(path), [(slashes(a), b) for a, b in path_map(who)])


def theirs(path, who=''):
    """Where a path of ours is for them."""
    for a, b in sorted(path_map(who), key=lambda x: -len(x[1])):
        if path.startswith(f'{b}/'):
            rest = path[len(b):]
            return a + (rest.replace('/', '\\') if slashes(a) != a else rest)
    return path
