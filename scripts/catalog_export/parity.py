"""Compare closed SQLite catalogs independently of the patch codec."""

import re
import sqlite3
from contextlib import closing, contextmanager
from itertools import zip_longest
from pathlib import Path


@contextmanager
def open_dump(path):
    """Read only finished standalone databases, never a live WAL."""
    path = path.resolve(strict=True)
    for suffix in ('-journal', '-wal', '-shm'):
        if Path(str(path) + suffix).exists():
            raise ValueError(f'Unexpected SQLite sidecar: {suffix}')
    uri = path.as_uri() + '?mode=ro&immutable=1'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute('PRAGMA query_only = ON')
        db.execute('PRAGMA trusted_schema = OFF')
        yield db


# PRAGMAs alone miss e.g. COLLATE on an unindexed column. Neither
# reference uses these clauses; require review before accepting them.
UNSUPPORTED = re.compile(
    r'\b(COLLATE|CHECK|DEFERRABLE|CONFLICT|MATCH|GENERATED|VIRTUAL|'
    r'WITHOUT|STRICT)\b',
    re.IGNORECASE,
)


def _indexes(db, table):
    indexes = {}
    for _, name, unique, origin, partial in db.execute(
        'SELECT * FROM pragma_index_list(?)', (table,)
    ):
        keys = db.execute(
            'SELECT * FROM pragma_index_xinfo(?) ORDER BY seqno', (name,)
        ).fetchall()
        if partial or any(row[1] == -2 for row in keys):
            raise AssertionError(f'{table}: unsupported index {name}')
        indexes[name] = (unique, origin, keys)
    return indexes


def catalog_schema(db):
    """Describe only the plain tables and indexes in the public dumps."""
    tables = {}
    for name, kind, sql in db.execute("""
        SELECT name, type, sql FROM sqlite_schema
        WHERE name NOT GLOB 'sqlite_*' AND type != 'index' ORDER BY name
    """):
        if kind != 'table':
            raise AssertionError(f'Unexpected {kind}: {name}')
        clause = UNSUPPORTED.search(sql)
        if clause:
            raise AssertionError(f'{name}: unsupported {clause.group()}')
        columns = db.execute(
            'SELECT * FROM pragma_table_xinfo(?) ORDER BY cid', (name,)
        ).fetchall()
        primary = [col for col in columns if col[5]]
        if len(primary) != 1 or primary[0][2] != 'INTEGER':
            raise AssertionError(f'{name}: expected one integer primary key')
        # All exported FKs are single-column. SQLite numbers them by
        # declaration order, which need not agree between two writers.
        keys = db.execute(
            'SELECT * FROM pragma_foreign_key_list(?)', (name,)
        ).fetchall()
        if any(row[1] for row in keys):
            raise AssertionError(f'{name}: unexpected composite foreign key')
        tables[name] = {
            'primary key': primary[0][1],
            'autoincrement': bool(re.search(r'\bAUTOINCREMENT\b', sql, re.I)),
            'columns': columns,
            'foreign keys': sorted(row[2:] for row in keys),
            'indexes': _indexes(db, name),
        }
    return tables


def _check_rows(source, target, table, key):
    # Every catalog table has an integer key, including the non-id
    # gcd_biblio_entry.story_ptr_id. Never depend on insertion order.
    table_sql = table.replace('"', '""')
    key_sql = key.replace('"', '""')
    sql = f'SELECT * FROM "{table_sql}" ORDER BY "{key_sql}"'
    pairs = zip_longest(source.execute(sql), target.execute(sql))
    for position, (expected, actual) in enumerate(pairs, 1):
        if expected is None or actual is None:
            raise AssertionError(f'{table}: row count differs at {position}')
        # SQLite INTEGER 1 and REAL 1.0 compare equal in Python.
        if expected != actual or tuple(map(type, expected)) != tuple(
            map(type, actual)
        ):
            raise AssertionError(f'{table}: row {position} differs')


def compare(reference, candidate):
    """Check schema before streaming every table, stopping at first drift."""
    if reference.samefile(candidate):
        raise ValueError('Cannot compare the same file')
    with open_dump(reference) as source, open_dump(candidate) as target:
        tables = catalog_schema(source)
        other = catalog_schema(target)
        if not tables or tables.keys() != other.keys():
            names = sorted(tables.keys() ^ other.keys())
            raise AssertionError(f'Catalog tables differ: {names}')
        for field in ('encoding', 'application_id', 'user_version'):
            sql = f'PRAGMA {field}'
            expected = source.execute(sql).fetchone()
            if expected != target.execute(sql).fetchone():
                raise AssertionError(f'Different {field}')
        for table, definition in tables.items():
            for field, value in definition.items():
                if value != other[table][field]:
                    raise AssertionError(f'{table}: {field} differ')
        if target.execute('PRAGMA integrity_check(1)').fetchone() != ('ok',):
            raise AssertionError('Candidate failed integrity_check')
        for table, definition in tables.items():
            _check_rows(source, target, table, definition['primary key'])
