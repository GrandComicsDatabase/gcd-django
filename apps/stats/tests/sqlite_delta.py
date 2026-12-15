"""Rehearse a weekly row delta between two offline public SQLite dumps."""

import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from time import monotonic
from zipfile import ZIP_DEFLATED, ZipFile

from apps.stats.tests.sqlite_parity import catalog_schema, compare, open_dump
from scripts.sqlite_export import _require_new_file


@dataclass(frozen=True)
class Delta:
    """Logical endpoints, transfer checksum and measured row changes."""

    base: str
    target: str
    sha256: str
    inserted: int
    updated: int
    deleted: int


def plan_updates(installed, latest, history):
    """Select contiguous weekly deltas, or None for a fresh full download."""
    if installed == latest:
        return []
    chain = []
    for delta in history[-8:]:
        if delta.base == installed and delta.base != delta.target:
            chain.append(delta)
            installed = delta.target
            if installed == latest:
                return chain
    return None


def _blob(value):
    if isinstance(value, bytes):
        return {'hex': value.hex()}
    raise TypeError('Unsupported SQLite value')


def _decode_blob(value):
    if value.keys() != {'hex'}:
        raise ValueError('Invalid blob')
    return bytes.fromhex(value['hex'])


# One canonical representation for comparing, hashing and shipping rows.
# JSON distinguishes 1, 1.0, "1", null and the tagged binary representation.
_encode = json.JSONEncoder(
    ensure_ascii=False, allow_nan=False, separators=(',', ':'), default=_blob
).encode


def _quote(name):
    return '"' + name.replace('"', '""') + '"'


def _schema(db):
    tables = catalog_schema(db)
    if not tables:
        raise ValueError('Empty catalog schema')
    settings = [
        db.execute(f'PRAGMA {key}').fetchone()[0]
        for key in ('encoding', 'user_version', 'application_id')
    ]
    # Catalog order is significant, but index enumeration order is not.
    data = json.dumps([settings, tables], sort_keys=True).encode()
    return tables, hashlib.sha256(data).hexdigest()


def _rows(db, name, spec, digest):
    key = spec['primary key']
    position = next(c[0] for c in spec['columns'] if c[1] == key)
    digest.update((_encode(name) + '\n').encode())
    sql = f'SELECT * FROM {_quote(name)} ORDER BY {_quote(key)}'
    for row in db.execute(sql):
        data = _encode(row).encode()
        digest.update(data)
        digest.update(b'\n')
        yield row[position], data


def _fingerprint(db, tables, schema):
    digest = hashlib.sha256(schema.encode())
    for name, spec in tables.items():
        for _ in _rows(db, name, spec, digest):
            pass
    return digest.hexdigest()


def _changes(old, new):
    """Merge two sorted cursors with only the current row of each in RAM."""
    left, right = next(old, None), next(new, None)
    while left or right:
        if not right or (left and left[0] < right[0]):
            yield 'deleted', left[0], b'null'
            left = next(old, None)
        elif not left or right[0] < left[0]:
            yield 'inserted', right[0], right[1]
            right = next(new, None)
        else:
            if left[1] != right[1]:
                yield 'updated', right[0], right[1]
            left, right = next(old, None), next(new, None)


def build_delta(base: Path, target: Path, destination: Path) -> Delta:
    """Compare completed exports, never live tables or modified timestamps."""
    _require_new_file(destination)
    with open_dump(base) as old, open_dump(target) as new:
        tables, schema = _schema(old)
        if _schema(new)[1] != schema:
            raise ValueError('Different schema: download a full snapshot')
        before = hashlib.sha256(schema.encode())
        after = before.copy()
        counts = dict(inserted=0, updated=0, deleted=0)
        with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
            patch = Path(folder) / 'patch.zip'
            with ZipFile(patch, 'x', ZIP_DEFLATED, compresslevel=1) as archive:
                with archive.open(
                    'changes.jsonl', 'w', force_zip64=True
                ) as stream:
                    for name, spec in tables.items():
                        previous = _rows(old, name, spec, before)
                        current = _rows(new, name, spec, after)
                        prefix = b'[' + _encode(name).encode() + b','
                        for kind, key, row in _changes(previous, current):
                            counts[kind] += 1
                            stream.write(
                                prefix
                                + str(key).encode()
                                + b','
                                + row
                                + b']\n'
                            )
                source, result = before.hexdigest(), after.hexdigest()
                archive.writestr(
                    'manifest.json',
                    _encode(
                        {
                            'version': 1,
                            'schema': schema,
                            'base': source,
                            'target': result,
                        }
                    ),
                )
            with patch.open('rb') as stream:
                checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
            os.link(patch, destination)
    return Delta(source, result, checksum, **counts)


