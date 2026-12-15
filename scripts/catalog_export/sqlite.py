"""Write a private SQLite candidate from batches of native catalog rows."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.catalog_export.reader import TABLES
from scripts.sqlite_export import _create_tables, _require_new_file

# Only declarations from the reviewed December 2026 public schema. Never
# execute DDL obtained from the source server or infer it from its models.
_SCHEMA_ID = 'fc423d797a0cbb64ba508262ea965621c4c8517984c20a81d7242681f36dee89'


def declarations():
    """Verify the pinned SQLite input definitions against the projection."""
    path = Path(__file__).with_name('schema.json')
    ddl = json.loads(path.read_text(encoding='utf-8'))
    data = json.dumps(ddl, sort_keys=True, separators=(',', ':'))
    if hashlib.sha256(data.encode()).hexdigest() != _SCHEMA_ID:
        raise ValueError('Unreviewed SQLite schema')
    if set(ddl) != {table.name for table in TABLES}:
        raise ValueError('SQLite table set differs from projection')
    for table in TABLES:
        fields = [
            part.split('`')[1]
            for part in ddl[table.name]
            if part.startswith('`')
        ]
        if fields != [c.name for c in table.columns]:
            raise ValueError(f'Check SQLite projection for {table.name}')
    return ddl


def _parameter(field, value):
    if value is None and field.nullable:
        return None
    kind = field.mysql_type
    if kind.startswith(('int', 'tinyint', 'smallint')):
        if type(value) is int:
            return value
    elif kind.startswith(('varchar', 'longtext')):
        if isinstance(value, str):
            # These are actual characters, never SQL escape sequences.
            return value.replace('\r\n', '\n').replace('\x1a', r'\Z')
    elif kind == 'decimal(10,3)':
        if isinstance(value, Decimal) and value.is_finite():
            # Match the dump reader: let SQLite apply numeric affinity.
            return format(value, 'f')
    elif isinstance(value, datetime) and value.tzinfo is None:
        if kind == 'datetime(6)':
            return value.isoformat(' ', timespec='microseconds')
        if kind == 'datetime' and not value.microsecond:
            return value.isoformat(' ', timespec='seconds')
    raise ValueError(f'Unexpected native value for {field.name} ({kind})')


def _parameters(columns, rows):
    for row in rows:
        yield tuple(
            _parameter(field, value)
            for field, value in zip(columns, row, strict=True)
        )


def _write(db, ddl, read):
    db.execute('PRAGMA trusted_schema = OFF')
    # Preserve known missing parents, not silently repaired relationships.
    db.execute('PRAGMA foreign_keys = OFF')
    db.execute('BEGIN')
    indexes = _create_tables(db, ddl)
    columns = {table.name: table.columns for table in TABLES}
    counts = dict.fromkeys(columns, 0)

    def send(name, rows):
        fields = columns[name]
        params = ','.join('?' * len(fields))
        result = db.executemany(
            f'INSERT INTO "{name}" VALUES ({params})',
            _parameters(fields, rows),
        )
        counts[name] += result.rowcount

    # read() owns and releases the source snapshot before returning.
    if read(send) != counts:
        raise ValueError('Incomplete catalog or mismatched row counts')
    for sql in indexes:
        db.execute(sql)
    db.commit()
    if db.execute('PRAGMA integrity_check(1)').fetchone() != ('ok',):
        raise ValueError('SQLite integrity check failed')
    return counts


def build_sqlite(destination: Path, read):
    """Call read(send) once, then link only a complete, verified new file."""
    _require_new_file(destination)
    ddl = declarations()
    with TemporaryDirectory(dir=destination.parent) as stage:
        path = Path(stage) / 'catalog.db'
        path.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(path)) as db:
            counts = _write(db, ddl, read)
        _require_new_file(destination)
        os.link(path, destination)
    return counts
