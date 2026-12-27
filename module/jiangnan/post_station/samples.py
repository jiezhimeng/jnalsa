"""Local evidence for reviewing station map and sprite associations offline."""
import csv
from datetime import datetime
from functools import lru_cache
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import cv2

from module.logger import logger


ROOT = Path(__file__).resolve().parents[3]
ARCHIVE = ROOT / 'log/post_station_samples'
GUIDE = ROOT / 'assets/jiangnan/post_station/map_resources.csv'


@lru_cache(maxsize=1)
def map_guide():
    with GUIDE.open(encoding='utf-8-sig', newline='') as stream:
        return {row['map_key']: row for row in csv.DictReader(stream)}


def _component(value):
    # OCR strings never become path components verbatim.
    return re.sub(r'[^一-鿿a-zA-Z0-9_-]', '_', value)[:48] or 'unknown'


def _write(path, data):
    stream = NamedTemporaryFile(dir=str(path.parent), delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
        temp.replace(path)
    finally:
        if temp.exists():
            temp.unlink()


def _slot(folder, day):
    # Keep three distinct days per outcome and matched appearance. Repeated
    # visits on one day cannot displace older evidence.
    slots = []
    for number in range(3):
        slot = folder / str(number)
        try:
            stamp = json.loads((slot / 'sample.json').read_text('utf8'))['time'][:10]
        except (FileNotFoundError, ValueError, KeyError):
            stamp = ''
        if stamp == day:
            return None
        slots.append((stamp, slot))
    return min(slots)[1]


class StationSample:
    def __init__(self, city, key, name, resource):
        self.data = dict(city=city, map_key=key, map=name, resource=resource)
        self.frames = {}
        self.reason = ''

    def frame(self, kind, image, **details):
        self.frames[kind] = image.copy()
        self.data.update(details)

    def finish(self, result, image):
        try:
            self._save(result, image, datetime.now())
        except Exception as exc:
            # A full disk or unavailable archive must not abort an expedition.
            logger.warning(f'Post station sample was not saved: {exc}')

    def _save(self, result, image, now):
        data = self.data
        method = data.get('method', 'none')
        status = self.reason or result
        folder = (ARCHIVE / data['city'] / data['map'] / ('资源_' + _component(data['resource']))
                  / _component(status + '_' + method))
        slot = _slot(folder, now.date().isoformat())
        if slot is None:
            return
        slot.mkdir(parents=True, exist_ok=True)
        try:
            row = map_guide()[data['map_key']]
            listed = data['resource'] in row['resources'].split('、')
        except (OSError, KeyError, csv.Error, UnicodeError):
            listed = None
        data.update(time=now.isoformat(timespec='seconds'), result=result, reason=status,
                    guide_listed=listed, frames=list(self.frames) + ['result'])
        # Invalidate the previous slot before replacing any image. A reader
        # must never attribute half-written new evidence to an older attempt.
        manifest = slot / 'sample.json'
        if manifest.exists():
            manifest.unlink()
        for kind, frame in dict(self.frames, result=image).items():
            ok, png = cv2.imencode('.png', cv2.cvtColor(frame, cv2.COLOR_RGB2BGR),
                                   [cv2.IMWRITE_PNG_COMPRESSION, 1])
            if not ok:
                raise ValueError('PNG encoding failed')
            _write(slot / (kind + '.png'), png.tobytes())
        _write(manifest, json.dumps(data, ensure_ascii=False, indent=2,
                                    default=int).encode('utf8'))
        logger.info(f'Post station sample: {slot}')
