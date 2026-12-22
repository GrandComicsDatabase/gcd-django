"""Build and replay v1 changes between private, verified SQLite catalogs."""

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from scripts.catalog_export.parity import catalog_schema, open_dump
from scripts.sqlite_export import _require_new_file

DELTA_VERSION = 1
FINGERPRINT_VERSION = 1
MAX_LINE = 16 * 1024 * 1024
MAX_STREAM = 64 * 1024**3


@dataclass(frozen=True)
class Delta:
    """Logical endpoints, transfer checksum and measured row changes."""

    base: str
    target: str
    sha256: str
    inserted: int
    updated: int
    deleted: int


def _blob(value):
    if isinstance(value, bytes):
        return {'hex': value.hex()}
    raise TypeError('Unsupported SQLite value')


def _decode_blob(value):
    if value.keys() != {'hex'} or not isinstance(value['hex'], str):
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
    # Preserve the offline proof's schema bytes (unlike compact row JSON).
    data = json.dumps(
        [settings, tables],
        sort_keys=True,
        ensure_ascii=True,
        separators=(', ', ': '),
    ).encode()
    return tables, hashlib.sha256(data).hexdigest()


def _rows(db, name, spec, digest):
    key = spec['primary key']
    position = next(c[0] for c in spec['columns'] if c[1] == key)
    digest.update((_encode(name) + '\n').encode())
    sql = f'SELECT * FROM {_quote(name)} ORDER BY {_quote(key)}'
    for row in db.execute(sql):
        if type(row[position]) is not int:
            raise ValueError('Expected integer primary key')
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


def identity(path: Path) -> tuple[str, str]:
    """Return schema and logical content digests for a verified snapshot."""
    with open_dump(path) as db:
        tables, schema = _schema(db)
        return schema, _fingerprint(db, tables, schema)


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
    size = 0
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
                            line = (
                                prefix
                                + str(key).encode()
                                + b','
                                + row
                                + b']\n'
                            )
                            size += len(line)
                            if len(line) > MAX_LINE or size > MAX_STREAM:
                                raise ValueError('Delta exceeds size limit')
                            stream.write(line)
                source, result = before.hexdigest(), after.hexdigest()
                archive.writestr(
                    'manifest.json',
                    _encode(
                        {
                            'version': DELTA_VERSION,
                            'schema': schema,
                            'base': source,
                            'target': result,
                        }
                    ),
                )
            with patch.open('rb') as stream:
                checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
            _require_new_file(destination)
            os.link(patch, destination)
    return Delta(source, result, checksum, **counts)


def _integer(value):
    return type(value) is int and -(2**63) <= value < 2**63


def _decode(raw, *, blobs=False):
    try:
        value = json.loads(
            raw.decode('utf-8'), object_hook=_decode_blob if blobs else None
        )
        if _encode(value).encode() != raw:
            raise ValueError('Noncanonical delta JSON')
    except RecursionError as error:
        raise ValueError('Nested delta JSON') from error
    return value


def _records(stream, statements):
    last = None
    while line := stream.readline(MAX_LINE + 1):
        if len(line) > MAX_LINE or not line.endswith(b'\n'):
            raise ValueError('Invalid delta line length or terminator')
        record = _decode(line[:-1], blobs=True)
        if not isinstance(record, list) or len(record) != 3:
            raise ValueError('Invalid delta record')
        name, key, row = record
        if (
            not isinstance(name, str)
            or name not in statements
            or not _integer(key)
        ):
            raise ValueError('Invalid table or key')
        if last is not None and (name, key) <= last:
            raise ValueError('Duplicate or unordered delta key')
        last = name, key
        if row is not None:
            _, _, position, width = statements[name]
            if (
                not isinstance(row, list)
                or len(row) != width
                or not _integer(row[position])
                or row[position] != key
                or any(
                    v is not None
                    and type(v) not in (str, bytes, float)
                    and not _integer(v)
                    for v in row
                )
            ):
                raise ValueError('Invalid replacement row')
        yield name, key, row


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
            f'INSERT INTO {table} VALUES ({params}) RETURNING *',
            position,
            len(columns),
        )

    # Vacate all changed keys before inserting any rows. This permits
    # swaps of unique values without REPLACE deleting unrelated records.
    for inserting in (False, True):
        with archive.open('changes.jsonl') as stream:
            for name, key, row in _records(stream, statements):
                delete, insert, _, _ = statements[name]
                if not inserting:
                    removed = db.execute(delete, (key,)).rowcount
                    if row is None and removed == 0:
                        raise ValueError('Unknown deletion key')
                elif row is not None:
                    stored = db.execute(insert, row).fetchone()
                    if _encode(stored) != _encode(row):
                        raise ValueError('SQLite coerced replacement values')


def read_manifest(archive: ZipFile) -> dict:
    """Check member headers and canonical metadata, not the payload hash."""
    if sorted(archive.namelist()) != ['changes.jsonl', 'manifest.json']:
        raise ValueError('Unexpected delta members')
    for member in archive.infolist():
        limit = 4096 if member.filename == 'manifest.json' else MAX_STREAM
        if (
            member.filename != member.orig_filename
            or member.file_size > limit
            or member.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
            or member.flag_bits & 1
        ):
            raise ValueError('Invalid delta member')
    info = _decode(archive.read('manifest.json'))
    if (
        not isinstance(info, dict)
        or tuple(info) != ('version', 'schema', 'base', 'target')
        or type(info['version']) is not int
        or info['version'] != DELTA_VERSION
        or any(
            not isinstance(info[key], str)
            or not re.fullmatch('[0-9a-f]{64}', info[key])
            for key in ('schema', 'base', 'target')
        )
    ):
        raise ValueError('Invalid delta manifest')
    return info


def _restore(db, archive):
    info = read_manifest(archive)
    tables, schema = _schema(db)
    if info['schema'] != schema:
        raise ValueError('Incompatible delta schema')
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