def _replay(db, archive, tables):
    statements = {}
    for name, spec in tables.items():
        table = _quote(name)
        key = spec['primary key']
        columns = spec['columns']
        position = next(c[0] for c in columns if c[1] == key)
        params = ','.join('?' for _ in columns)
        statements[name] = (
            f'DELETE FROM {table} WHERE {_quote(key)} = ?',
            f'INSERT INTO {table} VALUES ({params})',
            position,
        )

    # Vacate all changed keys before inserting any rows. This permits
    # swaps of unique values without REPLACE deleting unrelated records.
    for inserting in (False, True):
        with archive.open('changes.jsonl') as stream:
            for line in stream:
                name, key, row = json.loads(line, object_hook=_decode_blob)
                if name not in statements or type(key) is not int:
                    raise ValueError('Invalid table or key')
                delete, insert, position = statements[name]
                if not inserting:
                    db.execute(delete, (key,))
                elif row is not None:
                    if not isinstance(row, list) or row[position] != key:
                        raise ValueError('Invalid replacement row')
                    db.execute(insert, row)


def _restore(db, archive):
    if sorted(archive.namelist()) != ['changes.jsonl', 'manifest.json']:
        raise ValueError('Unexpected delta members')
    info = json.loads(archive.read('manifest.json'))
    tables, schema = _schema(db)
    if info['version'] != 1 or info['schema'] != schema:
        raise ValueError('Incompatible delta or schema')
    if _fingerprint(db, tables, schema) != info['base']:
        raise ValueError('Incorrect delta base')
    # The public files contain known missing parents. Preserve the exact
    # link set, including orphans, without cascading deletes.
    db.execute('PRAGMA foreign_keys = OFF')
    with db:
        _replay(db, archive, tables)
    if _fingerprint(db, tables, schema) != info['target']:
        raise ValueError('Rebuilt catalog does not match the target')
    if db.execute('PRAGMA integrity_check(1)').fetchone() != ('ok',):
        raise ValueError('Rebuilt catalog failed integrity check')


def apply_delta(
    base: Path, patch: Path, destination: Path, expected_sha256: str
) -> None:
    """Stage and verify an update without writing to the installed file."""
    _require_new_file(destination)
    with patch.open('rb') as stream, open_dump(base) as source:
        checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
        if checksum != expected_sha256:
            raise ValueError('Delta checksum mismatch')
        with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
            candidate = Path(folder) / 'catalog.db'
            with closing(sqlite3.connect(candidate)) as db:
                db.execute('PRAGMA trusted_schema = OFF')
                source.backup(db)
                with ZipFile(stream) as archive:
                    _restore(db, archive)
            _require_new_file(destination)
            os.link(candidate, destination)


def main():
    """Build, apply and independently compare a pair of local releases."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('target', type=Path)
    parser.add_argument('directory', type=Path, help='New private directory')
    parser.add_argument(
        '--full-zip', type=Path, help='Compare with a ZIP of the exact target'
    )
    args = parser.parse_args()
    args.directory.mkdir(mode=0o700)
    patch = args.directory / 'delta.zip'
    result = args.directory / 'rebuilt.db'
    start = monotonic()
    delta = build_delta(args.base, args.target, patch)
    built = monotonic()
    print(json.dumps(asdict(delta)), flush=True)
    size = patch.stat().st_size
    print(f'Delta bytes: {size:,} in {built - start:.2f}s', flush=True)
    apply_delta(args.base, patch, result, delta.sha256)
    applied = monotonic()
    print(f'Rebuilt in {applied - built:.2f}s; checking parity', flush=True)
    compare(args.target, result)
    print(f'Full parity passed in {monotonic() - applied:.2f}s', flush=True)
    if args.full_zip:
        with ZipFile(args.full_zip) as archive, args.target.open('rb') as db:
            (member,) = archive.infolist()
            with archive.open(member) as stream:
                digest = hashlib.file_digest(stream, 'sha256').digest()
            if digest != hashlib.file_digest(db, 'sha256').digest():
                raise ValueError('Full ZIP does not contain the target')
        full = args.full_zip.stat().st_size
        print(
            f'Full ZIP: {full:,} bytes; saved {full - size:,} bytes '
            f'({1 - size / full:.2%})'
        )


if __name__ == '__main__':
    main()
