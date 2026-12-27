"""Common JSON persistence with atomic replacement and Windows retries."""
import json

from deploy.atomic import atomic_write


def read_json(path):
    with path.open('r', encoding='utf-8') as stream:
        return json.load(stream)


def write_json(path, data, *, indent=2, trailing_newline=False,
               keep_temporary=False, windows_attempts=None):
    text = json.dumps(data, ensure_ascii=False, indent=indent)
    atomic_write(str(path), text + ('\n' if trailing_newline else ''),
                 keep_temporary=keep_temporary, windows_attempts=windows_attempts)
