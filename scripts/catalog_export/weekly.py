"""Assemble verified weekly SQLite bundles in private storage."""

import json
import os
import re
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from scripts.catalog_export.delta import (
    DELTA_VERSION,
    FINGERPRINT_VERSION,
    apply_delta,
    build_delta,
    identity,
    read_manifest,
)
from scripts.catalog_export.package import snapshot_time, stage_sqlite
from scripts.catalog_export.parity import compare
from scripts.sqlite_package import ARCHIVE, _sha256, staging, verify_existing

WEEK = timedelta(weeks=1)
LIMIT = 8
LIFETIME = LIMIT * WEEK
COMPATIBILITY = (
    'contract_version',
    'schema_sha256',
    'fingerprint_version',
    'delta_version',
)


def _utc(instant):
    if instant.utcoffset() is None:
        raise ValueError('Expected a timezone-aware release clock')
    return instant.astimezone(UTC)


def _stamp(instant):
    return _utc(instant).isoformat().replace('+00:00', 'Z')


def _time(text):
    return _utc(datetime.fromisoformat(text))


def _digest(text):
    if not isinstance(text, str) or not re.fullmatch('[0-9a-f]{64}', text):
        raise ValueError('Invalid SHA-256')
    return text


def eligible_deltas(release, *, now):
    """Validate the ordered chain and drop the expired prefix at read time."""
    now = _utc(now)
    published = _time(release['published_at'])
    links = release['deltas']
    if now < published or len(links) > LIMIT:
        raise ValueError('Invalid release time or history length')
    target = release['release_id']
    content = _digest(release['content_sha256'])
    seen = {target}
    delta_ids = set()
    eligible = []
    for link in reversed(links):
        start = _time(link['published_at'])
        end = _time(link['expires_at'])
        _digest(link['sha256'])
        if (
            not re.fullmatch('[0-9a-f]{32}', link['delta_id'])
            or link['delta_id'] in delta_ids
            or link['to_release_id'] != target
            or link['target_content_sha256'] != content
            or link['from_release_id'] in seen
            or end != start + LIFETIME
            or start != published
            or type(link['size_bytes']) is not int
            or link['size_bytes'] <= 0
        ):
            raise ValueError('Broken delta chain')
        delta_ids.add(link['delta_id'])
        if now < end:
            eligible.append(link)
        target = link['from_release_id']
        content = _digest(link['base_content_sha256'])
        seen.add(target)
        published = _time(link['base_published_at'])
        if published >= start:
            raise ValueError('Unordered release times')
    return eligible[::-1]


def plan_updates(installed, latest, *, now):
    """Return needed patches, [] if current, or None for a full download."""
    links = eligible_deltas(latest, now=now)
    if installed is None or any(
        installed[k] != latest[k] for k in COMPATIBILITY
    ):
        return None
    content = installed['content_sha256']
    if content == latest['content_sha256']:
        return []
    for i, link in enumerate(links):
        if (
            link['from_release_id'] == installed['release_id']
            and link['base_content_sha256'] == content
        ):
            files = [
                edge
                for edge in links[i:]
                if edge['base_content_sha256'] != edge['target_content_sha256']
            ]
            if (
                sum(edge['size_bytes'] for edge in files)
                < latest['size_bytes']
            ):
                return files
    return None


def _unpack(folder, receipt, destination):
    """Extract only the single verified member into a fixed private file."""
    path = folder / ARCHIVE
    if path.stat().st_size != receipt['zip_bytes']:
        raise ValueError('Full ZIP size mismatch')
    with ZipFile(path) as archive:
        name = f'{receipt["snapshot"]}.db'
        with archive.open(name) as member, destination.open('xb') as db:
            shutil.copyfileobj(member, db)
    if (
        destination.stat().st_size != receipt['sqlite_bytes']
        or _sha256(destination) != receipt['sqlite_sha256']
    ):
        raise ValueError('Full catalog changed')


def read_release(folder):
    """Check the weekly metadata against its directory and full receipt."""
    index = folder / 'release.json'
    if folder.is_symlink() or index.is_symlink() or not index.is_file():
        raise ValueError('Expected a private weekly release')
    release = json.loads(index.read_text(encoding='utf-8'))
    manifest = folder / 'manifest.json'
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError('Missing or linked weekly receipt')
    receipt = json.loads(manifest.read_text(encoding='utf-8'))
    if (
        release['snapshot'] != folder.name
        or folder.name != date.fromisoformat(folder.name).isoformat()
        or receipt['snapshot'] != folder.name
        or snapshot_time(receipt) > _time(release['published_at'])
        or release.get('snapshot_at') != receipt['snapshot_at']
        or receipt['source'] != 'mysql-snapshot'
        or receipt['selection'] != release['contract_version']
        or receipt['zip_bytes'] != release['size_bytes']
        or receipt['zip_sha256'] != _digest(release['sha256'])
    ):
        raise ValueError('Inconsistent weekly release metadata')
    return release


