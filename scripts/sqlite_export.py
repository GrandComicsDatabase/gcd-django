"""Convert an already filtered public GCD MySQL ZIP to a new SQLite file."""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from scripts.sqlite_values import rows

# Pin the public table set, ordered columns, keys and constraints before
# translating any DDL. Exclude data and auto-increment counters.
SUPPORTED_SCHEMAS = {
    # 2026-10-16
    '8ce2bffbcb6a964ac7072178314b4ae6f1186bb5f207dd6f140bd072d073c96b',
    # 2026-12-01: Series Bond timestamps and new catalog indexes.
    'fc423d797a0cbb64ba508262ea965621c4c8517984c20a81d7242681f36dee89',
}
LINE_LIMIT = 4 * 1024 * 1024
CREATE = re.compile(rb'CREATE TABLE `(\w+)` \(')
INSERT = re.compile(rb'INSERT INTO `(\w+)` VALUES ')
SQL_MODE = (b'/*!40101 SET @OLD_SQL_MODE=@@SQL_MODE, '
            b"SQL_MODE='NO_AUTO_VALUE_ON_ZERO' */;")


def _lines(archive, member):
    with archive.open(member) as source:
        while line := source.readline(LINE_LIMIT + 1):
            if len(line) > LINE_LIMIT:
                raise ValueError('Oversized mysqldump line')
            yield line.rstrip(b'\r\n')


def _inspect(lines):
    """Check the complete schema and table boundaries before opening SQLite."""
    tables = {}
    table = None
    locked = False
    complete = False
    utf8 = standard_escapes = False
    for line in lines:
        if line.startswith(b'-- Dump completed on '):
            if table:
                raise ValueError('Incomplete table')
            complete = True
        elif line.startswith(b'-- MySQL dump '):
            complete = False
            utf8 = standard_escapes = False
        elif line.startswith(b'/*!'):
            # Never execute MySQL directives. The literal reader requires
            # this encoding and escape convention in every dump section.
            if line == b'/*!50503 SET NAMES utf8mb4 */;':
                utf8 = True
            elif line == SQL_MODE:
                standard_escapes = True
            elif line == b'/*!40101 SET SQL_MODE=@OLD_SQL_MODE */;':
                standard_escapes = False
            elif b'SQL_MODE' in line.upper() or b'NAMES' in line.upper():
                raise ValueError('Unsupported mysqldump encoding or SQL mode')
        elif not line or line.startswith((b'--', b'DROP TABLE ')):
            continue
        elif match := CREATE.fullmatch(line):
            name = match[1].decode('ascii')
            if table or name in tables:
                raise ValueError('Unexpected or repeated CREATE TABLE')
            table = name
            complete = False
            declarations = tables[name] = []
            for column in lines:
                if column.startswith(b')') and b'ENGINE=InnoDB' in column:
                    break
                if not column.startswith(b'  ') or len(declarations) >= 128:
                    raise ValueError('Unsupported table definition')
                declarations.append(column.decode('ascii').strip().rstrip(','))
            else:
                raise ValueError('Incomplete schema')
        elif (table and not locked and
              line == f'LOCK TABLES `{table}` WRITE;'.encode()):
            locked = True
        elif match := INSERT.match(line):
            if not locked or match[1].decode('ascii') != table:
                raise ValueError('INSERT outside its table')
        elif locked and line == b'UNLOCK TABLES;':
            # mysqldump omits INSERT for a table with no selected rows.
            table = None
            locked = False
        else:
            raise ValueError('Unexpected mysqldump statement')
        if locked and not (utf8 and standard_escapes):
            raise ValueError('Missing mysqldump encoding or SQL mode')
    if not complete or table:
        raise ValueError('Incomplete dump')
    normalized = json.dumps(tables, sort_keys=True, separators=(',', ':'))
    digest = hashlib.sha256(normalized.encode()).hexdigest()
    if digest not in SUPPORTED_SCHEMAS:
        raise ValueError('Unrecognized public schema; review before exporting')
    return tables


