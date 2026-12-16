"""Rehearse weekly selection and rollback in one private local directory."""

import json
import os
import stat
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from scripts.catalog_export.delta import identity
from scripts.catalog_export.weekly import (
    LIMIT,
    _compatible,
    _stamp,
    _time,
    _utc,
    eligible_deltas,
    read_release,
    unpack_full,
    verify_patch,
)
from scripts.sqlite_package import ARCHIVE, _sha256, staging

STATE = '.sqlite-selection.json'


def file_identity(path, stream=None):
    """Detect replacement of a verified ZIP on the same private filesystem."""
    info = path.lstat() if stream is None else os.fstat(stream.fileno())
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('Expected a regular file')
    return [info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


@dataclass(frozen=True)
class Selection:
    """One private view, including the base to use for the next build."""

    revision: int
    release: dict
    next_base: Path | None


def pin(folder):
    """Identify a completed bundle by the receipts that bind its ZIPs."""
    read_release(folder)
    return {
        'snapshot': folder.name,
        'release': _sha256(folder / 'release.json'),
        'receipt': _sha256(folder / 'manifest.json'),
    }


def _read(root, target):
    day = date.fromisoformat(target['snapshot'])
    folder = root / day.isoformat()
    if pin(folder) != target:
        raise ValueError('Bundle metadata changed')
    return folder, read_release(folder)


def _state(root):
    path = root / STATE
    if not os.path.lexists(path):
        return None
    if path.is_symlink() or not path.is_file():
        raise ValueError('Expected a regular selection file')
    state = json.loads(path.read_text(encoding='utf-8'))
    if (
        not isinstance(state, dict)
        or type(state.get('revision')) is not int
        or state['revision'] < 1
        or type(state.get('rollback')) is not bool
        or not isinstance(state.get('current'), dict)
        or 'previous' not in state
        or not isinstance(state.get('newest'), str)
        or not isinstance(state.get('selected_at'), str)
    ):
        raise ValueError('Invalid private selection')
    latest = date.fromisoformat(state['newest']).isoformat()
    current = state['current']['snapshot']
    if latest != state['newest'] or (
        current >= latest if state['rollback'] else current != latest
    ):
        raise ValueError('Inconsistent selection history')
    return state


def _view(root, state, now):
    if now < _time(state['selected_at']):
        raise ValueError('Selection time is in the future')
    folder, record = _read(root, state['current'])
    if state['rollback']:
        record['deltas'] = []
        folder = None
    record['deltas'] = eligible_deltas(record, now=now)
    return Selection(state['revision'], record, folder)


def selected(root: Path, *, now) -> Selection | None:
    """Read only the explicit selection, never the newest directory."""
    state = _state(root)
    return None if state is None else _view(root, state, _utc(now))


def _forward(root, state, record):
    if state and record['snapshot'] <= state['newest']:
        raise ValueError('Expected a newer snapshot')
    links = record['deltas']
    if not links:
        return
    if not state or state['rollback']:
        raise ValueError('A fresh full-only baseline is required')
    _, previous = _read(root, state['current'])
    published = _time(record['published_at'])
    retained = eligible_deltas(previous, now=published)[-(LIMIT - 1) :]
    last = links[-1]
    if (
        not _compatible(previous, record)
        or links[:-1] != retained
        or last['from_release_id'] != previous['release_id']
        or last['base_content_sha256'] != previous['content_sha256']
        or last['base_published_at'] != previous['published_at']
    ):
        raise ValueError('Bundle does not extend the selected release')


def select_week(
    root: Path, target, *, expected: int, now, rollback: bool = False
) -> Selection:
    """Select a pinned bundle, or retry its exact last switch privately."""
    now = _utc(now)
    with staging(root) as temp:
        state = _state(root)
        revision = state['revision'] if state else 0
        retry = (
            state is not None
            and expected == revision - 1
            and target == state['current']
            and rollback == state['rollback']
        )
        if expected != revision and not retry:
            raise ValueError('Stale selection request')
        if state and now < _time(state['selected_at']):
            raise ValueError('Cannot backdate a switch')
        folder, record = _read(root, target)
        names = [ARCHIVE]
        if rollback:
            if not retry and (not state or target != state['previous']):
                raise ValueError('Expected the previous approved full')
        else:
            eligible_deltas(record, now=now)
            if not retry:
                _forward(root, state, record)
            names.extend(f'delta-{d["delta_id"]}.zip' for d in record['deltas'])
        files = {name: file_identity(folder / name) for name in names}
        if not rollback:
            for link in record['deltas']:
                verify_patch(folder, link, record['schema_sha256'])
        db = temp / 'verify.db'
        unpack_full(folder, record, db)
        if identity(db) != (record['schema_sha256'], record['content_sha256']):
            raise ValueError('Incorrect full catalog identity')
        if any(file_identity(folder / name) != files[name] for name in names):
            raise ValueError('A ZIP changed during verification')
        if retry:
            return _view(root, state, now)
        updated = {
            'revision': revision + 1,
            'current': target,
            'previous': state['current'] if state and not rollback else None,
            'newest': state['newest'] if rollback else folder.name,
            'rollback': rollback,
            'selected_at': _stamp(now),
            'files': files,
        }
        result = _view(root, updated, now)
        path = temp / STATE
        path.write_text(json.dumps(updated) + '\n', encoding='utf-8')
        os.replace(path, root / STATE)
        return result
