"""Per-profile encrypted assistant state, independent of scheduler config and UI caches."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

_lock = Lock()


def whale_store(profile, message, root=Path('config/.whale')):
    import win32crypt
    name = hashlib.sha256(profile.encode()).hexdigest()
    kind = message['kind']
    if kind not in ('settings', 'history'):
        raise ValueError('kind')
    path = root / (name + '.' + kind + '.bin')
    entropy = path.name.encode()
    with _lock:
        old = path.read_bytes() if path.exists() else b''
        revision = hashlib.sha256(old).hexdigest()
        if message['action'] == 'whale-load':
            data = win32crypt.CryptUnprotectData(old, entropy, None, None, 1)[1] if old else None
            return dict(revision=revision, value=json.loads(data) if data else None)
        if message['revision'] != revision:
            raise ValueError('conflict')
        value = message['value']
        if kind == 'settings':
            if not isinstance(value, dict) or set(value) != {
                    'base', 'format', 'secret', 'model', 'instructions', 'limit', 'share', 'shareSettings'}:
                raise ValueError('settings')
            if not all(isinstance(value[k], str) for k in ('base', 'secret', 'model', 'instructions')) or (
                    value['format'] not in ('chat', 'messages') or type(value['limit']) is not int
                    or not 1 <= value['limit'] <= 1048576
                    or any(type(value[k]) is not bool for k in ('share', 'shareSettings'))):
                raise ValueError('settings')
        elif not isinstance(value, list) or any(
                not isinstance(row, dict) or 'query' not in row or
                any(k not in ('query', 'reply', 'source', 'error', 'endpoint', 'applied', 'open')
                    or not isinstance(v, str) for k, v in row.items()) for row in value):
            raise ValueError('history')
        data = json.dumps(value, ensure_ascii=False).encode()
        encrypted = win32crypt.CryptProtectData(data, None, entropy, None, None, 1)
        root.mkdir(parents=True, exist_ok=True)
        tmp = NamedTemporaryFile(dir=str(root), delete=False)
        try:
            with tmp:
                tmp.write(encrypted)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, str(path))
        finally:
            if os.path.exists(tmp.name):
                os.unlink(tmp.name)
        if path.read_bytes() != encrypted:
            raise IOError('verification')
        return dict(revision=hashlib.sha256(encrypted).hexdigest())
