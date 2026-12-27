"""Local map editing uses the same lock and stale-snapshot check in every city."""
from filelock import FileLock

from module.jiangnan.storage.state_store import read_json, write_json


class LayoutChangedError(ValueError):
    """Another editor saved the layout after this page opened."""


def layout_lock(path):
    return FileLock(f'{path}.lock', timeout=5)


def read_layout(path, validate):
    return validate(read_json(path))


def write_layout(path, layout):
    write_json(path, layout, trailing_newline=True)


def save_if_unchanged(path, layout, previous, load_current):
    with layout_lock(path):
        if load_current() != previous:
            raise LayoutChangedError('本地地图已被其他页面或脚本修改。')
        write_layout(path, layout)
    return layout
