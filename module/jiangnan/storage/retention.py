"""Bounded retention for Jiangnan's diagnostic screenshots."""

from datetime import datetime, timedelta
from pathlib import Path
import re


MAX_ABNORMAL_AGE = timedelta(days=2)
_DATE_DIR = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_ABNORMAL_NAME = re.compile(r'^\d{6}_\d{6}_[A-Za-z0-9_-]+\.png$')
_ERROR_DIR = re.compile(r'^\d{13}$')
_ERROR_IMAGE = re.compile(r'^\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}-\d{6}\.png$')


def prune_abnormal_screenshots(root, now=None):
    """Keep all generated evidence from the last 48 hours.

    Returns the number of removed images and bytes. A failing deletion is
    skipped so diagnostics can never interrupt the automation task. No count
    or size cap may evict evidence inside the requested two-day window.
    """
    root = Path(root)
    if not root.is_dir() or root.is_symlink():
        return 0, 0
    resolved_root = root.resolve()
    now = now or datetime.now()
    cutoff = (now - MAX_ABNORMAL_AGE).timestamp()
    cutoff_day = datetime.fromtimestamp(cutoff).strftime('%Y-%m-%d')
    removed_count = removed_bytes = 0
    try:
        date_dirs = list(root.iterdir())
    except OSError:
        return 0, 0
    for date_dir in date_dirs:
        # The directory supplies the capture date. Entire newer days are safe.
        if not _DATE_DIR.fullmatch(date_dir.name) or date_dir.name > cutoff_day:
            continue
        try:
            if not date_dir.is_dir() or date_dir.is_symlink():
                continue
            # Windows directory junctions need not report is_symlink().
            if date_dir.resolve().parent != resolved_root:
                continue
            entries = list(date_dir.iterdir())
        except OSError:
            continue
        for path in entries:
            if not _ABNORMAL_NAME.fullmatch(path.name):
                continue
            try:
                captured = datetime.strptime(date_dir.name + '_' + path.name[:13],
                                             '%Y-%m-%d_%H%M%S_%f').timestamp()
                if captured >= cutoff or path.is_symlink() or not path.is_file():
                    continue
                size = path.stat().st_size
                path.unlink()
            except (OSError, ValueError, OverflowError):
                continue
            removed_count += 1
            removed_bytes += size
    return removed_count, removed_bytes


def prune_error_screenshots(root, now=None):
    """Apply the same window to generated crash frames; preserve log.txt."""
    root = Path(root)
    if not root.is_dir() or root.is_symlink():
        return 0, 0
    resolved_root = root.resolve()
    cutoff = ((now or datetime.now()) - MAX_ABNORMAL_AGE).timestamp()
    removed_count = removed_bytes = 0
    try:
        folders = list(root.iterdir())
    except OSError:
        return 0, 0
    for folder in folders:
        if not _ERROR_DIR.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
            continue
        try:
            if folder.resolve().parent != resolved_root:
                continue
            entries = list(folder.iterdir())
        except OSError:
            continue
        for path in entries:
            if not _ERROR_IMAGE.fullmatch(path.name) or path.is_symlink() or not path.is_file():
                continue
            try:
                captured = datetime.strptime(path.stem, '%Y-%m-%d_%H-%M-%S-%f').timestamp()
                if captured >= cutoff:
                    continue
                size = path.stat().st_size
                path.unlink()
            except (OSError, ValueError):
                continue
            removed_count += 1
            removed_bytes += size
    return removed_count, removed_bytes