def _carry(previous, ready, link, schema):
    name = f'delta-{link["delta_id"]}.zip'
    source = previous / name
    if source.is_symlink() or not source.is_file():
        raise ValueError('Missing or linked delta')
    destination = ready / name
    shutil.copyfile(source, destination)
    verify_patch(ready, link, schema)


def verify_patch(folder, link, schema):
    """Bind a validated link to the actual bytes and endpoints on disk."""
    destination = folder / f'delta-{link["delta_id"]}.zip'
    if (
        destination.is_symlink()
        or not destination.is_file()
        or destination.stat().st_size != link['size_bytes']
        or _sha256(destination) != link['sha256']
    ):
        raise ValueError('Retained delta failed verification')
    with ZipFile(destination) as archive:
        manifest = read_manifest(archive)
    if (
        manifest['schema'] != schema
        or manifest['base'] != link['base_content_sha256']
        or manifest['target'] != link['target_content_sha256']
    ):
        raise ValueError('Retained delta does not match its endpoints')


def unpack_full(folder, release, destination):
    """Check the full ZIP and extract its only member to a new file."""
    receipt = verify_existing(
        folder,
        release['snapshot'],
        {
            'source': 'mysql-snapshot',
            'selection': release['contract_version'],
            'zip_bytes': release['size_bytes'],
            'zip_sha256': release['sha256'],
        },
    )
    _unpack(folder, receipt, destination)


def _link(temp, ready, previous, old, new, now):
    """Verify a new patch against the actual full ZIPs before retention."""
    base = temp / 'base.db'
    target = temp / 'target.db'
    patch = temp / 'delta.zip'
    rebuilt = temp / 'replayed.db'
    unpack_full(previous, old, base)
    delta = build_delta(base, target, patch)
    if (delta.base, delta.target) != (
        old['content_sha256'],
        new['content_sha256'],
    ):
        raise ValueError('Incorrect logical endpoints')
    apply_delta(base, patch, rebuilt, delta.sha256)
    compare(target, rebuilt)
    prior = eligible_deltas(old, now=now)[-(LIMIT - 1) :]
    for link in prior:
        _carry(previous, ready, link, new['schema_sha256'])
    link = {
        'delta_id': uuid4().hex,
        'from_release_id': old['release_id'],
        'to_release_id': new['release_id'],
        'base_content_sha256': delta.base,
        'target_content_sha256': delta.target,
        'base_published_at': old['published_at'],
        'published_at': new['published_at'],
        'expires_at': _stamp(now + LIFETIME),
        'sha256': delta.sha256,
        'size_bytes': patch.stat().st_size,
    }
    patch.rename(ready / f'delta-{link["delta_id"]}.zip')
    return [*prior, link]


def _compatible(old, new):
    elapsed = date.fromisoformat(new['snapshot']) - date.fromisoformat(
        old['snapshot']
    )
    if elapsed <= timedelta() or _time(old['published_at']) >= _time(
        new['published_at']
    ):
        raise ValueError('Expected a newer weekly snapshot')
    return elapsed == WEEK and all(old[k] == new[k] for k in COMPATIBILITY)


def stage_week(
    output: Path, *, previous: Path | None, as_of: datetime | None, **source
) -> Path:
    """Stage a private bundle with an optional fixed clock for tests.

    Pass the previous verified bundle, or None for an explicit chain reset.
    Never activate, replace or remove any other bundle.
    """
    clock = _utc(as_of) if as_of is not None else None
    with staging(output) as temp:
        archive, _ = stage_sqlite(temp, **source)
        ready = archive.parent
        destination = output / ready.name
        if os.path.lexists(destination):
            raise FileExistsError(destination)
        receipt = json.loads(
            (ready / 'manifest.json').read_text(encoding='utf-8')
        )
        target = temp / 'target.db'
        _unpack(ready, receipt, target)
        schema, content = identity(target)
        # A real snapshot necessarily starts after the operator command.
        now = clock or datetime.now(UTC)
        if snapshot_time(receipt) > now:
            raise ValueError('Future snapshot')
        release = {
            'release_id': uuid4().hex,
            'published_at': _stamp(now),
            'snapshot': ready.name,
            'snapshot_at': receipt['snapshot_at'],
            'contract_version': receipt['selection'],
            'schema_sha256': schema,
            'content_sha256': content,
            'fingerprint_version': FINGERPRINT_VERSION,
            'delta_version': DELTA_VERSION,
            'sha256': receipt['zip_sha256'],
            'size_bytes': receipt['zip_bytes'],
            'deltas': [],
        }
        if previous is not None:
            old = read_release(previous)
            if _compatible(old, release):
                release['deltas'] = _link(
                    temp, ready, previous, old, release, now
                )
        eligible_deltas(release, now=now)
        (ready / 'release.json').write_text(
            json.dumps(release, indent=2) + '\n', encoding='utf-8'
        )
        if os.path.lexists(destination):
            raise FileExistsError(destination)
        ready.rename(destination)
        return destination