def _create_tables(db, tables):
    """Translate only the reviewed definitions. Defer secondary indexes."""
    indexes = []
    for table, declarations in tables.items():
        columns = []
        for part in declarations:
            if part.startswith('`'):
                part = re.sub(r' (?:tinyint\(1\)|smallint|int)(?: unsigned)?'
                              r'(?= |$)', ' INTEGER', part)
                part = part.replace(' AUTO_INCREMENT',
                                    ' PRIMARY KEY AUTOINCREMENT')
            elif part == 'PRIMARY KEY (`id`)':
                continue  # Declared inline for AUTOINCREMENT.
            elif part.startswith(('KEY ', 'UNIQUE KEY ')):
                name, keys = part.split('`')[1], part[part.index('('):]
                # MySQL can index a prefix; SQLite indexes the column.
                keys = re.sub(r'(?<=`)\(\d+\)', '', keys)
                if part.startswith('KEY '):
                    indexes.append(f'CREATE INDEX "idx_{table}_{name}" '
                                   f'ON "{table}" {keys}')
                    continue
                part = 'UNIQUE ' + keys
            columns.append(part)
        db.execute(f'CREATE TABLE "{table}" ({", ".join(columns)})')
    return indexes


def _build(db, tables, lines):
    # Keep links to absent parents exactly as supplied by the public dump.
    db.execute('PRAGMA foreign_keys = OFF')
    db.execute('PRAGMA trusted_schema = OFF')
    db.execute('BEGIN')
    indexes = _create_tables(db, tables)
    inserts = {}
    for name, parts in tables.items():
        width = sum(part.startswith('`') for part in parts)
        params = ','.join('?' * width)
        inserts[name] = f'INSERT INTO "{name}" VALUES ({params})', width

    for line in lines:
        if match := INSERT.match(line):
            name = match[1].decode('ascii')
            sql, width = inserts[name]
            values = line[match.end():].decode('utf-8')
            db.executemany(sql, rows(values, width))
    # Require the same populated core tables as the weekly export.
    for name in ('gcd_issue', 'gcd_series', 'gcd_story'):
        if name in tables and not db.execute(
            f'SELECT 1 FROM "{name}" LIMIT 1'
        ).fetchone():
            raise ValueError(f'Empty core table: {name}')
    for sql in indexes:
        db.execute(sql)
    db.commit()
    if db.execute('PRAGMA quick_check(1)').fetchone() != ('ok',):
        raise ValueError('Failed SQLite quick check')
    return db.total_changes


def _require_new_file(path):
    for suffix in ('', '-journal', '-wal', '-shm'):
        if os.path.lexists(str(path) + suffix):
            raise FileExistsError(f'Destination already in use: {path}')


def convert(source: Path, destination: Path) -> int:
    """Build a candidate beside its destination and never replace a file."""
    _require_new_file(destination)
    with ZipFile(source) as archive:
        members = archive.infolist()
        if len(members) != 1 or not members[0].filename.endswith('.sql'):
            raise ValueError('Expected a single SQL file in the public ZIP')
        member = members[0]
        if member.flag_bits & 1:
            raise ValueError('Expected an unencrypted public ZIP')
        tables = _inspect(_lines(archive, member))
        with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
            candidate = Path(directory) / 'catalog.db'
            with closing(sqlite3.connect(candidate)) as db:
                count = _build(db, tables, _lines(archive, member))
            _require_new_file(destination)
            os.link(candidate, destination)
    return count


def main():
    """Convert an offline public dump, without publication or scheduling."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Public MySQL ZIP')
    parser.add_argument('destination', type=Path, help='New SQLite path')
    args = parser.parse_args()
    try:
        count = convert(args.source, args.destination)
    except (BadZipFile, OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f'Cannot convert: {error}\n')
    print(f'Wrote {count:,} rows to {args.destination}')


if __name__ == '__main__':
    main()
