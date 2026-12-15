"""Write a private SQLite candidate from batches of native catalog rows."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from itertools import batched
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


def _column_groups(columns):
    """Classify the projection once, not on every value in every batch."""
    integers, texts, dates, decimals = [], [], [], []
    for index, field in enumerate(columns):
        kind = field.mysql_type
        if kind.startswith(('int', 'tinyint', 'smallint')):
            integers.append((index, field))
        elif kind.startswith(('varchar', 'longtext')):
            texts.append((index, field))
        elif kind in ('datetime', 'datetime(6)'):
            precision = 'seconds' if kind == 'datetime' else 'microseconds'
            dates.append((index, field, precision))
        elif kind == 'decimal(10,3)':
            decimals.append((index, field))
        else:
            raise ValueError(f'Unsupported type for {field.name}: {kind}')
    return integers, texts, dates, decimals


def _invalid(field):
    raise ValueError(
        f'Unexpected native value for {field.name} ({field.mysql_type})'
    )


def _parameters(rows, width, groups):
    """Bind a bounded block, retaining native ints and unmodified text."""
    integers, texts, dates, decimals = groups
    params = []
    for row in rows:
        if len(row) != width:
            raise ValueError('Unexpected catalog row width')
        offset = len(params)
        params.extend(row)
        for i, field in integers:
            value = row[i]
            if type(value) is not int and not (
                value is None and field.nullable
            ):
                _invalid(field)
        for i, field in texts:
            value = row[i]
            if value is None and field.nullable:
                continue
            if not isinstance(value, str):
                _invalid(field)
            # These are actual characters, never SQL escape sequences.
            if '\r' in value or '\x1a' in value:
                params[offset + i] = value.replace('\r\n', '\n').replace(
                    '\x1a', r'\Z'
                )
        for i, field, precision in dates:
            value = row[i]
            if value is None and field.nullable:
                continue
            if (
                not isinstance(value, datetime)
                or value.tzinfo is not None
                or (precision == 'seconds' and value.microsecond)
            ):
                _invalid(field)
            params[offset + i] = value.isoformat(' ', timespec=precision)
        for i, field in decimals:
            value = row[i]
            if value is None and field.nullable:
                continue
            if not isinstance(value, Decimal) or not value.is_finite():
                _invalid(field)
            # Match the dump reader: let SQLite apply numeric affinity.
            params[offset + i] = format(value, 'f')
    return params


def _write(db, ddl, read):
    db.execute('PRAGMA trusted_schema = OFF')
    # Preserve known missing parents, not silently repaired relationships.
    db.execute('PRAGMA foreign_keys = OFF')
    db.execute('BEGIN')
    indexes = _create_tables(db, ddl)
    plans = {
        t.name: (len(t.columns), _column_groups(t.columns)) for t in TABLES
    }
    counts = dict.fromkeys(plans, 0)
    limit = db.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER)

    def send(name, rows):
        width, groups = plans[name]
        row_sql = '(' + ','.join('?' * width) + ')'
        # Limit statement size independently of the MySQL fetch size.
        for block in batched(rows, min(25, limit // width)):
            values = ','.join([row_sql] * len(block))
            result = db.execute(
                f'INSERT INTO "{name}" VALUES {values}',
                _parameters(block, width, groups),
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
